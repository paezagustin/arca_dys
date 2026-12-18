from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.access import require_admin
from app.core.database import get_db
from app.models.business import Supplier
from app.models.supplier_prices import SupplierPriceSettings
from app.services import received_orders, supplier_costs, supplier_hub, supplier_markups, supplier_settings
from app.services.restock import Conflict
from app.web import templates

router = APIRouter(prefix="/proveedores", dependencies=[Depends(require_admin)])


@router.get("")
def index(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="suppliers_hub/index.html",
                                      context={"rows": list(supplier_hub.summaries(db))})


@router.get("/{supplier_id}")
def detail(request: Request, supplier_id: int, pestana: Literal["pedidos", "cambios"] | None = None,
           page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    summary = next(supplier_hub.summaries(db, supplier_id), None) if 0 < supplier_id <= 2147483647 else None
    if summary is None:
        raise HTTPException(404, "No encontramos el proveedor.")
    tab = pestana or ("cambios" if summary.changes else "pedidos")
    context = {"summary": summary, "supplier": summary.supplier, "tab": tab}
    if tab == "pedidos":
        context["orders"] = received_orders.listing(db, page, supplier_id=supplier_id)
    else:
        context["batches"] = supplier_hub.history(db, supplier_id, page)
        context["parts"] = [(batch, count, supplier_hub.unlinked(db, batch)) for batch, count in summary.parts]
    return templates.TemplateResponse(request=request, name="suppliers_hub/detail.html", context=context)


class SettingsForm(BaseModel):
    version: int
    update_mode: str
    schedule: str = ""
    vat_mode: str
    vat_pct: str = ""
    markup_pct: str = ""
    notes: str = ""


def _supplier(db, supplier_id):
    supplier = db.get(Supplier, supplier_id) if 0 < supplier_id <= 2147483647 else None
    if not supplier or not supplier.active:
        raise HTTPException(404, "No encontramos el proveedor activo.")
    return supplier


def _form(request, supplier, values, error=None):
    return templates.TemplateResponse(
        request=request, name="suppliers_hub/settings.html",
        context={"supplier": supplier, "values": values, "modes": supplier_settings.MODES,
                 "vat_modes": supplier_costs.VAT_MODES, "error": str(error) if error else None},
        status_code=409 if isinstance(error, Conflict) else 422 if error else 200,
    )


@router.get("/{supplier_id}/configuracion")
def configuration(request: Request, supplier_id: int, db: Session = Depends(get_db)):
    supplier = _supplier(db, supplier_id)
    row = db.get(SupplierPriceSettings, supplier_id)
    if row:
        values = dict(supplier_settings.vat_values(row), version=row.version, update_mode=row.update_mode,
                      schedule=row.schedule, notes=row.notes,
                      markup_pct=supplier_markups.display_percent(row.markup_pct) if row.markup_pct is not None else "")
    else:
        mode = supplier_hub.inferred_mode(db, supplier_id)
        values = dict(supplier_costs.vat_defaults(supplier), version=0, update_mode=mode,
                      schedule="", notes="", markup_pct="")
    return _form(request, supplier, values)


@router.post("/{supplier_id}/configuracion")
def configure(request: Request, supplier_id: int, form: Annotated[SettingsForm, Form()], db: Session = Depends(get_db)):
    supplier = _supplier(db, supplier_id)
    values = form.model_dump()
    try:
        supplier_settings.save(db, supplier, values, request.state.user.id)
        db.commit()
    except ValueError as error:
        db.rollback()
        return _form(request, supplier, values, error)
    return RedirectResponse(f"/proveedores/{supplier_id}?aviso=configuracion", status_code=303)
