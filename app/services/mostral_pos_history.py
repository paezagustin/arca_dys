"""Consultas comerciales del POS sobre turnos y operaciones confirmadas."""
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import Integer, Numeric, and_, case, cast, column, func, literal, or_, select, true, union_all
from sqlalchemy.dialects.postgresql import JSONB

from app.models.mostral_pos import (
    PosCashMovement, PosCashShift, PosLateSale, PosOperation, PosOperator, PosSale, PosSaleCorrection, PosStation,
)
from app.models.restock import RestockProduct
from app.services.listings import paginate
from app.services.mostral_pos_cash import checkpoint_rows
from app.services.mostral_pos_report import cash_ledger
from app.services.restock_catalog import SOURCE
from contracts.mostral_pos.v1.models import CashTotals, CreditPaymentCommand, SaleCommand, SaleCorrection


GROUPS = {"day": "Día", "operator": "Operador", "station": "Puesto", "method": "Medio de pago",
          "product": "Producto y presentación", "category": "Rubro"}
METHODS = {"cash": "Efectivo", "transfer": "Transferencia", "debit": "Débito", "credit_card": "Crédito",
           "mercado_pago": "Mercado Pago", "on_account": "Fiado"}
KINDS = {"sale": "Venta", "return": "Devolución", "void": "Anulación",
         "collection": "Cobro de deuda", "deposit": "Ingreso de caja", "withdrawal": "Retiro de caja"}


@dataclass(frozen=True)
class HistoryFilters:
    start: date | None
    end: date | None
    station: UUID | None = None
    operator: UUID | None = None


def _sum(value):
    return func.coalesce(func.sum(value), 0)


def _kind_total(rows, kind):
    return func.coalesce(func.sum(rows.amount).filter(rows.kind == kind), 0)


def _commercial_totals(rows):
    gross = _kind_total(rows, "sale")
    returns = _kind_total(rows, "return")
    voids = _kind_total(rows, "void")
    return (gross.label("gross"), returns.label("returns"), voids.label("voids"),
            (gross - returns - voids).label("net"))


def _array_items(expression, name):
    return func.jsonb_array_elements(expression).table_valued(column("item", JSONB)).render_derived().lateral(name)


def _original_item(array, line, number):
    # El contrato numera desde 1 y el snapshot JSON desde 0.
    return array.op("->", return_type=JSONB)(cast(line[number].astext, Integer) - 1)


def _payment_breakdown(ledger):
    payments = _array_items(ledger.c.snapshot["payments"], "payments")
    allocations = _array_items(ledger.c.snapshot["correction"]["allocations"], "allocations")
    original = _original_item(PosSale.snapshot["payments"], allocations.c.item, "payment_no")
    ordinary = (select(ledger.c.kind, payments.c.item["method"].astext.label("method"),
                       cast(payments.c.item["amount"].astext, Numeric).label("amount"))
                .select_from(ledger.join(payments, true())).where(ledger.c.kind.in_(("sale", "collection"))))
    corrections = (select(ledger.c.kind, original["method"].astext,
                          cast(allocations.c.item["amount"].astext, Numeric))
                   .select_from(ledger.join(PosSale, PosSale.id == ledger.c.sale_id).join(allocations, true())))
    rows = union_all(ordinary, corrections).subquery().c
    return (select(rows.method.label("label"), *_commercial_totals(rows),
                   _kind_total(rows, "collection").label("collections"))
            .group_by(rows.method).order_by(rows.method))


def _line_entries(ledger):
    lines = _array_items(ledger.c.snapshot["lines"], "lines")
    item = lines.c.item
    original = _original_item(PosSale.snapshot["lines"], item, "line_no")

    def fields(line, quantity):
        kind = line["kind"].astext
        return (
            ledger.c.kind, kind.label("line_kind"), line["presentation_id"].astext.label("presentation"),
            line["description"].astext.label("description"), line["category"].astext.label("category"),
            quantity.label("quantity"), cast(item["amount"].astext, Numeric).label("amount"),
        )

    sales = (select(*fields(item, cast(func.coalesce(item["units"].astext, item["net_grams"].astext), Integer)))
             .select_from(ledger.join(lines, true())).where(ledger.c.kind == "sale"))
    corrections = (select(*fields(original, cast(item["quantity"].astext, Integer)))
                   .select_from(ledger.join(PosSale, PosSale.id == ledger.c.sale_id).join(lines, true())))
    return union_all(sales, corrections).subquery()


def _line_breakdown(ledger, group):
    entries = _line_entries(ledger)
    rows = entries.c
    if group == "category":
        catalog = RestockProduct
        category = func.coalesce(rows.category, catalog.catalog_category_name, "Sin rubro registrado")
        source = case((rows.line_kind == "open", "Venta libre"),
                      (catalog.catalog_category_name.is_not(None), "Catálogo actual"), else_="Sin referencia")
        return (select(category.label("label"), source.label("source"), *_commercial_totals(rows))
                .select_from(entries.outerjoin(catalog, and_(catalog.source == SOURCE,
                                                            catalog.external_id == rows.presentation)))
                .group_by(category, source).order_by(category, source))

    description = func.max(rows.description)
    quantity = _sum(case((rows.kind == "sale", rows.quantity), else_=-rows.quantity))
    return (select(description.label("label"), rows.presentation, rows.line_kind,
                   quantity.label("quantity"), *_commercial_totals(rows))
            .where(rows.presentation.is_not(None))
            .group_by(rows.presentation, rows.line_kind).order_by(description, rows.presentation, rows.line_kind))


