"""Consolidación de caja a partir de las operaciones confirmadas del turno."""
from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Uuid, case, cast, func, literal, null, select, union_all
from sqlalchemy.dialects.postgresql import JSONB

from app.models.business import BusinessEntry, Supplier
from app.models.credits import CreditMovement
from app.models.settings import User
from app.models.mostral_pos import (
    PosCashClosure, PosCashMovement, PosCashShift, PosCashShiftStation, PosCreditPayment, PosLateSale,
    PosOperation, PosOperator, PosSale, PosSaleCorrection,
)
from app.services.mostral_pos_cash import BUENOS_AIRES, PosCashError, checkpoint_ready, shift_details, station_checkpoints
from contracts.mostral_pos.v1.models import (
    CashOperatorReport, CashShiftReport, CashStationReport, CashTotals, ClosingDetail, MethodTotals, ShiftEvent,
)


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
    is_late = PosLateSale.after_close.is_(True) | CreditMovement.after_close.is_(True)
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
    ).where(PosCashMovement.active)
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


def read_report(db, shift_id, *, station_id=None, detail=True, readonly_snapshot=False):
    # Block changes to this shift while reading its ledger and checkpoints.
    statement = select(PosCashShift).where(PosCashShift.id == UUID(str(shift_id)))
    if station_id is not None:
        statement = statement.join(PosCashShiftStation, PosCashShiftStation.shift_id == PosCashShift.id).where(
            PosCashShiftStation.station_id == station_id)
    # PostgreSQL no admite FOR SHARE en una instantánea REPEATABLE READ de solo lectura.
    shift = db.scalar(statement if readonly_snapshot else statement.with_for_update(of=PosCashShift, read=True))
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
    if shift.closed_at and closed_by is None:
        closed_by = db.scalar(select(User.username).join(PosCashClosure, User.id == PosCashClosure.admin_id)
                              .where(PosCashClosure.shift_id == shift.id))
    return CashShiftReport(
        shift=shift_details(db, statement), closed_at=shift.closed_at, closed_by=closed_by,
        totals=_format_totals(total), stations=stations,
        operators=[CashOperatorReport(operator_id=str(operator_id), username=username, totals=_format_totals(amounts))
                   for (operator_id, username), amounts in by_operator.items()],
        pending_late_sales=pending,
        closing=_closing(db, shift.id, stations, total) if detail else None,
    )


def _closing(db, shift_id, stations, totals):
    names = {s.station_id: s.name for s in stations}
    tickets = defaultdict(int)
    sales = defaultdict(lambda: defaultdict(Decimal))
    collections = defaultdict(lambda: defaultdict(Decimal))
    # Proyectar sólo los pagos. Una venta mixta sigue siendo un solo ticket.
    for model, target in ((PosSale, sales), (PosCreditPayment, collections)):
        rows = db.execute(select(model.station_id, model.snapshot["payments"]).where(model.shift_id == shift_id))
        for station, payments in rows:
            for scope in (str(station), None):
                if model is PosSale:
                    tickets[scope] += 1
                for payment in payments:
                    target[scope][payment["method"]] += Decimal(payment["amount"])

    def breakdown(scope):
        return MethodTotals(tickets=tickets[scope], gross=format(sum(sales[scope].values(), Decimal(0)), ".2f"),
                            sales={k: format(v, ".2f") for k, v in sales[scope].items()},
                            collections={k: format(v, ".2f") for k, v in collections[scope].items()})

    def event(operation, kind, amount, reason, supplier=None, method=None, sale_id=None):
        return ShiftEvent(time=operation.occurred_at.astimezone(BUENOS_AIRES).strftime("%H:%M"),
                          station=names[str(operation.station_id)], kind=kind, amount=format(amount, ".2f"),
                          reason=reason, supplier=supplier, method=method, sale_id=str(sale_id) if sale_id else None)

    movements = []
    cash = (select(PosCashMovement, PosOperation, BusinessEntry, Supplier.name)
            .join(PosOperation, PosOperation.id == PosCashMovement.id)
            .outerjoin(BusinessEntry, BusinessEntry.id == PosCashMovement.expense_id)
            .outerjoin(Supplier, Supplier.id == BusinessEntry.supplier_id)
            .where(PosCashMovement.shift_id == shift_id, PosCashMovement.active))
    for move, op, expense, name in db.execute(cash):
        reason = move.reason
        if expense and expense.pos_operation_id:
            reason = expense.description or ("Pago a proveedor" if name else "Gasto del local")
        movements.append((op.occurred_at, event(op, move.kind, move.amount, reason, name, "cash")))
    other = (select(BusinessEntry, PosOperation, Supplier.name)
             .join(PosOperation, PosOperation.id == BusinessEntry.pos_operation_id)
             .outerjoin(Supplier, Supplier.id == BusinessEntry.supplier_id)
             .where(BusinessEntry.pos_shift_id == shift_id, BusinessEntry.active, BusinessEntry.payment_method != "cash",
                    # Un retiro corregido después del cierre ya figura arriba, con el importe del arqueo.
                    ~select(PosCashMovement.id).where(PosCashMovement.expense_id == BusinessEntry.id,
                                                     PosCashMovement.active).exists()))
    for expense, op, name in db.execute(other):
        movements.append((op.occurred_at, event(op, "supplier_payment", expense.amount, expense.description,
                                                name or "Gasto del local", expense.payment_method)))
    corrections = db.execute(select(PosSaleCorrection, PosOperation)
                             .join(PosOperation, PosOperation.id == PosSaleCorrection.id)
                             .where(PosSaleCorrection.shift_id == shift_id)
                             .order_by(PosOperation.occurred_at, PosOperation.id))
    return ClosingDetail(
        total=breakdown(None), stations={station: breakdown(station) for station in names},
        movements=[row for _, row in sorted(movements, key=lambda pair: pair[0])],
        corrections=[event(op, row.kind, row.amount, row.snapshot["correction"]["reason"], sale_id=row.sale_id)
                     for row, op in corrections],
        # Las ventas tardías conciliadas integran las ventas comerciales, nunca el arqueo congelado.
        cash_at_close=format(totals["cash_sales"] - totals["late_cash"], ".2f"),
    )
