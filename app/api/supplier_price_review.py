import re
from dataclasses import replace
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.api.access import require_admin
from app.core.database import get_db
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceDecision, SupplierPriceRow
from app.services import supplier_costs, supplier_markups, supplier_price_review as review, supplier_settings
from app.services import supplier_price_publication as publication
from app.services.restock import Conflict
from app.web import templates

router = APIRouter(prefix="/listas-de-proveedores", dependencies=[Depends(require_admin)])
State = Literal["todas", "pendientes", "cambios", "aprobadas", "descartadas", "observaciones", "ausentes"]
Line = Annotated[int, Path(ge=1, le=2147483647)]
SELECTION = re.compile(r"([1-9][0-9]{0,9}):([a-f0-9]{64})")


class Edit(BaseModel):
    line: int = Field(ge=1, le=2147483647)
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Literal["approved", "discarded"] = "approved"
    markup: str = Field(default="", max_length=12)
    expected: str = Field(default="", pattern=r"^(?:[0-9]{1,12})?$")
    revision: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")
    price: str = Field(default="", max_length=12)
    direction: Literal["", "arriba", "abajo", "cercano"] = ""
    step: str = Field(default="", max_length=12)
    reason: str = Field(default="", max_length=300)
    remember: bool = False


EDITS = TypeAdapter(Annotated[list[Edit], Field(min_length=1, max_length=review.PAGE_SIZE)])


def _batch(db, batch_id):
    result = db.execute(select(SupplierPriceBatch, Supplier).join(Supplier)
                        .where(SupplierPriceBatch.id == batch_id)).one_or_none()
    if result is None:
        raise HTTPException(404, "No encontramos esta lista de proveedor.")
    return result


def _render(request, name, batch, supplier, *, status=200, **context):
    return templates.TemplateResponse(
        request=request, name=f"supplier_prices/{name}.html", status_code=status,
        context={"batch": batch, "supplier": supplier, "review_url": f"{router.prefix}/{batch.id}/precios",
                 "cost_cents": supplier_costs.cost_cents, "display_change": review.display_change,
                 "display_percent": supplier_markups.display_percent, "decimal": Decimal,
                 "directions": review.ROUNDING_LABELS, "rounded_price": review.rounded_price,
                 "cost_with_vat": supplier_costs.cost_with_vat, "percent_change": review.percent_change,
                 **context},
    )


def _error(request, batch, supplier, error):
    return _render(request, "price_selection", batch, supplier, error=str(error), items=[],
                   status=409 if isinstance(error, Conflict) else 422)


def _selections(values):
    if not values or len(values) > review.PAGE_SIZE:
        raise ValueError("Seleccioná entre 1 y 25 filas de la página.")
    result = {}
    for value in values:
        match = SELECTION.fullmatch(value)
        if not match or int(match[1]) > 2147483647 or int(match[1]) in result:
            raise ValueError("La selección contiene una línea inválida o repetida.")
        result[int(match[1])] = match[2]
    return result


@router.get("/{batch_id}/precios")
def prices(request: Request, batch_id: UUID, estado: State = "todas", page: Annotated[int, Query(ge=1)] = 1,
           q: Annotated[str, Query(max_length=120)] = "", umbral: Annotated[str, Query(max_length=12)] = "",
           guardado: bool = False, db: Session = Depends(get_db)):
    batch, supplier = _batch(db, batch_id)
    error = None
    threshold = None
    if umbral.strip():
        try:
            threshold = supplier_costs.decimal_field(umbral, "el umbral de variación", 7, 2)
        except ValueError as exc:
            error = str(exc)
    query = q.replace("\0", "").strip()
    rows = review.review_page(db, batch, estado, query, page)
    vat, markup = supplier_settings.defaults(db, supplier)
    items = review.review_rows(db, batch, supplier, rows.items, default_markup=markup) if estado != "ausentes" else []
    actor_ids = {item.decision.decided_by for item in items if item.decision}
    users = dict(db.execute(select(User.id, User.username).where(User.id.in_(actor_ids))).all())
    jobs = {attempt.operation.decision_id: attempt for attempt in publication.attempts(
        db, [item.decision.id for item in items if item.decision and item.decision.state == "approved"], latest=True,
    )}
    return _render(request, "price_list", batch, supplier, rows=rows, items=items, users=users, vat=vat,
                   partial=estado == "ausentes" and db.scalar(select(review.partial_list(batch.id))),
                   current=review.current_prices(item.cost for item in items),
                   states=review.STATES, state=estado, query=query, threshold=threshold, raw_threshold=umbral,
                   error=error, saved=guardado, jobs=jobs, status=422 if error else 200)


