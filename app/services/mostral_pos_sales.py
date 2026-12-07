"""Confirmación de ventas de mostrador y consulta de sus snapshots."""
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.models.credits import CreditMovement
from app.models.mostral_pos import PosCashShift, PosOperation, PosSale
from app.services.mostral_pos_access import Permission
from app.services.mostral_pos_cash import PosCashError, lock_active_shift, net_cash, require_verified_electronic
from app.services.mostral_pos_credits import record_credit_movement
from contracts.mostral_pos.v1.models import OnAccount, OpenLine, SaleRecord


def record_sale(db, principal, command, operation_id, received_at):
    if "\x00" in command.catalog_revision or any(
        "\x00" in value for line in command.lines
        for value in (line.description, line.category if isinstance(line, OpenLine) else line.presentation_id)
    ):
        raise PosCashError(422, "invalid_request", "Revisá los textos de la venta.")

    shift = lock_active_shift(db, principal, command, received_at)
    if db.scalar(select(PosSale.id).where(PosSale.shift_id == shift.id, PosSale.station_id == principal.station_id,
                                          PosSale.station_sale_seq == command.station_sale_seq)) is not None:
        raise PosCashError(409, "reconciliation_required", "Ese número de venta del puesto ya está confirmado.")

    require_verified_electronic(db, command.payments)
    db.add(PosSale(id=operation_id, shift_id=shift.id, station_id=principal.station_id,
                   station_sale_seq=command.station_sale_seq, total=Decimal(command.total),
                   cash_amount=net_cash(command.payments), snapshot=command.model_dump(mode="json")))
    on_account = next((payment for payment in command.payments if isinstance(payment, OnAccount)), None)
    if on_account is not None:
        record_credit_movement(db, command.customer_id, operation_id=operation_id, kind="purchase",
                               delta=Decimal(on_account.amount), business_date=shift.business_date)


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
