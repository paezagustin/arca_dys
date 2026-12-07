"""Turnos de cajón físico y movimientos manuales de Mostral POS."""
import json
from datetime import UTC
from decimal import Decimal
from hashlib import sha256
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, select

from app.models.billing import utcnow
from app.models.business import BusinessEntry
from app.models.credits import CreditMovement
from app.models.mostral_pos import (
    PosCashMovement, PosCashRegister, PosCashShift, PosCashShiftStation, PosCreditPayment, PosOperation, PosSale, PosStation,
)
from app.services.mostral_pos_access import Permission
from contracts.mostral_pos.v1.models import Cash, CashShift, Electronic, Receipt

BUENOS_AIRES = ZoneInfo("America/Argentina/Buenos_Aires")
SHIFT_PERMISSIONS = frozenset((Permission.SELL, Permission.COLLECT_CREDIT, Permission.OPEN_CASH,
                               Permission.MOVE_CASH, Permission.CLOSE_CASH))
RECEIPT_PERMISSIONS = {"open_shift": Permission.OPEN_CASH, "cash_movement": Permission.MOVE_CASH,
                       "sale": Permission.SELL, "create_customer": Permission.CREATE_CREDIT_CUSTOMER,
                       "credit_payment": Permission.COLLECT_CREDIT}


class PosCashError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def create_cash_register(db, name):
    name = name.strip()
    if not 1 <= len(name) <= 80 or "\x00" in name:
        raise ValueError("El nombre del cajón debe tener de 1 a 80 caracteres")
    register = PosCashRegister(name=name)
    db.add(register)
    db.flush()
    register_id = register.id
    db.commit()
    return register_id


def assign_station(db, station_id, register_id):
    station = db.get(PosStation, station_id, with_for_update={"key_share": True})
    if station is None:
        raise ValueError("Puesto POS desconocido")
    if station.cash_register_id != register_id:
        ids = {register_id, station.cash_register_id} - {None}
        # Same register locks as opening, in a stable order for reassignments.
        registered = set(db.scalars(select(PosCashRegister.id).where(PosCashRegister.id.in_(ids))
                                    .order_by(PosCashRegister.id).with_for_update(key_share=True)))
        if registered != ids:
            raise ValueError("Cajón POS desconocido")
        if db.scalar(select(PosCashShift.id).where(PosCashShift.cash_register_id.in_(ids),
                                                   PosCashShift.closed_at.is_(None)).limit(1)):
            raise ValueError("El origen y el destino deben estar sin turno abierto para reasignar el puesto")
        station.cash_register_id = register_id
    db.commit()


def confirm_operation(db, principal, command, operation_type, apply):
    principal.validate_ids(command.station_id, command.operator_id)
    command_data = command.model_dump(mode="json")
    command_data["occurred_at"] = command.occurred_at.astimezone(UTC).isoformat()
    content = json.dumps([operation_type, command_data], sort_keys=True, separators=(",", ":"))
    fingerprint = sha256(content.encode("utf-8")).hexdigest()
    operation_id = UUID(command.operation_id)
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"pos:operation:{operation_id}", 0))))
    previous = db.get(PosOperation, operation_id)
    if previous is not None:
        if previous.command_hash != fingerprint:
            raise PosCashError(409, "operation_id_conflict", "Ese ID ya se confirmó con otros datos.")
        return Receipt.model_validate(previous.receipt, strict=False), True

    received_at = utcnow()
    receipt = Receipt(operation_id=command.operation_id, operation_type=operation_type,
                      resource_id=command.operation_id, received_at=received_at)
    operation = PosOperation(id=operation_id, station_id=principal.station_id, operator_id=principal.operator_id,
                             occurred_at=command.occurred_at, command_hash=fingerprint,
                             receipt=receipt.model_dump(mode="json"))
    db.add(operation)
    db.flush()
    resource_id = apply(db, principal, command, operation_id, received_at)
    if resource_id is not None:
        receipt.resource_id = resource_id
        operation.receipt = receipt.model_dump(mode="json")
    db.commit()
    return receipt, False


def read_receipt(db, principal, operation_id):
    operation = db.get(PosOperation, UUID(operation_id))
    if operation is None or (operation.station_id, operation.operator_id) != (principal.station_id, principal.operator_id):
        raise PosCashError(404, "not_found", "No encontramos esa operación.")
    receipt = Receipt.model_validate(operation.receipt, strict=False)
    principal.require(RECEIPT_PERMISSIONS[receipt.operation_type])
    if receipt.operation_type == "sale" and db.scalar(
            select(CreditMovement.id).where(CreditMovement.pos_operation_id == operation.id)) is not None:
        principal.require(Permission.SELL_ON_ACCOUNT)
    return receipt


def open_shift(db, principal, command, operation_id, received_at):
    register_id = UUID(command.cash_register_id)
    if db.get(PosStation, principal.station_id).cash_register_id != register_id:
        principal.forbid("cash_register_scope")
    db.get(PosCashRegister, register_id, with_for_update={"key_share": True})
    if db.scalar(select(PosCashShift.id).where(PosCashShift.cash_register_id == register_id,
                                               PosCashShift.closed_at.is_(None))):
        raise PosCashError(409, "shift_conflict", "El cajón ya tiene un turno abierto. Consultalo en la sesión.")
    shift = PosCashShift(id=operation_id, cash_register_id=register_id, opened_at=received_at,
                         business_date=received_at.astimezone(BUENOS_AIRES).date(),
                         opening_cash=Decimal(command.opening_cash))
    db.add(shift)
    db.flush()
    members = db.scalars(select(PosStation.id).where(PosStation.cash_register_id == register_id))
    db.add_all(PosCashShiftStation(shift_id=operation_id, station_id=station_id) for station_id in members)