@router.post("/{batch_id}/precios/seleccionar")
def select_rows(request: Request, batch_id: UUID, filas: Annotated[list[str], Form()] = (),
                db: Session = Depends(get_db)):
    return _select(request, db, batch_id, filas)


@router.get("/{batch_id}/precios/editar")
def select_single(request: Request, batch_id: UUID, fila: Annotated[str, Query(max_length=75)],
                  db: Session = Depends(get_db)):
    return _select(request, db, batch_id, [fila])


def _select(request, db, batch_id, filas):
    batch, supplier = _batch(db, batch_id)
    try:
        items = review.selected_rows(db, batch, supplier, _selections(filas))
    except ValueError as error:
        return _error(request, batch, supplier, error)
    current = review.current_prices(item.cost for item in items)
    edits = {item.row.line_number: Edit(
        line=item.row.line_number, version=item.version,
        step=str(review.DEFAULT_STEP), direction=review.DEFAULT_DIRECTION,
        expected=str(current.get(item.cost.product.id, "")) if item.cost else "",
        action="discarded" if item.blocker else "approved", markup=format(item.markup_pct.normalize(), "f"),
    ) for item in items}
    return _render(request, "price_selection", batch, supplier, items=items, edits=edits, errors={})


async def _form(request: Request):
    return await request.form()


@router.post("/{batch_id}/precios/previsualizar")
def preview_prices(request: Request, batch_id: UUID, form: Annotated[FormData, Depends(_form)],
                   db: Session = Depends(get_db)):
    batch, supplier = _batch(db, batch_id)
    try:
        selections = _selections(form.getlist("filas"))
        edits = {line: Edit(
            line=line, version=version, action=form.get(f"action-{line}"),
            markup=form.get(f"markup-{line}", ""), expected=form.get(f"expected-{line}", "").strip(),
            price=form.get(f"price-{line}", ""), direction=form.get(f"direction-{line}", ""),
            step=form.get(f"step-{line}", ""), reason=form.get(f"reason-{line}", ""),
            remember=form.get(f"remember-{line}") == "1",
        ) for line, version in selections.items()}
        items = review.selected_rows(db, batch, supplier, selections)
    except ValidationError:
        return _error(request, batch, supplier, "Revisá los valores de las filas seleccionadas.")
    except ValueError as error:
        return _error(request, batch, supplier, error)
    previews, errors = review.prepare(items, edits)
    if errors:
        return _render(request, "price_selection", batch, supplier, items=items, edits=edits, errors=errors, status=422)
    try:
        states = review.read_prices(previews)
    except ValueError as error:
        if any(not edit.expected for edit in edits.values() if edit.action == "approved"):
            return _render(request, "price_selection", batch, supplier, items=items, edits=edits, errors={},
                           error=f"{error} Ingresá el precio actual para comparar.", status=422)
        states = {}
    for line, state in states.items():
        edits[line].expected, edits[line].revision = str(state.price), state.revision
    previews = [replace(item, expected=Decimal(edits[item.item.row.line_number].expected))
                if item.state == "approved" else item for item in previews]
    manual = any(edit.action == "approved" and not edit.revision for edit in edits.values())
    return _render(request, "price_confirmation", batch, supplier, previews=previews, edits=edits,
                   manual=manual, payload=EDITS.dump_json(list(edits.values())).decode())


