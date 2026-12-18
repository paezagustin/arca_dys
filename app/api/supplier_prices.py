from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.api.access import require_admin
from app.core.database import get_db
from app.models.business import Supplier
from app.models.restock import RestockProduct
from app.models.settings import User
from app.models.supplier_prices import (
    SupplierMarkupRevision, SupplierPriceBatch, SupplierPriceDownload, SupplierPriceOriginal, SupplierPriceRow, SupplierPriceWorkbook,
)
from app.services.alberto_import import upload_workbook
from app.services.listings import business_today, paginate
from app.services.restock import Conflict
from app.services.restock_catalog import SOURCE
from app.services import dys_drafts, dys_prices, received_orders, supplier_orders
from app.services import supplier_bulk_links, supplier_costs, supplier_markups, supplier_price_review, supplier_suggestions
from app.services.supplier_price_download import SUCCESS
from app.services.supplier_prices import MAX_FILE_BYTES, record_price_list
from app.web import templates
from scripts.suppliers.casa_alberto import MAX_XLS, OLE

router = APIRouter(prefix="/listas-de-proveedores", dependencies=[Depends(require_admin)])
LineNumber = Annotated[int, Path(ge=1, le=2147483647)]


class CostForm(BaseModel):
    presentation: str = Field(default="", max_length=24)
    revision: str = Field(default="", max_length=10)
    conversion: str = Field(default="", max_length=16)
    discount_pct: str = Field(default="", max_length=8)
    vat_mode: str = Field(default="none", max_length=10)
    vat_pct: str = Field(default="", max_length=8)
    vat_recoverable: str = Field(default="", max_length=1)
    freight: str = Field(default="", max_length=19)


class MarkupForm(BaseModel):
    decision: Literal["preview", "remember", "reset"]
    markup_pct: str = Field(default="", max_length=8)
    revision_id: int = Field(ge=1, le=2147483647)
    product_version: str = Field(max_length=10)
    markup_id: int = Field(default=0, ge=0, le=9223372036854775807)


def _last_downloads(db):
    completed = aliased(SupplierPriceDownload)
    last_success = (select(completed.finished_at)
                    .where(completed.supplier_id == SupplierPriceDownload.supplier_id, completed.state.in_(SUCCESS))
                    .order_by(completed.id.desc()).limit(1).scalar_subquery())
    records = db.execute(
        select(SupplierPriceDownload, Supplier, last_success)
        .join(Supplier, Supplier.id == SupplierPriceDownload.supplier_id)
        .distinct(SupplierPriceDownload.supplier_id)
        .order_by(SupplierPriceDownload.supplier_id, SupplierPriceDownload.id.desc())
    ).all()
    for attempt, supplier, success in records:
        changed = 0
        batch_id = None
        if supplier.active and supplier_costs.is_be_natural(supplier):
            batch = db.scalar(select(SupplierPriceBatch).where(
                SupplierPriceBatch.supplier_id == supplier.id, SupplierPriceBatch.state != "rejected",
            ).order_by(SupplierPriceBatch.uploaded_at.desc(), SupplierPriceBatch.id.desc()).limit(1))
            if batch:
                batch_id = batch.id
                changed = len(supplier_price_review.changed_lines(db, batch))
        yield attempt, supplier.name, success, batch_id, changed


