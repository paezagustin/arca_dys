"""Turnos de cajón físico y movimientos manuales de Mostral POS."""
import json
from contextlib import nullcontext
from datetime import UTC, timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, select, update

from app.models.billing import utcnow
from app.models.business import BusinessEntry
from app.models.credits import CreditMovement
from app.models.mostral_pos import (
    PosCashCheckpoint, PosCashClosure, PosCashMovement, PosCashRegister, PosCashShift, PosCashShiftStation,
    PosCreditPayment, PosLateSale, PosOperation, PosSale, PosSaleCorrection, PosStation,
)
from app.services.mostral_pos_access import Permission, revoke_station_access
from contracts.mostral_pos.v1.models import Cash, CashShift, Electronic, Receipt

BUENOS_AIRES = ZoneInfo("America/Argentina/Buenos_Aires")
SHIFT_PERMISSIONS = frozenset((Permission.SELL, Permission.COLLECT_CREDIT, Permission.OPEN_CASH,
                               Permission.MOVE_CASH, Permission.CLOSE_CASH, Permission.VOID_SALE))
RECEIPT_PERMISSIONS = {"open_shift": Permission.OPEN_CASH, "cash_movement": Permission.MOVE_CASH,
                       "sale": Permission.SELL, "create_customer": Permission.CREATE_CREDIT_CUSTOMER,
                       "credit_payment": Permission.COLLECT_CREDIT, "close_shift": Permission.CLOSE_CASH,
                       "sale_correction": Permission.VOID_SALE, "restock_notice": Permission.REPORT_SHORTAGE}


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


def lock_operation(db, operation_id):
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"pos:operation:{operation_id}", 0))))


def insert_operation(db, command, operation_type, fingerprint, received_at):
    receipt = Receipt(operation_id=command.operation_id, operation_type=operation_type,
                      resource_id=command.operation_id, received_at=received_at)
    operation = PosOperation(id=UUID(command.operation_id), station_id=UUID(command.station_id),
                             operator_id=UUID(command.operator_id), occurred_at=command.occurred_at,
                             command_hash=fingerprint, receipt=receipt.model_dump(mode="json"))
    db.add(operation)
    db.flush()
    return operation, receipt


def command_hash(command, operation_type):
    command_data = command.model_dump(mode="json")
    command_data["occurred_at"] = command.occurred_at.astimezone(UTC).isoformat()
    content = json.dumps([operation_type, command_data], sort_keys=True, separators=(",", ":"))
    return sha256(content.encode("utf-8")).hexdigest()


def confirm_operation(db, principal, command, operation_type, apply, *, prepare=None, commit=True):
    principal.validate_ids(command.station_id, command.operator_id)
    fingerprint = command_hash(command, operation_type)
    operation_id = UUID(command.operation_id)
    lock_operation(db, operation_id)
    previous = db.get(PosOperation, operation_id)
    if previous is not None:
        if previous.command_hash != fingerprint:
            raise PosCashError(409, "operation_id_conflict", "Ese ID ya se confirmó con otros datos.")
        return Receipt.model_validate(previous.receipt, strict=False), True
    pending = db.get(PosLateSale, operation_id)
    if pending is not None:
        if pending.command_hash != fingerprint:
            raise PosCashError(409, "operation_id_conflict", "Ese ID ya se registró con otros datos.")
        raise PosCashError(409, "reconciliation_required",
                           "La venta quedó registrada para conciliar en Caja Mostral.")
    received_at = utcnow()
    guard = prepare(db, principal, command, operation_id, received_at, fingerprint) if prepare else nullcontext()
    with guard:
        operation, receipt = insert_operation(db, command, operation_type, fingerprint, received_at)
        resource_id = apply(db, principal, command, operation_id, received_at)
    if resource_id is not None:
        receipt.resource_id = resource_id
        operation.receipt = receipt.model_dump(mode="json")
    if commit:
        db.commit()
    return receipt, False


def read_receipt(db, principal, operation_id):
    operation = db.get(PosOperation, UUID(operation_id))
    if operation is None or (operation.station_id, operation.operator_id) != (principal.station_id, principal.operator_id):
        raise PosCashError(404, "not_found", "No encontramos esa operación.")
    receipt = Receipt.model_validate(operation.receipt, strict=False)
    if receipt.operation_type == "cash_checkpoint":
        require_cash_read(principal)
    elif receipt.operation_type not in {"create_supplier", "supplier_payment", "correct_payment", "void_payment"}:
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


def require_cash_read(principal):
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
    require_cash_read(principal)
    result = shift_details(db, _member_shifts(principal).where(PosCashShift.id == UUID(shift_id)))
    if result is None:
        raise PosCashError(404, "not_found", "No encontramos ese turno para este puesto.")
    return result


