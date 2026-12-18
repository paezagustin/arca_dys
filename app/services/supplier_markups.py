"""Precios sugeridos y recargos recordados, a partir de costos de proveedores."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from sqlalchemy import select

from app.models.business import Supplier
from app.models.restock import RestockProductSupplier
from app.models.settings import User
from app.models.supplier_prices import SupplierMarkupRevision, SupplierPriceBatch
from app.services import supplier_costs
from app.services.restock import Conflict, require_version

DEFAULT_MARKUP = Decimal("40")


@dataclass(frozen=True)
class PriceSuggestion:
    markup_pct: Decimal
    price: Decimal
    gross_margin_pct: Decimal
    unrounded_price: Decimal


def calculate(effective_cost, markup_pct):
    with localcontext() as context:
        context.prec = 42
        price = effective_cost * (1 + markup_pct / 100)
        margin = 100 * (price - effective_cost) / price
        return PriceSuggestion(markup_pct, supplier_costs.cost_cents(price), supplier_costs.cost_cents(margin), price)


def parse_markup(value):
    return supplier_costs.decimal_field(value, "el recargo", 3, 4)


def display_percent(value):
    return format(value.normalize(), "f").replace(".", ",")


def matching_products(db, costs, supplier_id):
    chosen, unassigned = set(), set()
    for cost in costs:
        if cost.chosen_supplier_id == supplier_id:
            chosen.add(cost.product.id)
        elif cost.chosen_supplier_id is None:
            unassigned.add(cost.product.id)
    if unassigned:
        others = select(RestockProductSupplier.product_id).join(Supplier).where(
            RestockProductSupplier.product_id.in_(unassigned),
            RestockProductSupplier.supplier_id != supplier_id, Supplier.active,
        )
        unassigned.difference_update(db.scalars(others))
    return chosen | unassigned


def supplier_matches(db, cost, supplier_id):
    return cost.product.id in matching_products(db, [cost], supplier_id)


def markup_history(db, product_id):
    revision = SupplierMarkupRevision
    return (
        select(revision, User.username, SupplierPriceBatch.origin, Supplier.name)
        .join(User, User.id == revision.approved_by)
        .join(SupplierPriceBatch, SupplierPriceBatch.id == revision.batch_id)
        .join(Supplier, Supplier.id == SupplierPriceBatch.supplier_id)
        .where(revision.product_id == product_id)
        .order_by(revision.valid_from.desc(), revision.id.desc())
    )


def save_markup(db, batch, row, *, actor_id, markup_pct, revision_id, product_version, expected_markup_id,
                previous_markup_pct=None):
    supplier_costs.lock_candidate_code(db, batch, row)
    cost = supplier_costs.costs_for_rows(db, batch, [row]).get(row.code)
    if cost is None or cost.revision.id != revision_id:
        raise Conflict("La equivalencia cambió. Volvé a revisar la fila.")
    # Los cambios de equivalencia, unidad y proveedor preferido usan el mismo bloqueo de la ficha.
    db.refresh(cost.product, with_for_update=True)
    require_version(cost.product, product_version)
    cost = supplier_costs.costs_for_rows(db, batch, [row]).get(row.code)
    if not cost.usable(row, supplier_active=True) or not supplier_matches(db, cost, batch.supplier_id):
        raise Conflict("Revisá la equivalencia y el proveedor elegido antes de guardar el recargo.")

    latest = db.scalar(markup_history(db, cost.product.id).limit(1))
    if latest and latest.valid_from > batch.list_date:
        raise Conflict("Ya hay un recargo de fecha posterior. Abrí esa lista o una más reciente.")
    if (latest.id if latest else None) != expected_markup_id:
        raise Conflict("El recargo cambió mientras lo revisabas. Verificá el valor vigente.")
    # La revisión puede partir de un pedido, incluso al volver al predeterminado sin revisiones anteriores.
    previous = previous_markup_pct
    if previous is None:
        previous = latest.markup_pct if latest else DEFAULT_MARKUP
    if markup_pct != previous:
        db.add(SupplierMarkupRevision(
            product_id=cost.product.id, cost_revision_id=revision_id,
            batch_id=batch.id, line_number=row.line_number, valid_from=batch.list_date,
            previous_pct=previous, markup_pct=markup_pct, approved_by=actor_id,
        ))