def _label_ledger(ledger):
    return (select(*ledger.c, PosCashShift.business_date, PosStation.name.label("station"),
                   PosOperator.username.label("operator"))
            .join(PosCashShift, PosCashShift.id == ledger.c.shift_id)
            .join(PosStation, PosStation.id == ledger.c.station_id)
            .join(PosOperator, PosOperator.id == ledger.c.operator_id))


def _breakdown(ledger, rows, group):
    if group == "method":
        return _payment_breakdown(ledger)
    if group in ("product", "category"):
        return _line_breakdown(ledger, group)
    group_field, label_field = {
        "day": ("business_date", "business_date"), "operator": ("operator_id", "operator"),
        "station": ("station_id", "station"),
    }[group]
    key, label = rows[group_field], rows[label_field]
    return (select(label.label("label"), *_commercial_totals(rows),
                   *(_sum(rows[name]).label(name) for name in
                     ("debt_collections", "new_debt", "debt_reductions", "deposits", "withdrawals")))
            .group_by(key, label).order_by(label.desc() if group == "day" else label, key))


def _unsynchronized(shift_ids, station):
    checkpoints = checkpoint_rows(shift_ids).subquery()
    c = checkpoints.c
    late = (select(PosLateSale.shift_id, PosLateSale.station_id, func.count().label("pending"))
            .where(PosLateSale.shift_id.in_(shift_ids), PosLateSale.resolved_at.is_(None))
            .group_by(PosLateSale.shift_id, PosLateSale.station_id).subquery())
    pending = func.coalesce(late.c.pending, 0)
    gaps = c.sale_count != c.last_sale_seq
    unconfirmed = or_(c.reported_seq.is_(None), c.reported_seq != c.last_sale_seq, c.pending_operations > 0, gaps)
    query = (select(c.shift_id, c.name, PosCashShift.business_date, c.pending_operations, pending.label("late_sales"),
                    gaps.label("gaps"), (PosCashShift.closed_at.is_(None) & unconfirmed).label("unconfirmed"))
             .join(PosCashShift, PosCashShift.id == c.shift_id)
             .outerjoin(late, and_(late.c.shift_id == c.shift_id, late.c.station_id == c.id))
             .where(or_(pending > 0, PosCashShift.closed_at.is_(None) & unconfirmed))
             .order_by(PosCashShift.business_date.desc(), c.name, c.shift_id))
    return query.where(c.id == station) if station else query


def read_history(db, filters, group, *, page, group_page, sync_page):
    shifts = select(PosCashShift.id)
    if filters.start:
        shifts = shifts.where(PosCashShift.business_date >= filters.start)
    if filters.end:
        shifts = shifts.where(PosCashShift.business_date <= filters.end)
    source = cash_ledger(shifts).subquery()
    query = select(*source.c)
    if filters.station:
        query = query.where(source.c.station_id == filters.station)
    if filters.operator:
        query = query.where(source.c.operator_id == filters.operator)
    ledger = query.subquery()
    labeled = _label_ledger(ledger).subquery().c
    totals = db.execute(select(_kind_total(ledger.c, "sale").label("gross"),
                               *(_sum(ledger.c[name]).label(name) for name in CashTotals.model_fields))).one()
    operations = select(labeled.id, labeled.kind, labeled.occurred_at, labeled.business_date, labeled.station,
                        labeled.operator, labeled.amount, labeled.late_sales).order_by(
                            labeled.business_date.desc(), labeled.occurred_at.desc(), labeled.id.desc())
    return {
        "totals": totals,
        "operations": paginate(db, operations, page, scalars=False),
        "breakdown": paginate(db, _breakdown(ledger, labeled, group), group_page, scalars=False),
        "synchronization": paginate(db, _unsynchronized(shifts, filters.station), sync_page, scalars=False),
        "stations": db.execute(select(PosStation.id, PosStation.name).order_by(PosStation.name)).all(),
        "operators": db.execute(select(PosOperator.id, PosOperator.username).order_by(PosOperator.username)).all(),
    }


def read_operation(db, operation_id, correction_page):
    source = cash_ledger(select(PosCashShift.id)).subquery()
    row = db.execute(_label_ledger(source).where(source.c.id == operation_id)).one_or_none()
    if row is None:
        return None
    detail = {"operation": row}
    if row.kind == "sale":
        detail["sale"] = SaleCommand.model_validate(row.snapshot, strict=False)
        statement = (select(PosSaleCorrection.id, PosSaleCorrection.kind, PosSaleCorrection.amount,
                            PosOperation.occurred_at)
                     .join(PosOperation, PosOperation.id == PosSaleCorrection.id)
                     .where(PosSaleCorrection.sale_id == operation_id)
                     .order_by(PosOperation.occurred_at, PosSaleCorrection.id))
        detail["corrections"] = paginate(db, statement, correction_page, scalars=False)
    elif row.kind in ("return", "void"):
        detail["correction"] = SaleCorrection.model_validate(row.snapshot, strict=False)
        detail["original"] = SaleCommand.model_validate(db.get(PosSale, row.sale_id).snapshot, strict=False)
    elif row.kind == "collection":
        detail["collection"] = CreditPaymentCommand.model_validate(row.snapshot, strict=False)
    else:
        detail["movement"] = db.get(PosCashMovement, operation_id)
    return detail
