from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import require_admin
from app.core.database import get_db
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceOriginal, SupplierPriceRow
from app.services.listings import business_today, paginate
from app.services.supplier_prices import MAX_FILE_BYTES, record_price_list
from app.web import templates

router = APIRouter(prefix="/listas-de-proveedores", dependencies=[Depends(require_admin)])


@router.get("")
def history(request: Request, page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    statement = (select(SupplierPriceBatch, Supplier.name)
                 .join(Supplier, Supplier.id == SupplierPriceBatch.supplier_id)
                 .order_by(SupplierPriceBatch.uploaded_at.desc(), SupplierPriceBatch.id.desc()))
    return templates.TemplateResponse(request=request, name="supplier_prices/history.html",
                                      context={"batches": paginate(db, statement, page, scalars=False)})


def upload_form(request, list_date, origin="", supplier=None, error=None, status_code=200):
    return templates.TemplateResponse(
        request=request, name="supplier_prices/upload.html", status_code=status_code,
        context={"list_date": list_date, "origin": origin, "supplier": supplier, "error": error},
    )


@router.get("/nueva")
def new_list(request: Request):
    return upload_form(request, business_today())


@router.post("/nueva")
def upload_list(
    request: Request, list_date: Annotated[date, Form()], csv_file: Annotated[UploadFile, File()],
    supplier_id: Annotated[int | None, Form(ge=1, le=2147483647)] = None,
    origin: Annotated[str, Form(max_length=150)] = "", db: Session = Depends(get_db),
):
    if supplier_id is None:
        return upload_form(request, list_date, origin, error="Elegí un proveedor de la lista.", status_code=422)
    content = csv_file.file.read(MAX_FILE_BYTES + 1)
    try:
        batch_id, duplicate = record_price_list(
            db, supplier_id=supplier_id, list_date=list_date, uploaded_by=request.state.user.id,
            origin=origin, filename=csv_file.filename or "", content=content,
        )
    except ValueError as exc:
        supplier = db.get(Supplier, supplier_id)
        status = 413 if len(content) > MAX_FILE_BYTES else 422
        return upload_form(request, list_date, origin, supplier if supplier and supplier.active else None,
                           error=str(exc), status_code=status)
    suffix = "?repetido=1" if duplicate else ""
    return RedirectResponse(f"{router.prefix}/{batch_id}{suffix}", status_code=303)


@router.get("/{batch_id}")
def batch_detail(
    request: Request, batch_id: UUID, page: Annotated[int, Query(ge=1)] = 1,
    observaciones: bool = False, repetido: bool = False, db: Session = Depends(get_db),
):
    details = db.execute(
        select(SupplierPriceBatch, Supplier.name, User.username)
        .join(Supplier, Supplier.id == SupplierPriceBatch.supplier_id)
        .join(User, User.id == SupplierPriceBatch.uploaded_by)
        .where(SupplierPriceBatch.id == batch_id)
    ).one_or_none()
    if details is None:
        raise HTTPException(404, "No encontramos esta lista de proveedor.")
    batch, supplier, username = details
    statement = (select(SupplierPriceRow).where(SupplierPriceRow.batch_id == batch_id)
                 .order_by(SupplierPriceRow.line_number))
    if observaciones:
        statement = statement.where(SupplierPriceRow.state != "candidate")
    return templates.TemplateResponse(
        request=request, name="supplier_prices/detail.html",
        context={"batch": batch, "supplier": supplier, "username": username, "rows": paginate(db, statement, page),
                 "only_issues": observaciones, "duplicate": repetido},
    )


@router.get("/{batch_id}/original")
def download_original(batch_id: UUID, db: Session = Depends(get_db)):
    content = db.scalar(select(SupplierPriceOriginal.content).where(SupplierPriceOriginal.batch_id == batch_id))
    if content is None:
        raise HTTPException(404, "No encontramos el CSV original.")
    return Response(content, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="lista-{batch_id}.csv"'})
