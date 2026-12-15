from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.core.database import get_db
from app.services import expiries, expiry_orders, restock
from app.web import templates

router = APIRouter(prefix="/vencimientos", tags=["Vencimientos"])


Database = Annotated[Session, Depends(get_db)]


@router.get("")
def index(request: Request, db: Database, producto: str = "", estado: str = "open", franja: str = ""):
    try:
        report = expiries.listing(db, producto, estado, franja)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    if "text/html" not in request.headers.get("accept", ""):
        return report
    return templates.TemplateResponse(
        request=request,
        name="expiries/index.html",
        context={
            "report": report,
            "bands": expiries.BANDS,
            "notice_days": expiries.NOTICE_DAYS,
            "reasons": expiries.REASONS,
            "key": str(uuid4()),
        },
    )


@router.get("/avisos")
def alerts(request: Request, db: Database):
    return JSONResponse(
        {"user": request.state.user.id, "items": expiries.alerts(db)},
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/productos")
def products(db: Database, q: str = Query("", max_length=180)):
    try:
        return expiries.products(db, q)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


async def form_data(request: Request):
    return await request.form()


Values = Annotated[FormData, Depends(form_data)]


def write(db, action):
    try:
        result = action()
        db.commit()
        return {"item": result, "request_key": str(uuid4())}
    except (ValueError, LookupError, IntegrityError) as error:
        db.rollback()
        if isinstance(error, expiries.Matches):
            return JSONResponse(
                {"detail": str(error), "duplicates": error.items, "confirm": error.confirm}, status_code=409
            )
        if isinstance(error, IntegrityError):
            raise HTTPException(409, "Los datos cambiaron. Volvé a intentar.") from None
        code = 409 if isinstance(error, restock.Conflict) else 404 if isinstance(error, LookupError) else 422
        raise HTTPException(code, str(error)) from None


@router.get("/pedido/{order_id}")
def order(request: Request, order_id: UUID, db: Database):
    try:
        context = expiry_orders.detail(db, order_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
    return templates.TemplateResponse(request=request, name="expiries/order.html", context=context)


@router.post("/pedido/{order_id}/{position}")
def save_line(order_id: UUID, position: int, request: Request, values: Values, db: Database):
    return write(db, lambda: expiry_orders.save(
        db, order_id, restock.positive_id(position), values, request.state.user.id
    ))


@router.post("")
def create(request: Request, values: Values, db: Database):
    return write(db, lambda: expiries.create(db, values, request.state.user.id))


@router.post("/{identifier}/editar")
def edit(identifier: int, request: Request, values: Values, db: Database):
    return write(db, lambda: expiries.change(db, identifier, values, request.state.user.id, close=False))


@router.post("/{identifier}/cerrar")
def close(identifier: int, request: Request, values: Values, db: Database):
    return write(db, lambda: expiries.change(db, identifier, values, request.state.user.id, close=True))
