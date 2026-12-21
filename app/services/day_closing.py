"""Sugerencias de cierre desde cobros ya recibidos y turnos de Caja Mostral, sin consultar la API de MP."""
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from sqlalchemy import select, func
from sqlalchemy.orm import aliased
from app.models.credits import CreditMovement
from app.models.mostral_pos import PosCashShift, PosCreditMPPayment, PosCreditPayment
from app.models.payment import Payment
from app.services.mostral_pos_history import METHODS, payment_breakdown
from app.services.mostral_pos_report import cash_ledger
from app.services.mp_identity import operational_payment


def _approved_mp(db, day, condition):
    return db.scalar(select(func.coalesce(func.sum(Payment.mont), 0)).where(
        Payment.status == "approved", Payment.mont > 0, operational_payment(), condition,
        Payment.date_approved.between(datetime.combine(day, time.min), datetime.combine(day, time.max)))) or Decimal("0.00")


def _paid_credit():
    return select(PosCreditMPPayment.payment_id).where(PosCreditMPPayment.payment_id == Payment.id).exists()


def approved_mp_total(db, day):
    """Ventas por MP del día. El cobro de un fiado no vuelve a contar: ya fue venta al fiarse (MOST-54)."""
    return _approved_mp(db, day, ~_paid_credit())


@dataclass(frozen=True)
class CreditDay:
    """Fiado que cuenta como venta del día y cobros de fiados que no deben contarse otra vez."""
    mostral: Decimal
    web: Decimal
    mp_collections: Decimal
    other_collections: Decimal

    @property
    def total(self):
        return self.mostral + self.web


def credit_day(db, day, summary):
    reversal = aliased(CreditMovement)

    def web_total(kind):
        # Mostral ya aporta sus movimientos por turno; acá sólo lo cargado en Fiados.
        return abs(db.scalar(select(func.coalesce(func.sum(CreditMovement.delta), 0)).where(
            CreditMovement.kind == kind, CreditMovement.entry_date == day, CreditMovement.pos_operation_id.is_(None),
            CreditMovement.deleted_at.is_(None),
            ~select(reversal.id).where(reversal.reversal_of == CreditMovement.id,
                                       reversal.deleted_at.is_(None)).exists())))

    mp_linked = _approved_mp(db, day, _paid_credit())
    return CreditDay(summary.new_debt - summary.debt_reductions, Decimal(web_total("purchase")), Decimal(mp_linked),
                     Decimal(web_total("payment")) + summary.electronic_collections)


def suggested_credit(credit):
    """Vacío si no hubo fiado o si las devoluciones de deuda superan lo fiado."""
    return credit.total if credit.total > 0 else None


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
    debt_reductions: Decimal = Decimal(0)
    electronic_collections: Decimal = Decimal(0)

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
    cash_sales, cash_refunds, new_debt, debt_reductions = db.execute(select(
        *(func.coalesce(func.sum(ledger.c[key]), 0)
          for key in ("cash_sales", "cash_refunds", "new_debt", "debt_reductions")))).one()
    # Transferencia, débito y crédito declarados: podrían haber entrado por MP sin vínculo.
    declared = db.scalars(select(PosCreditPayment.snapshot["payments"]).where(PosCreditPayment.shift_id.in_(closed)))
    electronic_collections = sum((Decimal(part["amount"]) for parts in declared for part in parts
                                  if part["method"] not in {"cash", "mercado_pago"}), Decimal(0))
    # Cobros netos de anulaciones y devoluciones, incluidos los cobros de fiados.
    amounts = {row.label: row.net + row.collections for row in db.execute(payment_breakdown(ledger))} if shifts else {}
    electronic = tuple((METHODS[key], amounts[key]) for key in ("transfer", "debit", "credit_card", "mercado_pago")
                       if amounts.get(key))
    return MostralDay(shifts, open_shifts, Decimal(cash_sales), Decimal(cash_refunds), Decimal(new_debt),
                      Decimal(counted), electronic, Decimal(debt_reductions), electronic_collections)


def suggested_cash(summary):
    """Efectivo para el alta: vacío si no hay turnos cerrados o si las devoluciones en efectivo superan lo vendido."""
    if not summary.closed_shifts or summary.cash < 0:
        return None
    return summary.cash
