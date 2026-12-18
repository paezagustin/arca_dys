"""Vista previa y confirmación local de propuestas de precios."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, localcontext
from hashlib import sha256
import json
from time import monotonic
from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from app.models.business import Supplier
from app.models.restock import RestockProduct
from app.models.supplier_prices import (
    SupplierCostRevision, SupplierIgnoredCode, SupplierPriceBatch, SupplierPriceDecision, SupplierPricePart,
    SupplierPriceRow,
)
from app.services import (
    dys_prices, supplier_costs, supplier_current, supplier_markups, supplier_price_publication as publication,
    supplier_settings,
)
from app.services.listings import paginate
from app.services.restock import Conflict

STATES = {
    "todas": "Todas", "pendientes": "Candidatas pendientes", "cambios": "Cambios de costo pendientes", "aprobadas": "Aprobadas",
    "descartadas": "Descartadas", "observaciones": "Observaciones del CSV", "ausentes": "Ausentes de la lista",
}
ROUNDING = {"arriba": ROUND_CEILING, "abajo": ROUND_FLOOR, "cercano": ROUND_HALF_UP}
ROUNDING_LABELS = {"arriba": "Hacia arriba", "abajo": "Hacia abajo", "cercano": "Al más cercano, mitad hacia arriba"}
MAX_PRICE = Decimal("999999999999")
PAGE_SIZE = 25
DEFAULT_STEP = Decimal(100)
DEFAULT_DIRECTION = "arriba"


@dataclass(frozen=True)
class ReviewRow:
    row: SupplierPriceRow
    decision: SupplierPriceDecision | None
    cost: supplier_costs.ListCost | None
    amount: Decimal | None
    previous: Decimal | None
    previous_source: tuple | None
    variation: Decimal | None
    markup_pct: Decimal
    markup_id: int | None
    blocker: str | None
    suggestion: supplier_markups.PriceSuggestion | None
    version: str
    ignored: bool
    previous_order: str | None


@dataclass(frozen=True)
class Preview:
    item: ReviewRow
    state: str
    reason: str | None = None
    expected: Decimal | None = None
    price: Decimal | None = None
    suggestion: supplier_markups.PriceSuggestion | None = None
    remember: bool = False
    step: Decimal | None = None
    direction: str = ""


def undecided_candidate(supplier_id):
    return (
        (SupplierPriceRow.state == "candidate")
        & ~select(SupplierIgnoredCode.code).where(
            SupplierIgnoredCode.supplier_id == supplier_id, SupplierIgnoredCode.code == SupplierPriceRow.code,
            SupplierIgnoredCode.ignored,
        ).correlate_except(SupplierIgnoredCode).exists()
        & ~select(SupplierPriceDecision.id).where(
            SupplierPriceDecision.batch_id == SupplierPriceRow.batch_id,
            SupplierPriceDecision.line_number == SupplierPriceRow.line_number,
        ).exists()
    )


def partial_list(batch_id):
    return select(SupplierPricePart.number).where(
        SupplierPricePart.batch_id == batch_id, SupplierPricePart.partial,
    ).exists()


def last_list(db, batch):
    if db.scalar(select(partial_list(batch.id))):
        return None
    return db.scalar(select(SupplierPriceBatch).where(
        SupplierPriceBatch.supplier_id == batch.supplier_id,
        SupplierPriceBatch.list_date < batch.list_date,
        SupplierPriceBatch.state != "rejected", ~partial_list(SupplierPriceBatch.id),
    ).order_by(SupplierPriceBatch.list_date.desc(), SupplierPriceBatch.uploaded_at.desc(),
               SupplierPriceBatch.id.desc()).limit(1))


def review_page(db, batch, state, query, page):
    row, decision = SupplierPriceRow, SupplierPriceDecision
    statement = select(row).where(row.batch_id == batch.id)
    if state == "pendientes":
        statement = statement.where(undecided_candidate(batch.supplier_id))
    elif state == "cambios":
        statement = statement.where(row.line_number.in_(changed_lines(db, batch)))
    elif state in {"aprobadas", "descartadas"}:
        statement = statement.join(decision, (decision.batch_id == row.batch_id)
                                   & (decision.line_number == row.line_number))
        statement = statement.where(decision.state == ("approved" if state == "aprobadas" else "discarded"))
    elif state == "observaciones":
        statement = statement.where(row.state != "candidate")
    elif state == "ausentes":
        previous = last_list(db, batch)
        current = aliased(row)
        statement = select(row).where(
            row.batch_id == (previous.id if previous else None), row.state == "candidate",
            ~select(current.line_number).where(current.batch_id == batch.id, current.code == row.code).exists(),
        )
    if query:
        statement = statement.where(or_(row.code.icontains(query, autoescape=True),
                                        row.description.icontains(query, autoescape=True)))
    return paginate(db, statement.order_by(row.line_number), page, size=PAGE_SIZE)


def _prior_rows(db, batch, costs):
    if not costs:
        return {}
    row, source = SupplierPriceRow, SupplierPriceBatch
    pairs = db.execute(
        select(source, row).join(row, row.batch_id == source.id).where(
            source.supplier_id == batch.supplier_id, source.list_date < batch.list_date,
            row.state == "candidate", row.code.in_(costs),
        ).distinct(row.code).order_by(
            row.code, source.list_date.desc(), source.uploaded_at.desc(), source.id.desc(),
        )
    ).all()
    # Usar las condiciones históricas de cada lista y comparar sólo la misma base vendible.
    rows_by_batch = {}
    for earlier_batch, row in pairs:
        rows_by_batch.setdefault(earlier_batch, []).append(row)
    previous = {}
    for earlier_batch, rows in rows_by_batch.items():
        earlier = supplier_costs.costs_for_rows(db, earlier_batch, rows)
        for row in rows:
            old, current = earlier.get(row.code), costs[row.code]
            if old and (old.revision.product_id, old.revision.sale_unit) == (
                current.revision.product_id, current.revision.sale_unit,
            ):
                amount = old.effective_cost(row)
                if amount is not None:
                    ref = ("lista", str(earlier_batch.id), row.line_number, old.revision.id)
                    previous[row.code] = (amount, ref, (earlier_batch.list_date, earlier_batch.uploaded_at))
    return previous


def rounded_price(suggestion, step=DEFAULT_STEP, direction=DEFAULT_DIRECTION):
    if suggestion is None:
        return None
    with localcontext() as context:
        context.prec = 64
        return (suggestion.unrounded_price / step).to_integral_value(rounding=ROUNDING[direction]) * step


def current_prices(costs):
    """Lectura informativa de la página. La aprobación exige una lectura nueva."""
    prices = {}
    deadline = monotonic() + 8
    try:
        client = dys_prices.configured_client()
        if not client:
            return prices
        for cost in costs:
            if monotonic() >= deadline:
                break
            if not cost or cost.product.id in prices:
                continue
            try:
                identifier = publication.external_id(cost.product.external_id)
            except ValueError:
                continue
            prices[cost.product.id] = client.product(identifier).price
    except dys_prices.DysPriceError:
        # No repetir un fallo de red por cada artículo de la página.
        pass
    return prices


def percent_change(previous, current):
    if not previous or current is None:
        return None
    with localcontext() as context:
        context.prec = 64
        return (Decimal(current) - Decimal(previous)) * 100 / Decimal(previous)


def display_change(value):
    with localcontext() as context:
        context.prec = 64
        return supplier_markups.display_percent(supplier_costs.cost_cents(value))


def _digest(values):
    return sha256(json.dumps(values, separators=(",", ":"), default=str).encode()).hexdigest()


def _reference(batch, row, cost, approved, current, prior):
    previous, previous_source, since = prior.get(row.code, (None, None, None))
    if approved and approved.list_date < batch.list_date and approved.snapshot["sale_unit"] == cost.revision.sale_unit:
        previous, previous_source = approved.effective_cost, ("aprobación", str(approved.id))
        since = (approved.list_date, approved.decided_at)
    if (current and current.source == "pedido" and current.valid_from <= batch.list_date
            and current.sale_unit == cost.revision.sale_unit
            and (since is None or (current.valid_from, current.approved_at) > since)):
        return current.effective_cost, ("pedido", current.ref)
    return previous, previous_source


def changed_lines(db, batch):
    supplier = db.get(Supplier, batch.supplier_id)
    if not supplier.active:
        return []
    rows = db.scalars(select(SupplierPriceRow).where(
        SupplierPriceRow.batch_id == batch.id, undecided_candidate(batch.supplier_id),
        SupplierPriceRow.code.in_(select(SupplierCostRevision.code).where(
            SupplierCostRevision.supplier_id == batch.supplier_id,
            SupplierCostRevision.valid_from <= batch.list_date,
        )),
    )).all()
    costs = supplier_costs.costs_for_rows(db, batch, rows)
    product_ids = {c.product.id for c in costs.values()}
    latest = supplier_current.latest_decisions(db, product_ids)
    current = supplier_current.latest_approved_costs(db, product_ids, as_of=batch.list_date)
    prior = _prior_rows(db, batch, costs)
    changed = []
    for row in rows:
        cost = costs.get(row.code)
        if not cost or not cost.usable(row, supplier_active=supplier.active):
            continue
        key = cost.product.id
        previous, source = _reference(batch, row, cost, latest.get(key), current.get(key), prior)
        if previous is None:
            continue
        amount = cost.effective_cost(row)
        if source[0] == "pedido":
            amount, previous = supplier_costs.cost_cents(amount), supplier_costs.cost_cents(previous)
        if amount != previous:
            changed.append(row.line_number)
    return changed


def review_rows(db, batch, supplier, rows, *, default_markup=None):
    if default_markup is None:
        _, default_markup = supplier_settings.defaults(db, supplier)
    costs = supplier_costs.costs_for_rows(db, batch, rows)
    product_ids = {cost.product.id for cost in costs.values()}
    decision = SupplierPriceDecision
    decisions = {item.line_number: item for item in db.scalars(select(decision).where(
        decision.batch_id == batch.id, decision.line_number.in_([row.line_number for row in rows]),
    ))}
    # Los bloqueos y el control de versión de save_markup sólo consideran listas, incluso futuras.
    latest = supplier_current.latest_decisions(db, product_ids)
    revisions = supplier_current.latest_revisions(db, product_ids)
    current = supplier_current.latest_approved_costs(db, product_ids, as_of=batch.list_date)
    markups = supplier_current.current_markups(db, product_ids, as_of=batch.list_date)
    matching = supplier_markups.matching_products(db, costs.values(), supplier.id)
    prior = _prior_rows(db, batch, costs)
    ignored = supplier_costs.ignored_codes(db, batch.supplier_id, rows)
    items = []
    for row in rows:
        cost = costs.get(row.code) if row.state == "candidate" else None
        key = cost.product.id if cost else None
        items.append(_review_row(
            batch, supplier, row, decisions.get(row.line_number), cost, prior,
            matches=key in matching, approved=latest.get(key), current=current.get(key),
            markup=revisions.get(key), default_markup=markups.get(key, (default_markup, None)),
            ignored=row.state == "candidate" and row.code in ignored,
        ))
    return items


def _review_row(batch, supplier, row, decision, cost, prior, *, matches, approved, current, markup, default_markup, ignored):
    previous, previous_source = _reference(batch, row, cost, approved, current, prior)
    previous_order = None
    if previous_source and previous_source[0] == "pedido":
        number = f" N° {current.order_number}" if current.order_number else ""
        previous_order = f"aprobado en pedido{number} del {current.valid_from:%d/%m}"
    amount = cost.effective_cost(row) if cost else None
    blocker = None
    if row.state != "candidate":
        blocker = row.error or "Revisá la observación del CSV."
    elif ignored:
        blocker = "Código ignorado"
    elif cost is None:
        blocker = "Pendiente de vincular"
    elif not cost.usable(row, supplier_active=supplier.active):
        blocker = "Revisá la equivalencia, la ficha y el proveedor."
    elif not matches:
        blocker = "Elegí este proveedor en la equivalencia para usar su costo."
    elif approved and approved.list_date >= batch.list_date:
        blocker = "La presentación ya tiene un costo aprobado de esta fecha o posterior."
    elif markup and markup.valid_from > batch.list_date:
        blocker = "La presentación ya tiene un recargo de fecha posterior."
    markup_pct, markup_ref = default_markup
    markup_id = markup.id if markup else None
    version = _digest([
        batch.id, row.line_number, supplier.active, decision.id if decision else None,
        cost.revision.id if cost else None, cost.product.version if cost else None,
        cost.chosen_supplier_id if cost else None, approved.id if approved else None,
        markup_id, markup_ref, markup_pct, current.approved_at if current and current.source == "pedido" else None,
        previous_source, previous, amount, blocker,
    ])
    return ReviewRow(row, decision, cost, amount, previous, previous_source, percent_change(previous, amount),
                     markup_pct, markup_id, blocker,
                     supplier_markups.calculate(amount, markup_pct) if blocker is None else None, version, ignored,
                     previous_order)


def selected_rows(db, batch, supplier, selections, *, default_markup=None):
    if not selections or len(selections) > PAGE_SIZE:
        raise ValueError("Seleccioná entre 1 y 25 filas de la página.")
    rows = db.scalars(select(SupplierPriceRow).where(
        SupplierPriceRow.batch_id == batch.id, SupplierPriceRow.line_number.in_(selections),
    ).order_by(SupplierPriceRow.line_number)).all()
    if len(rows) != len(selections):
        raise ValueError("Hay una línea que no pertenece a esta lista.")
    items = review_rows(db, batch, supplier, rows, default_markup=default_markup)
    for item in items:
        if item.ignored or item.decision or item.version != selections[item.row.line_number]:
            raise Conflict(f"Línea {item.row.line_number}. La fila cambió. Volvé a revisar la lista.")
    return items


def _whole(value, label):
    return supplier_costs.decimal_field(value, label, 12, 0)


def _prepare_row(item, edit):
    if edit.action == "discarded":
        reason = edit.reason.strip()
        if not reason or "\0" in reason:
            raise ValueError("Ingresá el motivo para descartar la fila.")
        return Preview(item, "discarded", reason=reason)
    if item.blocker:
        raise ValueError(item.blocker)
    markup_pct = supplier_markups.parse_markup(edit.markup)
    suggestion = supplier_markups.calculate(item.amount, markup_pct)
    step = None
    if edit.price.strip():
        final = _whole(edit.price, "el precio final en pesos enteros")
    elif edit.direction:
        step = _whole(edit.step, "el múltiplo de redondeo en pesos enteros")
        if not step:
            raise ValueError("Indicá un múltiplo mayor que cero.")
        final = rounded_price(suggestion, step, edit.direction)
    else:
        final = suggestion.unrounded_price
    if not 0 < final <= MAX_PRICE or final != final.to_integral_value():
        raise ValueError("Indicá el precio final en pesos enteros o elegí cómo redondear.")
    return Preview(item, "approved", price=final.to_integral_value(),
                   suggestion=suggestion, remember=edit.remember, step=step, direction=edit.direction if step else "")


def prepare(items, edits):
    result, errors = [], {}
    products = set()
    for item in items:
        line = item.row.line_number
        try:
            preview = _prepare_row(item, edits[line])
            if preview.state == "approved":
                product_id = item.cost.product.id
                if product_id in products:
                    raise ValueError("Seleccioná un solo código por presentación para aprobar.")
                products.add(product_id)
            result.append(preview)
        except ValueError as error:
            errors[line] = str(error)
    return result, errors


def read_prices(previews):
    approved = [item for item in previews if item.state == "approved"]
    if not approved:
        return {}
    client = dys_prices.require_client()
    states = {}
    for item in approved:
        line = item.item.row.line_number
        try:
            states[line] = client.product(publication.external_id(item.item.cost.product.external_id))
        except ValueError as error:
            raise ValueError(f"Línea {line}. {error}") from None
    return states


def decide(db, batch, edits, actor_id, states, *, default_markup):
    # Serializar decisiones del mismo lote. Los códigos y las fichas se bloquean
    # también para coordinar con equivalencias, catálogo y recargos existentes.
    db.refresh(batch, with_for_update=True)
    selections = {line: edit.version for line, edit in edits.items()}
    codes = db.scalars(select(SupplierPriceRow.code).where(
        SupplierPriceRow.batch_id == batch.id, SupplierPriceRow.line_number.in_(selections),
        SupplierPriceRow.state == "candidate",
    ).distinct().order_by(SupplierPriceRow.code))
    for code in codes:
        supplier_costs.lock_code(db, batch.supplier_id, code)
    supplier = db.get(Supplier, batch.supplier_id, with_for_update={"read": True}, populate_existing=True)
    items = selected_rows(db, batch, supplier, selections, default_markup=default_markup)
    product_ids = {item.cost.product.id for item in items if item.cost}
    db.scalars(select(RestockProduct).where(RestockProduct.id.in_(product_ids)).order_by(RestockProduct.id)
               .with_for_update().execution_options(populate_existing=True)).all()
    items = selected_rows(db, batch, supplier, selections, default_markup=default_markup)
    previews, errors = prepare(items, edits)
    if errors:
        return errors
    operations = []
    for preview in previews:
        line = preview.item.row.line_number
        state = states.get(line)
        if preview.state == "approved":
            if state is None or state.product_id != publication.external_id(preview.item.cost.product.external_id):
                raise Conflict(f"Línea {line}. La ficha cambió. Volvé a revisar la lista.")
            publication.check_reviewed(state, edits[line].expected, edits[line].revision)
        decision_id = _save(db, batch, preview, actor_id, state)
        if state is not None:
            operations.append((decision_id, decision_id, state, preview.price))
    if operations:
        publication.queue(db, operations, actor_id)
    return {}


def _save(db, batch, preview, actor_id, state):
    item, suggestion = preview.item, preview.suggestion
    cost = item.cost
    snapshot = {
        "external_id": cost.product.external_id if cost else None,
        "sale_unit": cost.revision.sale_unit if cost else None,
        "product_version": cost.product.version if cost else None,
        "previous_cost": str(item.previous) if item.previous is not None else None,
        "previous_source": item.previous_source,
        "previous_order": item.previous_order,
        "reviewed_cost": str(item.amount) if item.amount is not None else None,
        "cost_variation_pct": str(item.variation) if item.variation is not None else None,
        "previous_markup": str(item.markup_pct),
        "previous_markup_id": item.markup_id,
        "conversion": str(cost.revision.conversion) if cost and item.amount is not None else None,
        "merchandise": str(supplier_costs.cost_with_vat(item.row.list_cost, cost.revision))
        if cost and item.amount is not None else None,
    }
    if suggestion:
        snapshot.update(markup_pct=str(suggestion.markup_pct), suggested_price=str(suggestion.price),
                        remember=preview.remember, rounding_step=str(preview.step) if preview.step else None,
                        rounding_direction=preview.direction or None, price_source="dys",
                        expected_revision=state.revision)
        if preview.remember:
            supplier_markups.save_markup(
                db, batch, item.row, actor_id=actor_id, markup_pct=suggestion.markup_pct,
                revision_id=cost.revision.id, product_version=str(cost.product.version), expected_markup_id=item.markup_id,
                previous_markup_pct=item.markup_pct,
            )
    decision_id = uuid4()
    db.add(SupplierPriceDecision(
        id=decision_id, batch_id=batch.id, line_number=item.row.line_number, state=preview.state,
        list_date=batch.list_date, product_id=cost.product.id if cost else None,
        cost_revision_id=cost.revision.id if cost else None,
        effective_cost=item.amount if suggestion else None, expected_price=state.price if state else None,
        approved_price=preview.price,
        reason=preview.reason, snapshot=snapshot, decided_by=actor_id,
    ))
    return decision_id
