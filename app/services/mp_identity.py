"""Los grupos históricos ambiguos nunca son candidatos de facturación."""
from sqlalchemy import select
from app.models.payment import Payment
from app.models.mp_identity import MPPaymentIdentity
from app.models.mostral_pos import PosSaleMPPayment


def operational_payment():
    return select(MPPaymentIdentity.id_payment_mp).where(
        MPPaymentIdentity.id_payment_mp == Payment.id_payment_mp,
        MPPaymentIdentity.payment_id == Payment.id,
        MPPaymentIdentity.legacy_duplicate.is_(False)).exists()


def linked_to_pos_sale():
    return select(PosSaleMPPayment.payment_id).where(PosSaleMPPayment.payment_id == Payment.id).exists()