@router.post("/{batch_id}/precios/confirmar")
def confirm_prices(request: Request, batch_id: UUID, payload: Annotated[str, Form(max_length=32768)],
                   volver: Annotated[bool, Form()] = False, db: Session = Depends(get_db)):
    batch, supplier = _batch(db, batch_id)
    try:
        values = EDITS.validate_json(payload)
        edits = {edit.line: edit for edit in values}
        if len(edits) != len(values):
            raise ValueError("La selección contiene líneas repetidas.")
        _, default_markup = supplier_settings.defaults(db, supplier)
        items = review.selected_rows(db, batch, supplier, {line: edit.version for line, edit in edits.items()},
                                     default_markup=default_markup)
        if volver:
            return _render(request, "price_selection", batch, supplier, items=items, edits=edits, errors={})
        previews, errors = review.prepare(items, edits)
        if not errors:
            states = review.read_prices(previews)
            errors = review.decide(db, batch, edits, request.state.user.id, states, default_markup=default_markup)
        if errors:
            line, message = next(iter(errors.items()))
            raise ValueError(f"Línea {line}. {message}")
        db.commit()
    except ValidationError:
        db.rollback()
        return _error(request, batch, supplier, "Revisá los valores de las filas seleccionadas.")
    except ValueError as error:
        db.rollback()
        return _error(request, batch, supplier, error)
    return RedirectResponse(f"{router.prefix}/{batch.id}/precios?guardado=1", status_code=303)


def _approved_row(db, batch_id, line):
    result = db.execute(select(SupplierPriceDecision, SupplierPriceRow).join(
        SupplierPriceRow, (SupplierPriceRow.batch_id == SupplierPriceDecision.batch_id)
        & (SupplierPriceRow.line_number == SupplierPriceDecision.line_number),
    ).where(SupplierPriceDecision.batch_id == batch_id, SupplierPriceDecision.line_number == line,
            SupplierPriceDecision.state == "approved")).one_or_none()
    if result is None:
        raise HTTPException(404, "No encontramos esta propuesta aprobada.")
    return result


@router.get("/{batch_id}/precios/{line}/publicaciones")
def history(request: Request, batch_id: UUID, line: Line, db: Session = Depends(get_db)):
    batch, supplier = _batch(db, batch_id)
    decision, row = _approved_row(db, batch_id, line)
    attempts = publication.attempts(db, [decision.id])
    users = dict(db.execute(select(User.id, User.username).where(
        User.id.in_({attempt.publication.approved_by for attempt in attempts}),
    )).all())
    return _render(request, "price_publications", batch, supplier, row=row, decision=decision,
                   attempts=attempts, users=users)


@router.get("/{batch_id}/precios/{line}/reaprobar")
def correction(request: Request, batch_id: UUID, line: Line, hasta: UUID | None = None, db: Session = Depends(get_db)):
    batch, supplier = _batch(db, batch_id)
    decision, row = _approved_row(db, batch_id, line)
    after = str(hasta) if hasta else ""
    try:
        state = publication.correction_state(db, decision, after)
    except ValueError as error:
        return _error(request, batch, supplier, error)
    previous = publication.attempts(db, [decision.id], latest=True)
    price = previous[0].operation.new_price if previous else int(decision.approved_price)
    return _render(request, "price_reapproval", batch, supplier, row=row, current=state, after=after, price=price)


@router.post("/{batch_id}/precios/{line}/reaprobar")
def confirm_correction(request: Request, batch_id: UUID, line: Line, expected: Annotated[str, Form(max_length=12)],
                       revision: Annotated[str, Form(max_length=64)], price: Annotated[str, Form(max_length=12)],
                       after: Annotated[str, Form(max_length=36)] = "", db: Session = Depends(get_db)):
    batch, supplier = _batch(db, batch_id)
    decision, _ = _approved_row(db, batch_id, line)
    try:
        new_price = supplier_costs.decimal_field(price, "el precio final en pesos enteros", 12, 0)
        if not new_price:
            raise ValueError("El precio final debe ser mayor que cero.")
        state = publication.correction_state(db, decision, after)
        publication.check_reviewed(state, expected, revision)
        publication.correct(db, decision, after, state, new_price, request.state.user.id)
        db.commit()
    except ValueError as error:
        db.rollback()
        return _error(request, batch, supplier, error)
    return RedirectResponse(f"{router.prefix}/{batch.id}/precios/{line}/publicaciones", status_code=303)
