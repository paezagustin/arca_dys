from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.services import received_orders
from app.web import templates

router = APIRouter(prefix="/precios-pedidos")


@router.get("")
def orders(request: Request, page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="received_orders.html",
                                      context={"orders": received_orders.listing(db, page)})


@router.get("/{order_id}")
def order(request: Request, order_id: UUID, q: str = Query("", max_length=500), db: Session = Depends(get_db)):
    header, lines = received_orders.detail(db, order_id, q.strip())
    if header is None:
        raise HTTPException(404, "No encontramos el pedido.")
    return templates.TemplateResponse(request=request, name="received_orders.html",
                                      context={"order": header, "lines": lines, "q": q})
