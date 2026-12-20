"""Confirmación de ventas de mostrador y consulta de sus snapshots."""
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.models.billing import utcnow
from app.models.credits import CreditMovement
from app.models.mostral_pos import PosCashShift, PosLateSale, PosOperation, PosSale
from app.services.mostral_pos_access import Permission
from app.services.mostral_pos_cash import (
    PosCashError, insert_operation, invalidate_checkpoint, lock_active_shift, lock_member_shift, lock_operation,
    net_cash, require_verified_electronic,
)
from app.services.mostral_pos_credits import record_credit_movement
from app.services.mostral_pos_payments import confirm_mp_payments
from contracts.mostral_pos.v1.models import Electronic, OnAccount, OpenLine, SaleCommand, SaleRecord


def prepare_sale(db, principal, command, operation_id, received_at, fingerprint):
    texts = [command.catalog_revision]
    for line in command.lines:
        texts.extend((line.description, line.category if isinstance(line, OpenLine) else line.presentation_id))
    texts.extend(payment.confirmation_reference for payment in command.payments if isinstance(payment, Electronic))
    if any("\x00" in value for value in texts):
        raise PosCashError(422, "invalid_request", "Revisá los textos de la venta.")
    shift = lock_member_shift(db, principal, command.shift_id)
    if shift.closed_at is not None and not command.offline:
        db.add(PosLateSale(id=operation_id, shift_id=shift.id, station_id=principal.station_id,
                           operator_id=principal.operator_id, command_hash=fingerprint,
                           snapshot=command.model_dump(mode="json"), received_at=received_at))
        db.commit()
        raise PosCashError(409, "reconciliation_required",
                           "La venta tardía quedó registrada para conciliar en Caja Mostral.")


def record_sale(db, principal, command, operation_id, received_at):
    shift = lock_active_shift(db, principal, command, received_at)
    save_sale(db, shift, principal.station_id, command, operation_id)
    if shift.closed_at is None:
        invalidate_checkpoint(db, shift.id, principal.station_id)


def save_sale(db, shift, station_id, command, operation_id):
    if db.scalar(select(PosSale.id).where(PosSale.shift_id == shift.id, PosSale.station_id == station_id,
                                          PosSale.station_sale_seq == command.station_sale_seq)) is not None:
        raise PosCashError(409, "reconciliation_required", "Ese número de venta del puesto ya está confirmado.")

    require_verified_electronic(db, [p for p in command.payments if p.method != "mercado_pago"])
    db.add(PosSale(id=operation_id, shift_id=shift.id, station_id=station_id,
                   station_sale_seq=command.station_sale_seq, total=Decimal(command.total),
                   cash_amount=net_cash(command.payments), snapshot=command.model_dump(mode="json")))
    db.flush()
    confirm_mp_payments(db, operation_id, command.payments)
    on_account = next((payment for payment in command.payments if isinstance(payment, OnAccount)), None)
    if on_account is not None:
        record_credit_movement(db, command.customer_id, operation_id=operation_id, kind="purchase",
                               delta=Decimal(on_account.amount), business_date=shift.business_date, offline=command.offline,
                               after_close=shift.closed_at is not None)


def reconcile_late_sale(db, shift_id, sale_id, admin_id, note):
    note = note.strip()
    if not 1 <= len(note) <= 200 or "\x00" in note:
        raise PosCashError(422, "invalid_request", "Ingresá el motivo de conciliación (1 a 200 caracteres).")
    lock_operation(db, sale_id)
    shift = db.get(PosCashShift, shift_id, with_for_update={"key_share": True})
    late = db.get(PosLateSale, sale_id)
    if shift is None or late is None or late.shift_id != shift.id or shift.closed_at is None:
        raise PosCashError(404, "not_found", "No encontramos esa venta tardía en el turno.")
    if late.resolved_at is not None:
        return
    command = SaleCommand.model_validate(late.snapshot, strict=False)
    if not shift.opened_at <= command.occurred_at <= shift.closed_at or command.occurred_at > late.received_at:
        raise PosCashError(409, "reconciliation_required",
                           "La hora original queda fuera del turno. Revisá el registro del puesto.")
    now = utcnow()
    insert_operation(db, command, "sale", late.command_hash, now)
    save_sale(db, shift, late.station_id, command, sale_id)
    late.resolved_at = now
    late.resolved_by = admin_id
    late.resolution_note = note
    db.commit()


def read_sale(db, principal, sale_id):
    row = db.execute(select(PosSale.snapshot, PosOperation.receipt, PosCashShift.business_date,
                            CreditMovement.id.label("credit_movement_id"))
                     .select_from(PosSale)
                     .join(PosOperation, PosOperation.id == PosSale.id)
                     .join(PosCashShift, PosCashShift.id == PosSale.shift_id)
                     .outerjoin(CreditMovement, CreditMovement.pos_operation_id == PosSale.id)
                     .where(PosSale.id == UUID(sale_id), PosOperation.station_id == principal.station_id,
                            PosOperation.operator_id == principal.operator_id)).one_or_none()
    if row is None:
        raise PosCashError(404, "not_found", "No encontramos esa venta.")
    if row.credit_movement_id is not None:
        principal.require(Permission.SELL_ON_ACCOUNT)
    return SaleRecord.model_validate({"sale": row.snapshot, "received_at": row.receipt["received_at"],
                                      "business_date": row.business_date,
                                      "credit_movement_id": row.credit_movement_id}, strict=False)
