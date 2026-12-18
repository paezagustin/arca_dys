"""Costos aprobados y recargos vigentes por presentación, entre listas y pedidos."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext

from sqlalchemy import select

from app.models.supplier_prices import (
    ReceivedOrder, ReceivedOrderLine, SupplierMarkupRevision, SupplierPriceDecision,
)


@dataclass(frozen=True)
class ApprovedCost:
    product_id: int
    effective_cost: Decimal
    sale_unit: str
    valid_from: date
    source: str
    ref: str
    markup_pct: Decimal | None
    approved_at: datetime
    order_number: str | None = None


def gross_cost(terms):
    return terms.cost if terms.vat_included else terms.cost * (1 + terms.vat_pct / 100)


def latest_decisions(db, product_ids, *, as_of=None):
    decision = SupplierPriceDecision
    query = select(decision).where(decision.product_id.in_(product_ids), decision.state == "approved")
    if as_of is not None:
        query = query.where(decision.list_date <= as_of)
    return {row.product_id: row for row in db.scalars(query.distinct(decision.product_id).order_by(
        decision.product_id, decision.list_date.desc(), decision.decided_at.desc(), decision.id,
    ))}


def latest_revisions(db, product_ids, *, as_of=None):
    revision = SupplierMarkupRevision
    query = select(revision).where(revision.product_id.in_(product_ids))
    if as_of is not None:
        query = query.where(revision.valid_from <= as_of)
    return {row.product_id: row for row in db.scalars(query.distinct(revision.product_id).order_by(
        revision.product_id, revision.valid_from.desc(), revision.approved_at.desc(), revision.id.desc(),
    ))}


def _approved_orders(db, product_ids, as_of):
    line, order = ReceivedOrderLine, ReceivedOrder
    query = select(line, order.order_date, order.number).join(order, order.id == line.order_id).where(
        line.product_id.in_(product_ids), line.product_id.is_not(None),
        line.sale_price.is_not(None), line.operation_id.is_not(None),
        # Una nueva propuesta pisa los términos pero conserva la operación del precio anterior.
        line.proposed.is_(None),
    )
    if as_of is not None:
        query = query.where(order.order_date <= as_of)
    return db.execute(query.distinct(line.product_id).order_by(
        line.product_id, order.order_date.desc(), line.changed_at.desc(), line.order_id, line.position,
    ))


def latest_approved_costs(db, product_ids, *, as_of: date | None = None) -> dict[int, ApprovedCost]:
    ids = set(product_ids)
    if not ids:
        return {}
    result = {}
    for key, row in latest_decisions(db, ids, as_of=as_of).items():
        markup = row.snapshot.get("markup_pct")
        result[key] = ApprovedCost(
            key, row.effective_cost, row.snapshot["sale_unit"], row.list_date, "lista", str(row.id),
            Decimal(markup) if markup is not None else None, row.decided_at,
        )
    for line, day, number in _approved_orders(db, ids, as_of):
        previous = result.get(line.product_id)
        if previous and (previous.valid_from, previous.approved_at) >= (day, line.changed_at):
            continue
        with localcontext() as context:
            context.prec = 42
            amount = gross_cost(line) / line.factor
        result[line.product_id] = ApprovedCost(
            line.product_id, amount, line.price_unit, day, "pedido", f"{line.order_id}/{line.position}",
            line.markup, line.changed_at, number,
        )
    return result


def current_markups(db, product_ids, *, as_of: date | None = None) -> dict[int, tuple[Decimal, str]]:
    """Sólo los recargos recordados de lista y las aprobaciones con ficha de pedidos."""
    ids = set(product_ids)
    if not ids:
        return {}
    revisions = latest_revisions(db, ids, as_of=as_of)
    result = {key: (row.markup_pct, str(row.id)) for key, row in revisions.items()}
    for line, day, _ in _approved_orders(db, ids, as_of):
        revision = revisions.get(line.product_id)
        if not revision or (day, line.changed_at) > (revision.valid_from, revision.approved_at):
            result[line.product_id] = (line.markup, f"{line.order_id}/{line.position}")
    return result
