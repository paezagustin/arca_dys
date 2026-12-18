from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.access import require_admin
from app.core.database import get_db
from app.services import received_orders, supplier_hub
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
