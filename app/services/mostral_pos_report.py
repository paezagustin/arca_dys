"""Consolidación de caja a partir de las operaciones confirmadas del turno."""
from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Uuid, case, cast, func, literal, null, select, union_all
from sqlalchemy.dialects.postgresql import JSONB

from app.models.credits import CreditMovement
from app.models.mostral_pos import (
    PosCashClosure, PosCashMovement, PosCashShift, PosCashShiftStation, PosCreditPayment, PosLateSale,
    PosOperation, PosOperator, PosSale, PosSaleCorrection,
)
from app.services.mostral_pos_cash import PosCashError, checkpoint_ready, shift_details, station_checkpoints
from contracts.mostral_pos.v1.models import CashOperatorReport, CashShiftReport, CashStationReport, CashTotals


def _source(model, shift_ids, kind, amount, **amounts):
    station = getattr(model, "station_id", PosOperation.station_id)
    return (select(model.id, model.shift_id, station.label("station_id"), PosOperation.operator_id,
                   PosOperation.occurred_at, kind.label("kind"), amount.label("amount"),
                   getattr(model, "snapshot", cast(null(), JSONB)).label("snapshot"),
                   getattr(model, "sale_id", cast(null(), Uuid)).label("sale_id"),
                   *(amounts.get(key, literal(0)).label(key) for key in CashTotals.model_fields))
            .select_from(model).join(PosOperation, PosOperation.id == model.id).where(model.shift_id.in_(shift_ids)))


def cash_ledger(shift_ids):
    debt = func.coalesce(CreditMovement.delta, 0)
    is_late = PosLateSale.id.is_not(None) | CreditMovement.after_close.is_(True)
    sales = _source(
        PosSale, shift_ids, literal("sale"), PosSale.total, sales_net=PosSale.total, cash_sales=PosSale.cash_amount,
        electronic_sales=PosSale.total - PosSale.cash_amount - debt, new_debt=debt,
        late_sales=case((is_late, PosSale.total), else_=0), late_cash=case((is_late, PosSale.cash_amount), else_=0),
    ).outerjoin(CreditMovement, CreditMovement.pos_operation_id == PosSale.id).outerjoin(
        PosLateSale, PosLateSale.id == PosSale.id)
    collections = _source(
        PosCreditPayment, shift_ids, literal("collection"), PosCreditPayment.amount,
        debt_collections=PosCreditPayment.amount,
        cash_collections=PosCreditPayment.cash_amount,
        electronic_collections=PosCreditPayment.amount - PosCreditPayment.cash_amount,
    )
    movements = _source(
        PosCashMovement, shift_ids, PosCashMovement.kind, PosCashMovement.amount,
        deposits=case((PosCashMovement.kind == "deposit", PosCashMovement.amount), else_=0),
        withdrawals=case((PosCashMovement.kind == "withdrawal", PosCashMovement.amount), else_=0),
        supplier_withdrawals=case((PosCashMovement.expense_id.is_not(None), PosCashMovement.amount), else_=0),
    )
    corrections = _source(
        PosSaleCorrection, shift_ids, PosSaleCorrection.kind, PosSaleCorrection.amount,
        sales_net=-PosSaleCorrection.amount,
        voids=case((PosSaleCorrection.kind == "void", PosSaleCorrection.amount), else_=0),
        returns=case((PosSaleCorrection.kind == "return", PosSaleCorrection.amount), else_=0),
        cash_refunds=PosSaleCorrection.cash_refund, mp_refunds=PosSaleCorrection.mp_refund,
        debt_reductions=PosSaleCorrection.debt_reduction,
    )
    return union_all(sales, collections, movements, corrections)


def _amounts(db, shift_id):
    amounts = cash_ledger([shift_id]).subquery()
    return db.execute(
        select(amounts.c.station_id, amounts.c.operator_id, PosOperator.username,
               *(func.sum(amounts.c[key]).label(key) for key in CashTotals.model_fields))
        .join(PosOperator, PosOperator.id == amounts.c.operator_id)
        .group_by(amounts.c.station_id, amounts.c.operator_id, PosOperator.username)
        .order_by(PosOperator.username, amounts.c.station_id)
    ).mappings()


def _format_totals(amounts):
    return CashTotals(**{key: format(amounts.get(key, Decimal(0)), ".2f") for key in CashTotals.model_fields})


def read_report(db, shift_id, *, station_id=None):
    # Block changes to this shift while reading its ledger and checkpoints.
    statement = select(PosCashShift).where(PosCashShift.id == UUID(str(shift_id)))
    if station_id is not None:
        statement = statement.join(PosCashShiftStation, PosCashShiftStation.shift_id == PosCashShift.id).where(
            PosCashShiftStation.station_id == station_id)
    shift = db.scalar(statement.with_for_update(of=PosCashShift, read=True))
    if shift is None:
        raise PosCashError(404, "not_found", "No encontramos ese turno.")

    total = defaultdict(Decimal)
    by_station = defaultdict(lambda: defaultdict(Decimal))
    by_operator = defaultdict(lambda: defaultdict(Decimal))
    for row in _amounts(db, shift.id):
        operator = by_operator[row.operator_id, row.username]
        station = by_station[row.station_id]
        for key in CashTotals.model_fields:
            total[key] += row[key]
            station[key] += row[key]
            operator[key] += row[key]

    stations = [
        CashStationReport(station_id=str(row.id), name=row.name, last_sale_seq=row.last_sale_seq,
                          sequence_has_gaps=row.sale_count != row.last_sale_seq,
                          confirmed_sale_seq=row.reported_seq if checkpoint_ready(row) else None,
                          pending_operations=row.pending_operations, totals=_format_totals(by_station[row.id]))
        for row in station_checkpoints(db, shift.id)
    ]
    pending = db.scalar(select(func.count()).select_from(PosLateSale)
                        .where(PosLateSale.shift_id == shift.id, PosLateSale.resolved_at.is_(None)))
    closed_by = db.scalar(select(PosOperator.username).select_from(PosCashClosure)
                          .join(PosOperation, PosOperation.id == PosCashClosure.operation_id)
                          .join(PosOperator, PosOperator.id == PosOperation.operator_id)
                          .where(PosCashClosure.shift_id == shift.id))
    return CashShiftReport(
        shift=shift_details(db, statement), closed_at=shift.closed_at, closed_by=closed_by,
        totals=_format_totals(total), stations=stations,
        operators=[CashOperatorReport(operator_id=str(operator_id), username=username, totals=_format_totals(amounts))
                   for (operator_id, username), amounts in by_operator.items()],
        pending_late_sales=pending,
    )
