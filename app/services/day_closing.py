"""Sugerencias de cierre desde cobros ya recibidos y turnos de Caja Mostral, sin consultar la API de MP."""
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from sqlalchemy import select, func
from app.models.mostral_pos import PosCashShift
from app.models.payment import Payment
from app.services.mostral_pos_history import METHODS, payment_breakdown
from app.services.mostral_pos_report import cash_ledger
from app.services.mp_identity import operational_payment


def approved_mp_total(db, day):
    return db.scalar(select(func.coalesce(func.sum(Payment.mont), 0)).where(
        Payment.status == "approved", Payment.mont > 0, operational_payment(),
        Payment.date_approved.between(datetime.combine(day, time.min), datetime.combine(day, time.max)))) or Decimal("0.00")


@dataclass(frozen=True)
class MostralDay:
    """Totales de los turnos cerrados de Caja Mostral con esa fecha comercial (MOST-37)."""
    closed_shifts: int
    open_shifts: int
    cash_sales: Decimal
    cash_refunds: Decimal
    new_debt: Decimal
    counted_cash: Decimal
    electronic: tuple[tuple[str, Decimal], ...] = ()

    @property
    def cash(self):
        # Decisión del 14/12: lo vendido en efectivo según el sistema, neto de devoluciones,
        # de todos los puestos. El efectivo contado queda aparte como control.
        return self.cash_sales - self.cash_refunds


def mostral_day(db, day):
    closed = select(PosCashShift.id).where(PosCashShift.business_date == day, PosCashShift.closed_at.is_not(None))
    open_shifts = db.scalar(select(func.count()).select_from(PosCashShift).where(
        PosCashShift.business_date == day, PosCashShift.closed_at.is_(None)))
    shifts, counted = db.execute(select(func.count(), func.coalesce(func.sum(PosCashShift.counted_cash), 0))
                                 .where(PosCashShift.id.in_(closed))).one()
    ledger = cash_ledger(closed).subquery()
    cash_sales, cash_refunds, new_debt = db.execute(select(
        *(func.coalesce(func.sum(ledger.c[key]), 0) for key in ("cash_sales", "cash_refunds", "new_debt")))).one()
    # Cobros netos de anulaciones y devoluciones, incluidos los cobros de fiados.
    amounts = {row.label: row.net + row.collections for row in db.execute(payment_breakdown(ledger))} if shifts else {}
    electronic = tuple((METHODS[key], amounts[key]) for key in ("transfer", "debit", "credit_card", "mercado_pago")
                       if amounts.get(key))
    return MostralDay(shifts, open_shifts, Decimal(cash_sales), Decimal(cash_refunds), Decimal(new_debt),
                      Decimal(counted), electronic)


def suggested_cash(summary):
    """Efectivo para el alta: vacío si no hay turnos cerrados o si las devoluciones en efectivo superan lo vendido."""
    if not summary.closed_shifts or summary.cash < 0:
        return None
    return summary.cash