def expected_cash_expression():
    # PostgreSQL sums the exact amounts without a maximum balance at the wire limit.
    net_movements = select(func.coalesce(func.sum(case(
        (PosCashMovement.kind == "deposit", PosCashMovement.amount), else_=-PosCashMovement.amount)), 0)
    ).where(PosCashMovement.shift_id == PosCashShift.id, PosCashMovement.active).scalar_subquery()
    net_sales = select(func.coalesce(func.sum(PosSale.cash_amount), 0)).where(
        PosSale.shift_id == PosCashShift.id,
        ~select(PosLateSale.id).where(PosLateSale.id == PosSale.id, PosLateSale.after_close).exists(),
    ).scalar_subquery()
    net_collections = select(func.coalesce(func.sum(PosCreditPayment.cash_amount), 0)).where(
        PosCreditPayment.shift_id == PosCashShift.id).scalar_subquery()
    refunds = select(func.coalesce(func.sum(PosSaleCorrection.cash_refund), 0)).where(
        PosSaleCorrection.shift_id == PosCashShift.id).scalar_subquery()
    return PosCashShift.opening_cash + net_movements + net_sales + net_collections - refunds


def shift_details(db, statement):
    frozen = select(PosCashClosure.expected_cash).where(PosCashClosure.shift_id == PosCashShift.id).scalar_subquery()
    expected_cash = func.coalesce(frozen, expected_cash_expression())
    row = db.execute(statement.add_columns(expected_cash, PosCashShift.counted_cash - expected_cash)).one_or_none()
    if row is None:
        return None
    shift, expected, difference = row
    return CashShift(shift_id=str(shift.id), cash_register_id=str(shift.cash_register_id), opened_at=shift.opened_at,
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


# Netbook clocks drift: accept a small difference against the server, like catalog reports.
CLOCK_SKEW = timedelta(minutes=2)


def within_session(shift, principal, occurred_at, received_at):
    start = max(shift.opened_at, principal.issued_at) - CLOCK_SKEW
    return start <= occurred_at <= received_at + CLOCK_SKEW


def lock_active_shift(db, principal, command, received_at):
    shift = lock_member_shift(db, principal, command.shift_id)
    # Una carga diferida puede llegar con otra sesión del mismo operador.
    # La hora original debe pertenecer al turno, incluso si ya se cerró.
    if getattr(command, "offline", False):
        end = min(received_at, shift.closed_at or received_at)
        if not shift.opened_at - CLOCK_SKEW <= command.occurred_at <= end + CLOCK_SKEW:
            raise PosCashError(409, "reconciliation_required", "La hora original queda fuera del turno.")
        return shift
    if shift.closed_at is not None:
        raise PosCashError(409, "reconciliation_required", "El turno está cerrado. Conciliá la operación original.")
    if not within_session(shift, principal, command.occurred_at, received_at):
        raise PosCashError(409, "reconciliation_required", "La hora de la operación queda fuera del turno o de la sesión.")
    return shift


def invalidate_checkpoint(db, shift_id, station_id):
    db.execute(update(PosCashCheckpoint).where(PosCashCheckpoint.shift_id == shift_id,
                                              PosCashCheckpoint.station_id == station_id,
                                              PosCashCheckpoint.invalidated_at.is_(None))
               .values(invalidated_at=utcnow()))


def checkpoint_rows(shift_ids):
    after_close = select(CreditMovement.id).where(CreditMovement.pos_operation_id == PosSale.id,
                                                  CreditMovement.after_close.is_(True)).exists()
    late_sale = select(PosLateSale.id).where(PosLateSale.id == PosSale.id, PosLateSale.after_close).exists()
    sequences = (select(PosSale.shift_id, PosSale.station_id, func.count().label("sale_count"),
                        func.max(PosSale.station_sale_seq).label("last_sale_seq"))
                 .where(PosSale.shift_id.in_(shift_ids), ~after_close, ~late_sale)
                 .group_by(PosSale.shift_id, PosSale.station_id).subquery())
    return (
        select(PosCashShiftStation.shift_id, PosStation.id, PosStation.name,
               func.coalesce(sequences.c.sale_count, 0).label("sale_count"),
               func.coalesce(sequences.c.last_sale_seq, 0).label("last_sale_seq"),
               PosCashCheckpoint.last_sale_seq.label("reported_seq"), PosCashCheckpoint.pending_operations)
        .select_from(PosCashShiftStation)
        .join(PosStation, PosStation.id == PosCashShiftStation.station_id)
        .outerjoin(sequences, and_(sequences.c.station_id == PosStation.id,
                                   sequences.c.shift_id == PosCashShiftStation.shift_id))
        .outerjoin(PosCashCheckpoint, and_(PosCashCheckpoint.station_id == PosStation.id,
                                          PosCashCheckpoint.shift_id == PosCashShiftStation.shift_id,
                                          PosCashCheckpoint.invalidated_at.is_(None)))
        .where(PosCashShiftStation.shift_id.in_(shift_ids))
    )


def station_checkpoints(db, shift_id):
    return db.execute(checkpoint_rows([shift_id]).order_by(PosStation.name, PosStation.id)).all()


def checkpoint_ready(station):
    # The unique positive sequences are exactly 1..max iff count equals max.
    return station.pending_operations == 0 and station.sale_count == station.last_sale_seq == station.reported_seq


def record_checkpoint(db, principal, command, operation_id, received_at):
    shift = lock_active_shift(db, principal, command, received_at)
    invalidate_checkpoint(db, shift.id, principal.station_id)
    db.add(PosCashCheckpoint(id=operation_id, shift_id=shift.id, station_id=principal.station_id,
                             last_sale_seq=command.last_sale_seq, pending_operations=command.pending_operations))
    return command.shift_id


def close_shift(db, principal, command, operation_id, received_at):
    shift = lock_member_shift(db, principal, command.shift_id)
    if shift.closed_at is not None:
        raise PosCashError(409, "shift_conflict", "El turno ya tiene un arqueo confirmado.")
    if not within_session(shift, principal, command.occurred_at, received_at):
        raise PosCashError(409, "reconciliation_required", "Revisá la hora del cierre y la sesión del operador.")
    stations = station_checkpoints(db, shift.id)
    declared = {station.station_id: station.last_sale_seq for station in command.stations}
    if set(declared) != {str(station.id) for station in stations}:
        raise PosCashError(409, "reconciliation_required", "El cierre debe incluir todos los puestos del turno.")
    if any(not checkpoint_ready(station) or declared[str(station.id)] != station.last_sale_seq for station in stations):
        raise PosCashError(409, "reconciliation_required",
                           "Revisá los puestos sin confirmar, sus operaciones pendientes y las secuencias incompletas.")
    expected = db.scalar(select(expected_cash_expression()).where(PosCashShift.id == shift.id))
    shift.closed_at = utcnow()
    shift.counted_cash = Decimal(command.counted_cash)
    db.add(PosCashClosure(shift_id=shift.id, operation_id=operation_id, expected_cash=expected))
    return command.shift_id


def close_lost_station(db, shift_id, station_id, admin_id, last_known_seq, counted_cash, reason, confirm):
    reason = reason.strip()
    if (confirm != "yes" or not 1 <= len(reason) <= 200 or "\x00" in reason
            or not 0 <= last_known_seq <= 2147483647 or not 0 <= counted_cash < 10**16):
        raise PosCashError(422, "invalid_request", "Revisá los datos y confirmá el cierre excepcional.")

    # Mismo orden de bloqueo que la API del puesto. La revocación y el
    # arqueo deben confirmarse juntos, sin inventar un operador del POS.
    station = db.get(PosStation, station_id, with_for_update=True)
    shift = db.get(PosCashShift, shift_id, with_for_update={"key_share": True})
    if not shift or not station or station.cash_register_id != shift.cash_register_id or shift.closed_at:
        raise PosCashError(409, "shift_conflict", "Revisá el puesto y el turno abierto.")
    stations = station_checkpoints(db, shift.id)
    lost = next((row for row in stations if row.id == station_id), None)
    if not lost or last_known_seq < max(lost.last_sale_seq, lost.reported_seq or 0):
        raise PosCashError(409, "shift_conflict", "Revisá la última secuencia conocida del puesto perdido.")
    if any(not checkpoint_ready(row) for row in stations if row.id != station_id):
        raise PosCashError(409, "shift_conflict", "Prepará los demás puestos antes del cierre excepcional.")
    expected = db.scalar(select(expected_cash_expression()).where(PosCashShift.id == shift.id))
    revoke_station_access(db, station.id)
    station.cash_register_id = None  # Conservar su pertenencia histórica, excluirlo del próximo turno.
    shift.closed_at = utcnow()
    shift.counted_cash = Decimal(counted_cash)
    db.add(PosCashClosure(shift_id=shift.id, expected_cash=expected, lost_station_id=station_id,
                          admin_id=admin_id, last_known_seq=last_known_seq, reason=reason))
    db.commit()


def net_cash(payments):
    return sum((Decimal(payment.amount) for payment in payments if isinstance(payment, Cash)), Decimal(0))


def require_verified_electronic(db, payments):
    # Las ventas y los abonos separan MP para vincularlo en confirm_mp_payments.
    for payment in payments:
        if isinstance(payment, Electronic) and not payment.declared_by_cashier:
            raise PosCashError(422, "electronic_unverified", "ARCA no pudo verificar ese cobro electrónico.")


def record_movement(db, principal, command, operation_id, _received_at):
    shift = lock_member_shift(db, principal, command.shift_id)
    if shift.closed_at is not None:
        raise PosCashError(409, "shift_conflict", "El turno está cerrado.")
    amount = Decimal(command.amount)
    if command.expense_id is not None:
        expense = db.get(BusinessEntry, command.expense_id, with_for_update=True)
        linked = db.scalar(select(PosCashMovement.id).where(PosCashMovement.expense_id == command.expense_id))
        if (expense is None or expense.kind != "expense" or not expense.active
                or expense.amount != amount or linked or expense.pos_operation_id):
            raise PosCashError(409, "reconciliation_required",
                               "El egreso debe estar vigente, coincidir por importe y no tener un retiro vinculado.")
    db.add(PosCashMovement(id=operation_id, shift_id=shift.id, kind=command.kind, amount=amount,
                           reason=command.reason, expense_id=command.expense_id))
    invalidate_checkpoint(db, shift.id, principal.station_id)
