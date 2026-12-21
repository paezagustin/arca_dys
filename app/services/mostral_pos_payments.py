"""Evidencia MP canónica para ventas POS, sin llamadas ni efectos externos."""
import re
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.core import config
from app.models.mostral_pos import PosCreditMPPayment, PosSaleMPPayment
from app.models.payment import Payment
from app.services.mostral_pos_cash import PosCashError
from app.services.mp_identity import operational_payment
from app.services.payments import STATUSES
from contracts.mostral_pos.v1.models import MPPaymentStatus


def _mp_payment(db, reference, *, lock=False):
    if not re.fullmatch(r"[0-9]{1,50}", reference) and not (
            config.INTEGRATIONS_MODE == "mock" and re.fullmatch(r"SIM-[a-zA-Z0-9_-]{1,46}", reference)):
        return None
    query = select(Payment).where(Payment.id_payment_mp == reference, operational_payment())
    return db.scalar(query.with_for_update() if lock else query)


def _evidence_state(row, amount):
    if row is None or row.status not in STATUSES:
        return "unknown"
    if row.mont != amount or not isinstance(row.raw_json, dict) or row.raw_json.get("currency_id") != "ARS":
        return "mismatch"
    if row.status == "approved" and row.date_approved is None:
        return "unknown"
    return row.status


def _status(reference, amount, state):
    return MPPaymentStatus(reference=reference, amount=format(amount, ".2f"), state=state)


def _linked(db, payment_id):
    return any(db.get(model, payment_id) is not None for model in (PosSaleMPPayment, PosCreditMPPayment))


def lookup_mp_payment(db, reference, amount):
    row = _mp_payment(db, reference)
    state = _evidence_state(row, amount)
    if state == "approved" and _linked(db, row.id):
        state = "linked"
    return _status(reference, amount, state)


def confirm_mp_payments(db, operation_id, payments, *, credit=False):
    electronic = sorted((p for p in payments if p.method == "mercado_pago"),
                        key=lambda p: p.confirmation_reference)
    for payment in electronic:
        row = _mp_payment(db, payment.confirmation_reference, lock=True)
        state = _evidence_state(row, Decimal(payment.amount))
        if state != "approved":
            raise PosCashError(422, "electronic_unverified", "ARCA no pudo verificar ese cobro de Mercado Pago.")
        if _linked(db, row.id):
            raise PosCashError(409, "reconciliation_required", "Ese cobro de Mercado Pago ya está vinculado a una venta o a un fiado.")
        db.add(PosCreditMPPayment(payment_id=row.id, credit_payment_id=operation_id) if credit
               else PosSaleMPPayment(payment_id=row.id, sale_id=operation_id))


def sale_mp_payments(db, sale_id, payments):
    linked = {row.id_payment_mp: row for row in db.scalars(
        select(Payment).join(PosSaleMPPayment, Payment.id == PosSaleMPPayment.payment_id)
        .where(PosSaleMPPayment.sale_id == UUID(sale_id), operational_payment()))}
    statuses = []
    for payment in payments:
        if payment.method == "mercado_pago":
            reference, amount = payment.confirmation_reference, Decimal(payment.amount)
            statuses.append(_status(reference, amount, _evidence_state(linked.get(reference), amount)))
    return statuses