@router.get("")
def history(request: Request, page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    pending = select(func.count()).select_from(SupplierPriceRow).where(
        SupplierPriceRow.batch_id == SupplierPriceBatch.id,
        supplier_price_review.undecided_candidate(SupplierPriceBatch.supplier_id),
    ).correlate(SupplierPriceBatch).scalar_subquery()
    statement = (select(SupplierPriceBatch, Supplier.name, Supplier.active, pending)
                 .join(Supplier, Supplier.id == SupplierPriceBatch.supplier_id)
                 .order_by(SupplierPriceBatch.uploaded_at.desc(), SupplierPriceBatch.id.desc()))
    return templates.TemplateResponse(request=request, name="supplier_prices/history.html",
                                      context={"batches": paginate(db, statement, page, scalars=False),
                                               "latest": list(_last_downloads(db)), "successful_states": SUCCESS})


@router.get("/descargas")
def downloads_history(request: Request, intento: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
                      page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    statement = (select(SupplierPriceDownload, Supplier.name).options(selectinload(SupplierPriceDownload.parts))
                 .join(Supplier, Supplier.id == SupplierPriceDownload.supplier_id)
                 .order_by(SupplierPriceDownload.id.desc()))
    if intento is not None:
        statement = statement.where(SupplierPriceDownload.id == intento)
    return templates.TemplateResponse(request=request, name="supplier_prices/downloads.html",
                                      context={"intento": intento, "downloads": paginate(db, statement, page, scalars=False),
                                               "latest": list(_last_downloads(db)), "successful_states": SUCCESS})


@router.get("/descargas/{attempt_id}/xls")
def original_xls(attempt_id: int, db: Session = Depends(get_db)):
    attempt = db.get(SupplierPriceDownload, attempt_id)
    if not attempt or not attempt.xls_sha256:
        raise HTTPException(404, "No encontramos el XLS original.")
    return Response(db.get(SupplierPriceWorkbook, attempt.xls_sha256).content,
                    media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{attempt.xls_filename}"',
                             "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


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
    filename = csv_file.filename or ""
    prefix = csv_file.file.read(4)
    is_xls = prefix == OLE[:4] or filename.lower().endswith(".xls")
    limit = MAX_XLS if is_xls else MAX_FILE_BYTES
    content = prefix + csv_file.file.read(limit + 1 - len(prefix))
    try:
        if is_xls:
            if len(content) > MAX_XLS:
                raise ValueError("El XLS de Casa Alberto admite hasta 6 MiB.")
            batch_id, duplicate, attempt_id = upload_workbook(
                db, supplier_id=supplier_id, list_date=list_date, user_id=request.state.user.id,
                filename=filename, content=content,
            )
            if attempt_id:
                return RedirectResponse(f"{router.prefix}/descargas?intento={attempt_id}", status_code=303)
        else:
            batch_id, duplicate = record_price_list(
                db, supplier_id=supplier_id, list_date=list_date, uploaded_by=request.state.user.id,
                origin=origin, filename=filename, content=content,
            )
    except ValueError as exc:
        supplier = db.get(Supplier, supplier_id)
        status = 413 if len(content) > limit else 422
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
        select(SupplierPriceBatch, Supplier, User.username)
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
    rows = paginate(db, statement, page)
    costs = supplier_costs.costs_for_rows(db, batch, rows.items)
    return templates.TemplateResponse(
        request=request, name="supplier_prices/detail.html",
        context={"batch": batch, "supplier": supplier.name, "supplier_active": supplier.active,
                 "username": username, "rows": rows, "costs": costs, "cost_cents": supplier_costs.cost_cents,
                 "ignored_codes": supplier_costs.ignored_codes(db, batch.supplier_id, rows.items),
                 "only_issues": observaciones, "duplicate": repetido},
    )


@router.get("/{batch_id}/original")
def download_original(batch_id: UUID, db: Session = Depends(get_db)):
    content = db.scalar(select(SupplierPriceOriginal.content).where(SupplierPriceOriginal.batch_id == batch_id))
    if content is None:
        raise HTTPException(404, "No encontramos el CSV original.")
    return Response(content, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="lista-{batch_id}.csv"'})


def _bulk_batch(db, batch_id):
    batch = db.get(SupplierPriceBatch, batch_id)
    if batch is None:
        raise HTTPException(404, "No encontramos la lista.")
    return batch


class DraftChoice(BaseModel, extra="forbid", strict=True):
    line: int = Field(gt=0, le=2147483647)
    name: str = Field(min_length=1, max_length=180)
    category: int = Field(gt=0, le=2**63 - 1)
    unit: str = Field(max_length=10)
    factor: str = Field(max_length=16)
    price: int = Field(gt=0, le=dys_prices.MAX_PRICE)


def _order_view(request, db, batch, order=None, error=None):
    supplier = db.get(Supplier, batch.supplier_id)
    drafts = dys_drafts.history(db, batch.id)
    groups = supplier_orders.preview(db, batch, supplier, order, drafts) if order else {}
    lines = supplier_orders.received_lines(db, batch, supplier, order, groups) if order else []
    categories, warning = dys_drafts.categories(db) if groups.get("new") else ({}, "")
    return templates.TemplateResponse(
        request=request, name="supplier_prices/order.html",
        context=dict(batch=batch, supplier=supplier, order=order, groups=groups, drafts=drafts, error=error,
                     lines=lines, today=business_today(), max_price=dys_prices.MAX_PRICE,
                     categories=categories, warning=warning, units=sorted(dys_drafts.SALE_UNITS),
                     markup=supplier_markups.DEFAULT_MARKUP, admin_base=dys_drafts.admin_base()),
        status_code=400 if error else 200,
    )


@router.get("/{batch_id}/pedido")
def order_form(request: Request, batch_id: UUID, db: Session = Depends(get_db)):
    return _order_view(request, db, _bulk_batch(db, batch_id))


@router.post("/{batch_id}/pedido")
def order_preview(request: Request, batch_id: UUID, db: Session = Depends(get_db),
                  file: UploadFile | None = File(None), number: str = Form("", max_length=60),
                  pasted: str = Form("")):
    batch = _bulk_batch(db, batch_id)
    try:
        order = supplier_orders.read_order(file.file.read(supplier_orders.MAX_BYTES + 1) if file else b"",
                                           number, pasted)
    except ValueError as error:
        return _order_view(request, db, batch, error=str(error))
    return _order_view(request, db, batch, order=order)


@router.post("/{batch_id}/pedido/guardar")
def save_order(request: Request, batch_id: UUID, data: received_orders.OrderInput, db: Session = Depends(get_db)):
    batch = _bulk_batch(db, batch_id)
    try:
        key = received_orders.save(db, supplier=db.get(Supplier, batch.supplier_id), batch=batch,
                                   number=data.number, order_date=data.order_date, lines=data.lines,
                                   actor_id=request.state.user.id, replace_token=data.replace_token)
    except received_orders.ConfirmReplacement as error:
        db.rollback()
        return {"confirm": str(error)}
    except ValueError as error:
        db.rollback()
        raise HTTPException(400, str(error)) from None
    return {"url": f"/precios-pedidos/{key}"}


@router.post("/{batch_id}/borradores")
def prepare_drafts(request: Request, batch_id: UUID, choices: Annotated[
    list[DraftChoice], Field(min_length=1, max_length=supplier_orders.MAX_ROWS)
], db: Session = Depends(get_db)):
    try:
        return dys_drafts.prepare(db, _bulk_batch(db, batch_id), choices, request.state.user.id)
    except ValueError as error:
        db.rollback()
        raise HTTPException(409, str(error)) from None


@router.post("/{batch_id}/borradores/{key}")
def send_draft(batch_id: UUID, key: UUID, db: Session = Depends(get_db)):
    try:
        return dys_drafts.send(db, batch_id, key)
    except ValueError as error:
        raise HTTPException(404, str(error)) from None


def _bulk_view(request, db, batch, group, page, **feedback):
    supplier = db.get(Supplier, batch.supplier_id)
    counts, rows = supplier_bulk_links.page(db, batch, supplier, group, page)
    return templates.TemplateResponse(
        request=request, name="supplier_prices/bulk_links.html",
        context=dict(batch=batch, supplier=supplier, group=group, groups=supplier_bulk_links.GROUPS,
                     counts=counts, rows=rows, display_percent=supplier_markups.display_percent, **feedback),
        status_code=400 if feedback.get("error") else 200,
    )


@router.get("/{batch_id}/vincular")
def bulk_links(request: Request, batch_id: UUID, grupo: Literal["listos", "vinculados", "revisar"] = "listos",
               page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    return _bulk_view(request, db, _bulk_batch(db, batch_id), grupo, page)


async def _bulk_form(request: Request):
    return await request.form()


@router.post("/{batch_id}/vincular")
def confirm_links(request: Request, batch_id: UUID, form=Depends(_bulk_form), db: Session = Depends(get_db)):
    batch = _bulk_batch(db, batch_id)
    selections = {}
    try:
        for raw in form.getlist("line"):
            if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or len(raw) > 9 or int(raw) in selections:
                raise ValueError("Selección inválida o repetida.")
            selections[int(raw)] = (form.get(f"version_{raw}"), form.get(f"factor_{raw}", ""))
        skipped = supplier_bulk_links.confirm(db, batch, selections, request.state.user.id)
        db.commit()
    except ValueError as error:
        db.rollback()
        return _bulk_view(request, db, batch, "listos", 1, error=str(error))
    return _bulk_view(request, db, batch, "listos", 1, saved=len(selections) - len(skipped), skipped=skipped)


def row_context(db, batch_id, line):
    row = db.get(SupplierPriceRow, (batch_id, line))
    if row is None or row.state != "candidate":
        raise HTTPException(404, "No encontramos una fila candidata con ese número.")
    batch = db.get(SupplierPriceBatch, batch_id)
    return batch, row, db.get(Supplier, batch.supplier_id)


def presentation_label(product):
    unit = product.presentation or product.catalog_sale_unit or "Sin unidad sincronizada"
    return f"{product.name} · {unit} · DYS {product.external_id}"


@router.get("/{batch_id}/filas/{line}/presentaciones")
def search_presentations(
    batch_id: UUID, line: LineNumber, q: Annotated[str, Query(max_length=180)] = "", db: Session = Depends(get_db),
):
    row_context(db, batch_id, line)
    if not q.strip():
        return []
    try:
        return [{"key": f"{product.id}:{product.version}", "label": presentation_label(product),
                 "unit": product.catalog_sale_unit}
                for product in supplier_costs.presentation_matches(db, query=q)[:20]]
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


def review_form(
    request, db, batch, row, supplier, *, candidate_id=None, values=None, error=None, status=200,
    preview_markup=None, markup_error=None,
):
    cost = supplier_costs.costs_for_rows(db, batch, [row]).get(row.code)
    amount = cost.effective_cost(row) if cost else None
    selected = db.get(RestockProduct, candidate_id) if candidate_id else None
    if selected and (selected.source != SOURCE or not selected.available):
        selected = None
    if values is None:
        revision = cost.revision if cost else None
        values = {"revision": str(revision.id) if revision else "", **supplier_costs.vat_defaults(supplier)}
        if amount is not None:
            values.update({field: format(getattr(revision, field).normalize(), "f")
                           for field in ("conversion", "discount_pct", "vat_pct", "freight")})
            values.update(vat_mode=revision.vat_mode, vat_recoverable="1" if revision.vat_recoverable else "")
            if candidate_id is None and cost.product.available:
                selected = cost.product
        if selected:
            values["presentation"] = f"{selected.id}:{selected.version}"
            if revision and (selected.id != revision.product_id or selected.catalog_sale_unit != revision.sale_unit):
                values["conversion"] = ""
    ignored = bool(supplier_costs.ignored_codes(db, supplier.id, [row]))
    suggestions, reasons, factor = [], {}, None
    if not ignored and supplier.active and not (cost and cost.superseded):
        if supplier_costs.is_alberto(supplier):
            suggestions, reasons = supplier_suggestions.suggest(db, row)
            factor = supplier_suggestions.pack_factor(row.description)
        else:
            suggestions = supplier_costs.presentation_matches(db, code=row.code, description=row.description)
            reasons = {p.id: f"Código de fábrica exacto · {row.code}" for p in suggestions
                       if p.manufacturer_code == row.code}
    previous = []
    for past_batch, past_row in supplier_costs.previous_rows(db, batch, row):
        past_cost = supplier_costs.costs_for_rows(db, past_batch, [past_row]).get(row.code)
        past_amount = supplier_costs.cost_cents(past_cost.effective_cost(past_row)) if past_cost else None
        previous.append((past_batch, past_row, past_cost, past_amount))
    suggestion = remembered = None
    supplier_matches = False
    if cost and cost.usable(row, supplier_active=supplier.active):
        supplier_matches = supplier_markups.supplier_matches(db, cost, supplier.id)
        if supplier_matches:
            remembered = db.execute(supplier_markups.markup_history(db, cost.product.id).where(
                SupplierMarkupRevision.valid_from <= batch.list_date,
            ).limit(1)).first()
            markup = remembered[0].markup_pct if remembered else supplier_markups.DEFAULT_MARKUP
            suggestion = supplier_markups.calculate(amount, preview_markup if preview_markup is not None else markup)
    current = supplier_price_review.current_prices([cost]).get(cost.product.id) if cost else None
    rounded = supplier_price_review.rounded_price(suggestion)
    merchandise = supplier_costs.cost_with_vat(row.list_cost, supplier, cost.revision if amount is not None else None)
    return templates.TemplateResponse(
        request=request, name="supplier_prices/review.html", status_code=status,
        context={"batch": batch, "row": row, "supplier": supplier, "cost": cost, "previous": previous,
                 "merchandise": supplier_costs.cost_cents(merchandise), "rounded": rounded, "current": current,
                 "difference": supplier_price_review.percent_change(current, rounded),
                 "display_change": supplier_price_review.display_change,
                 "amount": supplier_costs.cost_cents(amount), "suggestions": suggestions[:20],
                 "ignored": ignored, "reasons": reasons, "factor": factor,
                 "more_suggestions": len(suggestions) > 20, "selected": selected,
                 "presentation_label": presentation_label, "vat_modes": supplier_costs.VAT_MODES, "values": values,
                 "error": error, "supplier_matches": supplier_matches, "suggestion": suggestion,
                 "remembered": remembered, "markup_error": markup_error, "temporary_markup": preview_markup is not None,
                 "display_percent": supplier_markups.display_percent, "default_markup": supplier_markups.DEFAULT_MARKUP},
    )


@router.get("/{batch_id}/filas/{line}")
def review_row(
    request: Request, batch_id: UUID, line: LineNumber,
    presentacion: Annotated[int | None, Query(ge=1, le=2147483647)] = None, db: Session = Depends(get_db),
):
    return review_form(request, db, *row_context(db, batch_id, line), candidate_id=presentacion)


@router.post("/{batch_id}/filas/{line}")
def approve_row(
    request: Request, batch_id: UUID, line: LineNumber, form: Annotated[CostForm, Form()], db: Session = Depends(get_db),
):
    batch, row, supplier = row_context(db, batch_id, line)
    values = form.model_dump()
    if not {"vat_mode", "vat_pct", "vat_recoverable"} & form.model_fields_set:
        values.update(supplier_costs.vat_defaults(supplier))
    try:
        supplier_costs.approve_cost(db, batch, row, request.state.user.id, values)
        db.commit()
    except ValueError as error:
        db.rollback()
        selected_id = form.presentation.split(":")[0]
        candidate_id = int(selected_id) if selected_id.isascii() and selected_id.isdecimal() and len(selected_id) <= 10 else None
        if candidate_id and candidate_id > 2147483647:
            candidate_id = None
        return review_form(request, db, batch, row, supplier, candidate_id=candidate_id,
                           values=values, error=str(error), status=409 if isinstance(error, Conflict) else 422)
    return RedirectResponse(f"{router.prefix}/{batch_id}/filas/{line}?aviso=vinculado", status_code=303)


@router.post("/{batch_id}/filas/{line}/ignorar")
def ignore_code(
    request: Request, batch_id: UUID, line: LineNumber, ignorar: Annotated[Literal["0", "1"], Form()],
    db: Session = Depends(get_db),
):
    batch, row, _ = row_context(db, batch_id, line)
    try:
        supplier_costs.set_ignored(db, batch, row, request.state.user.id, ignorar == "1")
        db.commit()
    except ValueError as error:
        db.rollback()
        raise HTTPException(409, str(error)) from None
    return RedirectResponse(f"{router.prefix}/{batch_id}/filas/{line}", status_code=303)


@router.post("/{batch_id}/filas/{line}/preferir")
def choose_supplier(
    request: Request, batch_id: UUID, line: LineNumber, revision: Annotated[int, Form(ge=1, le=2147483647)],
    version: Annotated[str, Form(max_length=10)], db: Session = Depends(get_db),
):
    batch, row, supplier = row_context(db, batch_id, line)
    try:
        supplier_costs.choose_cost_supplier(db, batch, row, revision, version)
        db.commit()
    except ValueError as error:
        db.rollback()
        return review_form(request, db, batch, row, supplier, error=str(error),
                           status=409 if isinstance(error, Conflict) else 422)
    return RedirectResponse(f"{router.prefix}/{batch_id}/filas/{line}?aviso=proveedor", status_code=303)


@router.post("/{batch_id}/filas/{line}/recargo")
def review_markup(
    request: Request, batch_id: UUID, line: LineNumber, form: Annotated[MarkupForm, Form()],
    db: Session = Depends(get_db),
):
    batch, row, supplier = row_context(db, batch_id, line)
    try:
        markup = (supplier_markups.DEFAULT_MARKUP if form.decision == "reset"
                  else supplier_markups.parse_markup(form.markup_pct))
        if form.decision == "preview":
            return review_form(request, db, batch, row, supplier, preview_markup=markup)
        supplier_markups.save_markup(
            db, batch, row, actor_id=request.state.user.id, markup_pct=markup, revision_id=form.revision_id,
            product_version=form.product_version, expected_markup_id=form.markup_id or None,
        )
        db.commit()
    except ValueError as error:
        db.rollback()
        return review_form(request, db, batch, row, supplier, markup_error=str(error),
                           status=409 if isinstance(error, Conflict) else 422)
    return RedirectResponse(f"{router.prefix}/{batch_id}/filas/{line}?aviso=recargo#recargo", status_code=303)