def _member_shifts(principal):
    return (select(PosCashShift).join(PosCashShiftStation, PosCashShiftStation.shift_id == PosCashShift.id)
            .where(PosCashShiftStation.station_id == principal.station_id))


def _require_cash_read(principal):
    if not principal.permissions & SHIFT_PERMISSIONS:
        principal.forbid("cash_shift_read")


def session_drawer(db, principal):
    if not principal.permissions & SHIFT_PERMISSIONS:
        return None, None
    row = db.execute(select(PosStation.cash_register_id, PosCashShift)
                     .outerjoin(PosCashShift, and_(PosCashShift.cash_register_id == PosStation.cash_register_id,
                                                   PosCashShift.closed_at.is_(None)))
                     .where(PosStation.id == principal.station_id)).one()
    return row.cash_register_id, row.PosCashShift


def read_shift(db, principal, shift_id):
    _require_cash_read(principal)
    # PostgreSQL sums the exact amounts without a maximum balance at the wire limit.
    net_movements = select(func.coalesce(func.sum(case(
        (PosCashMovement.kind == "deposit", PosCashMovement.amount), else_=-PosCashMovement.amount)), 0)
    ).where(PosCashMovement.shift_id == PosCashShift.id).scalar_subquery()
    net_sales = select(func.coalesce(func.sum(PosSale.cash_amount), 0)).where(
        PosSale.shift_id == PosCashShift.id).scalar_subquery()
    net_collections = select(func.coalesce(func.sum(PosCreditPayment.cash_amount), 0)).where(
        PosCreditPayment.shift_id == PosCashShift.id).scalar_subquery()
    expected_cash = PosCashShift.opening_cash + net_movements + net_sales + net_collections
    row = db.execute(_member_shifts(principal).where(PosCashShift.id == UUID(shift_id))
                     .add_columns(expected_cash, PosCashShift.counted_cash - expected_cash)).one_or_none()
    if row is None:
        raise PosCashError(404, "not_found", "No encontramos ese turno para este puesto.")
    shift, expected, difference = row
    return CashShift(shift_id=shift_id, cash_register_id=str(shift.cash_register_id), opened_at=shift.opened_at,
                     business_date=shift.business_date, status="open" if shift.closed_at is None else "closed",
                     opening_cash=format(shift.opening_cash, ".2f"), expected_cash=format(expected, ".2f"),
                     counted_cash=None if shift.counted_cash is None else format(shift.counted_cash, ".2f"),
                     difference=None if difference is None else format(difference, ".2f"))


def lock_member_shift(db, principal, shift_id):
    shift = db.scalar(_member_shifts(principal).where(PosCashShift.id == UUID(shift_id))
                      .with_for_update(of=PosCashShift, key_share=True))
    if shift is None:
        raise PosCashError(404, "not_found", "No encontramos ese turno para este puesto.")
    return shift


def lock_active_shift(db, principal, command, received_at):
    shift = lock_member_shift(db, principal, command.shift_id)
    if shift.closed_at is not None:
        raise PosCashError(409, "reconciliation_required", "El turno está cerrado. Conciliá la operación original.")
    if not max(shift.opened_at, principal.issued_at) <= command.occurred_at <= received_at:
        raise PosCashError(409, "reconciliation_required", "La hora de la operación queda fuera del turno o de la sesión.")
    return shift


def net_cash(payments):
    return sum((Decimal(payment.amount) for payment in payments if isinstance(payment, Cash)), Decimal(0))


def verified_electronic_amount(_db, _method, _reference):
    # ARCA-59 supplies provider evidence. Tests inject independently confirmed amounts.
    return None


def require_verified_electronic(db, payments):
    for payment in payments:
        if isinstance(payment, Electronic) and verified_electronic_amount(
                db, payment.method, payment.confirmation_reference) != Decimal(payment.amount):
            raise PosCashError(422, "electronic_unverified", "ARCA no pudo verificar ese cobro electrónico.")


def record_movement(db, principal, command, operation_id, _received_at):
    shift = lock_member_shift(db, principal, command.shift_id)
    if shift.closed_at is not None:
        raise PosCashError(409, "shift_conflict", "El turno está cerrado.")
    amount = Decimal(command.amount)
    if command.expense_id is not None:
        expense = db.get(BusinessEntry, command.expense_id, with_for_update=True)
        linked = db.scalar(select(PosCashMovement.id).where(PosCashMovement.expense_id == command.expense_id))
        if expense is None or expense.kind != "expense" or not expense.active or expense.amount != amount or linked:
            raise PosCashError(409, "reconciliation_required",
                               "El egreso debe estar vigente, coincidir por importe y no tener un retiro vinculado.")
    db.add(PosCashMovement(id=operation_id, shift_id=shift.id, kind=command.kind, amount=amount,
                           reason=command.reason, expense_id=command.expense_id))
