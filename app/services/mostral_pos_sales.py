"""Confirmación de ventas de mostrador y consulta de sus snapshots."""
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.models.mostral_pos import PosCashShift, PosOperation, PosSale
from app.services.mostral_pos_access import Permission
from app.services.mostral_pos_cash import PosCashError, lock_member_shift
from contracts.mostral_pos.v1.models import Cash, Electronic, OnAccount, OpenLine, SaleRecord


def record_sale(db, principal, command, operation_id, received_at):
    if any(isinstance(payment, OnAccount) for payment in command.payments):
        principal.require(Permission.SELL_ON_ACCOUNT)
        raise PosCashError(409, "reconciliation_required", "La venta fiada todavía no está habilitada.")
    if any(isinstance(payment, Electronic) for payment in command.payments):
        raise PosCashError(422, "electronic_unverified", "ARCA todavía no puede verificar ese cobro electrónico.")
    if "\x00" in command.catalog_revision or any(
        "\x00" in value for line in command.lines
        for value in (line.description, line.category if isinstance(line, OpenLine) else line.presentation_id)
    ):
        raise PosCashError(422, "invalid_request", "Revisá los textos de la venta.")

    shift = lock_member_shift(db, principal, command.shift_id)
    if shift.closed_at is not None:
        raise PosCashError(409, "reconciliation_required", "El turno está cerrado. Conciliá la venta original.")
    if not max(shift.opened_at, principal.issued_at) <= command.occurred_at <= received_at:
        raise PosCashError(409, "reconciliation_required", "La hora de la venta queda fuera del turno o de la sesión.")
    if db.scalar(select(PosSale.id).where(PosSale.shift_id == shift.id, PosSale.station_id == principal.station_id,
                                          PosSale.station_sale_seq == command.station_sale_seq)) is not None:
        raise PosCashError(409, "reconciliation_required", "Ese número de venta del puesto ya está confirmado.")

    cash_amount = sum((Decimal(payment.amount) for payment in command.payments if isinstance(payment, Cash)), Decimal(0))
    db.add(PosSale(id=operation_id, shift_id=shift.id, station_id=principal.station_id,
                   station_sale_seq=command.station_sale_seq, total=Decimal(command.total),
                   cash_amount=cash_amount, snapshot=command.model_dump(mode="json")))


def read_sale(db, principal, sale_id):
    row = db.execute(select(PosSale.snapshot, PosOperation.receipt, PosCashShift.business_date)
                     .join(PosOperation, PosOperation.id == PosSale.id)
                     .join(PosCashShift, PosCashShift.id == PosSale.shift_id)
                     .where(PosSale.id == UUID(sale_id), PosOperation.station_id == principal.station_id,
                            PosOperation.operator_id == principal.operator_id)).one_or_none()
    if row is None:
        raise PosCashError(404, "not_found", "No encontramos esa venta.")
    return SaleRecord.model_validate({"sale": row.snapshot, "received_at": row.receipt["received_at"],
                                      "business_date": row.business_date, "credit_movement_id": None}, strict=False)
