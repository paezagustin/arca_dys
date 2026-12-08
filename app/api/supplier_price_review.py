import re
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import require_admin
from app.core.database import get_db
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import SupplierPriceBatch
from app.services import supplier_costs, supplier_markups, supplier_price_review as review
from app.services.restock import Conflict
from app.web import templates

router = APIRouter(prefix="/listas-de-proveedores", dependencies=[Depends(require_admin)])
State = Literal["todas", "pendientes", "aprobadas", "descartadas", "observaciones", "ausentes"]
SELECTION = re.compile(r"([1-9][0-9]{0,9}):([a-f0-9]{64})")


class Edit(BaseModel):
    line: int = Field(ge=1, le=2147483647)
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Literal["approved", "discarded"] = "approved"
    markup: str = Field(default="", max_length=12)
    expected: str = Field(default="", max_length=12)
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
                 "directions": review.ROUNDING_LABELS,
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
    items = review.review_rows(db, batch, supplier, rows.items) if estado != "ausentes" else []
    actor_ids = {item.decision.decided_by for item in items if item.decision}
    users = dict(db.execute(select(User.id, User.username).where(User.id.in_(actor_ids))).all())
    return _render(request, "price_list", batch, supplier, rows=rows, items=items, users=users,
                   states=review.STATES, state=estado, query=query, threshold=threshold, raw_threshold=umbral,
                   error=error, saved=guardado, status=422 if error else 200)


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
    edits = {item.row.line_number: Edit(
        line=item.row.line_number, version=item.version,
        action="discarded" if item.blocker else "approved", markup=format(item.markup_pct.normalize(), "f"),
    ) for item in items}
    return _render(request, "price_selection", batch, supplier, items=items, edits=edits, errors={})


@router.post("/{batch_id}/precios/previsualizar")
async def preview_prices(request: Request, batch_id: UUID, db: Session = Depends(get_db)):
    batch, supplier = _batch(db, batch_id)
    form = await request.form()
    try:
        selections = _selections(form.getlist("filas"))
        edits = {line: Edit(
            line=line, version=version, action=form.get(f"action-{line}"),
            markup=form.get(f"markup-{line}", ""), expected=form.get(f"expected-{line}", ""),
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
    return _render(request, "price_confirmation", batch, supplier, previews=previews, edits=edits,
                   percent_change=review.percent_change, payload=EDITS.dump_json(list(edits.values())).decode())


@router.post("/{batch_id}/precios/confirmar")
def confirm_prices(request: Request, batch_id: UUID, payload: Annotated[str, Form(max_length=32768)],
                   volver: Annotated[bool, Form()] = False, db: Session = Depends(get_db)):
    batch, supplier = _batch(db, batch_id)
    try:
        values = EDITS.validate_json(payload)
        edits = {edit.line: edit for edit in values}
        if len(edits) != len(values):
            raise ValueError("La selección contiene líneas repetidas.")
        if volver:
            items = review.selected_rows(db, batch, supplier, {line: edit.version for line, edit in edits.items()})
            return _render(request, "price_selection", batch, supplier, items=items, edits=edits, errors={})
        errors = review.decide(db, batch, edits, request.state.user.id)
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
