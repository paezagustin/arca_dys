from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy.orm import Session

from app.api.access import require_admin
from app.core.database import get_db
from app.models.business import Supplier
from app.services.listings import business_today
from app.services.restock import Conflict
from app.utils.text import normalized
from app.services import received_orders, supplier_current, supplier_markups, supplier_settings
from app.services.supplier_hub import preselected_supplier
from app.web import templates

router = APIRouter(prefix="/precios-pedidos")


@router.get("")
def orders(request: Request, page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="received_orders.html",
                                      context={"orders": received_orders.listing(db, page)})


def run(action, *args):
    try:
        return action(*args)
    except Conflict as error:
        raise HTTPException(409, str(error)) from None
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


def _defaults(db, supplier):
    if not supplier:
        return {"vat_pct": "21", "vat_included": False, "markup": str(supplier_markups.DEFAULT_MARKUP)}
    vat, markup = supplier_settings.order_defaults(db, supplier)
    return {"vat_pct": vat["vat_pct"] or "0", "vat_included": vat["vat_mode"] == "included",
            "markup": supplier_markups.display_percent(markup)}


@router.get("/predeterminados")
def order_defaults(supplier_id: int = Query(gt=0, le=2147483647), db: Session = Depends(get_db)):
    supplier = db.get(Supplier, supplier_id)
    if not supplier or not supplier.active:
        raise HTTPException(404, "Elegí un proveedor activo.")
    return _defaults(db, supplier)


@router.get("/nuevo")
def new(request: Request, proveedor: str | None = None, db: Session = Depends(get_db)):
    supplier = preselected_supplier(db, proveedor)
    return templates.TemplateResponse(request=request, name="received_orders.html",
                                      context={"new": True, "today": business_today(), "supplier": supplier,
                                               "defaults": _defaults(db, supplier)})


@router.post("/nuevo")
def create(request: Request, data: received_orders.ManualOrder, db: Session = Depends(get_db)):
    key = run(received_orders.manual, db, data, request.state.user.id)
    return {"url": f"/precios-pedidos/{key}"}


@router.get("/anterior")
def previous(supplier_id: int = Query(gt=0, le=2147483647), code: str = Query("", max_length=120),
             name: str = Query("", max_length=500), order_date: date | None = None, db: Session = Depends(get_db)):
    codes, names = received_orders.history(db, supplier_id, {code.strip()}, {normalized(name)})
    row = codes.get(code.strip()) or names.get(normalized(name))
    if not row:
        return {}
    markups = supplier_current.current_markups(db, [row.product_id], as_of=order_date) if row.product_id else {}
    markup = received_orders.manual_markup(row, markups, None)
    return {"factor": str(row.factor), "sale_unit": row.sale_unit, "markup": str(markup) if markup is not None else None}


admin = [Depends(require_admin)]


@router.get("/fichas", dependencies=admin)
def products(q: str = Query(min_length=1, max_length=180), db: Session = Depends(get_db)):
    return [{"id": p.id, "label": " · ".join(filter(None, (p.name, p.presentation, p.catalog_sale_unit, f"#{p.external_id}")))}
            for p in run(received_orders.find_products, db, q)]


@router.get("/fichas/{product_id}", dependencies=admin)
def product(request: Request, product_id: Annotated[int, Path(gt=0, le=2147483647)], db: Session = Depends(get_db)):
    detail, state = run(received_orders.live_product, db, product_id, request.app.state.restock_product_fetch)
    return {"name": detail.name, "presentation": detail.presentation, "unit": detail.sale_unit,
            "expected": state.price, "revision": state.revision}


@router.get("/{order_id}/aprobar", dependencies=admin)
def review(request: Request, order_id: UUID, db: Session = Depends(get_db)):
    header, lines = received_orders.detail(db, order_id, "")
    if not header:
        raise HTTPException(404, "No encontramos el pedido.")
    return templates.TemplateResponse(request=request, name="received_orders.html",
                                      context={"order": header, "review": True,
                                               "lines": [line for line in lines if line.proposed]})


@router.post("/{order_id}/aprobar", dependencies=admin)
def approve(request: Request, order_id: UUID, data: received_orders.Approval, db: Session = Depends(get_db)):
    run(received_orders.approve, db, order_id, data, request.state.user.id, request.app.state.restock_product_fetch)
    return {"url": f"/precios-pedidos/{order_id}"}


@router.post("/{order_id}/{position}/propuesta")
def propose(order_id: UUID, position: Annotated[int, Path(ge=1, le=1000)], data: received_orders.Proposal, db: Session = Depends(get_db)):
    run(received_orders.propose, db, order_id, position, data)
    return {"position": position}


@router.post("/{order_id}/{position}/duplicar")
def duplicate(order_id: UUID, position: Annotated[int, Path(ge=1, le=1000)], data: received_orders.Version, db: Session = Depends(get_db)):
    child, version = run(received_orders.duplicate, db, order_id, position, data)
    html = templates.env.get_template("received_order_line.html").render(row=child)
    return {"position": child.position, "version": version, "html": html}


@router.post("/{order_id}/{position}/quitar")
def remove(order_id: UUID, position: Annotated[int, Path(ge=1, le=1000)], data: received_orders.Version, db: Session = Depends(get_db)):
    run(received_orders.remove_form, db, order_id, position, data)
    return {"position": position}


@router.post("/{order_id}/propuestas")
def proposals(order_id: UUID, data: received_orders.Changes, db: Session = Depends(get_db)):
    run(received_orders.proposals, db, order_id, data.lines)
    return {"saved": len(data.lines)}


@router.get("/{order_id}")
def order(request: Request, order_id: UUID, q: str = Query("", max_length=500), db: Session = Depends(get_db)):
    header, lines = received_orders.detail(db, order_id, q.strip())
    if header is None:
        raise HTTPException(404, "No encontramos el pedido.")
    return templates.TemplateResponse(request=request, name="received_orders.html",
                                      context={"order": header, "lines": lines, "q": q,
                                               "defaults": _defaults(db, db.get(Supplier, header.supplier_id))})
