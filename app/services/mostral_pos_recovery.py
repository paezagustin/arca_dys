"""Importación de recuperación de Mostral POS después de restaurar ARCA desde una copia anterior (ARCA-71).

Las netbooks conservan cada venta y cada abono con su comando exacto. Después de restaurar una copia,
el reenvío normal rechaza las operaciones cuya hora es anterior a la sesión con la que se reenvían y las
de turnos abiertos después de la copia, porque ARCA no los tiene. Este módulo las aplica desde la consola
del servidor, sin endpoint público:

- con la identidad original del puesto y del operador, que deben existir en la copia restaurada y seguir
  vigentes;
- con la hora original de la operación, sin exigir una sesión que la cubra;
- reabriendo con su mismo ID los turnos que faltan, con el fondo de apertura que declara una persona;
- a través de los mismos servicios que usa la API, así que una operación ya presente con la misma huella
  no se repite y una con otra huella se rechaza;
- registrando quién importó cada operación, cuándo, con qué motivo y desde qué copia.
"""
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select

from app.models.billing import utcnow
from app.models.mostral_pos import (
    PosCashRegister, PosCashShift, PosCashShiftStation, PosOperation, PosOperator, PosRecoveryImport, PosStation,
)
from app.services.mostral_pos_access import AccessDenied, Permission, Principal
from app.services.mostral_pos_cash import BUENOS_AIRES, PosCashError, confirm_operation, lock_operation
from app.services.mostral_pos_credits import collect_credit
from app.services.mostral_pos_sales import prepare_sale, record_sale
from contracts.mostral_pos.v1.models import CreditPaymentCommand, OnAccount, Receipt, SaleCommand

PLAN_FORMAT = "mostral-recovery/1"
KINDS = {
    "sale": (SaleCommand, record_sale, prepare_sale, Permission.SELL),
    "credit_payment": (CreditPaymentCommand, collect_credit, None, Permission.COLLECT_CREDIT),
}
# La importación no usa una sesión: la ventana del principal cubre cualquier hora original.
_ALWAYS = datetime(2000, 1, 1, tzinfo=UTC)


class RecoveryError(ValueError):
    pass


@dataclass
class ImportResult:
    shifts_reopened: int = 0
    imported: int = 0
    present: int = 0

    def as_dict(self):
        return dict(shifts_reopened=self.shifts_reopened, imported=self.imported, present=self.present)


def _timestamp(value, label):
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise RecoveryError(f"{label}: hora inválida") from None
    if moment.tzinfo is None:
        raise RecoveryError(f"{label}: la hora debe indicar la zona horaria")
    return moment.astimezone(UTC)


def _text(value, label, limit):
    value = (value or "").strip()
    if not 1 <= len(value) <= limit or "\x00" in value:
        raise RecoveryError(f"Indicá {label} (1 a {limit} caracteres)")
    return value


def parse_plan(raw):
    """Valida el archivo que exporta Mostral (`mostrador.recovery.export_plan`)."""
    try:
        plan = json.loads(raw)
    except ValueError:
        raise RecoveryError("El plan no es JSON válido") from None
    if not isinstance(plan, dict) or plan.get("format") != PLAN_FORMAT:
        raise RecoveryError(f"El plan debe tener formato {PLAN_FORMAT}")
    cutoff = _timestamp(plan.get("cutoff"), "Hora de la copia")
    shifts, operations = plan.get("shifts"), plan.get("operations")
    if not isinstance(shifts, dict) or not isinstance(operations, list):
        raise RecoveryError("Faltan los turnos o las operaciones del plan")
    parsed = []
    for index, item in enumerate(operations, 1):
        kind = item.get("kind") if isinstance(item, dict) else None
        if kind not in KINDS:
            raise RecoveryError(f"Operación {index}: tipo desconocido")
        try:
            command = KINDS[kind][0].model_validate(item.get("command"), strict=False)
        except ValidationError as error:
            raise RecoveryError(f"Operación {index}: comando inválido ({error.error_count()} errores)") from None
        if command.shift_id not in shifts:
            raise RecoveryError(f"Operación {index}: falta el turno {command.shift_id} en el plan")
        parsed.append((kind, command))
    parsed.sort(key=lambda pair: (pair[1].occurred_at, pair[1].operation_id))
    return cutoff, shifts, parsed


def _identity(db, command):
    station = db.get(PosStation, UUID(command.station_id))
    operator = db.get(PosOperator, UUID(command.operator_id))
    if station is None or operator is None:
        raise RecoveryError(f"{command.operation_id}: el puesto o el operador no existen en la copia restaurada")
    if station.revoked_at is not None or operator.revoked_at is not None:
        raise RecoveryError(f"{command.operation_id}: el puesto o el operador están revocados")
    now = utcnow()
    return Principal(station.id, operator.id, None, frozenset(map(Permission, operator.permissions)),
                     _ALWAYS, now + timedelta(minutes=5), None)


def _reopen_shift(db, shift_id, info, first, opening_cash, command):
    """Crea el turno perdido con su mismo ID y una hora de apertura que cubre su primera operación."""
    try:
        register_id = UUID(str((info or {}).get("cash_register_id")))
    except ValueError:
        raise RecoveryError(f"Turno {shift_id}: el plan no indica su cajón") from None
    station_id = UUID(command.station_id)
    if db.get(PosCashRegister, register_id, with_for_update={"key_share": True}) is None:
        raise RecoveryError(f"Turno {shift_id}: el cajón no existe en la copia restaurada")
    if db.get(PosStation, station_id).cash_register_id != register_id:
        raise RecoveryError(f"Turno {shift_id}: el puesto ya no está asignado a ese cajón")
    if db.scalar(select(PosCashShift.id).where(PosCashShift.cash_register_id == register_id,
                                               PosCashShift.closed_at.is_(None))):
        raise RecoveryError(f"Turno {shift_id}: el cajón ya tiene otro turno abierto. Cerralo antes de importar.")
    opened_at = min(_timestamp((info or {}).get("opened_at") or first.isoformat(), f"Turno {shift_id}"), first)
    data = dict(operation_id=shift_id, station_id=command.station_id, operator_id=command.operator_id,
                cash_register_id=str(register_id), opening_cash=format(opening_cash, ".2f"),
                opened_at=opened_at.isoformat())
    fingerprint = sha256(json.dumps(["open_shift_recovery", data], sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()
    received_at = utcnow()
    receipt = Receipt(operation_id=shift_id, operation_type="open_shift", resource_id=shift_id,
                      received_at=received_at)
    db.add(PosOperation(id=UUID(shift_id), station_id=station_id, operator_id=UUID(command.operator_id),
                        occurred_at=opened_at, command_hash=fingerprint, receipt=receipt.model_dump(mode="json")))
    db.flush()
    db.add(PosCashShift(id=UUID(shift_id), cash_register_id=register_id, opened_at=opened_at,
                        business_date=opened_at.astimezone(BUENOS_AIRES).date(), opening_cash=opening_cash))
    db.flush()
    members = db.scalars(select(PosStation.id).where(PosStation.cash_register_id == register_id))
    db.add_all(PosCashShiftStation(shift_id=UUID(shift_id), station_id=member) for member in members)


def _audit(db, operation_id, kind, cutoff, imported_by, note):
    db.add(PosRecoveryImport(operation_id=UUID(operation_id), kind=kind, cutoff=cutoff,
                             imported_by=imported_by, note=note, imported_at=utcnow()))


def import_plan(db, raw, *, imported_by, note, opening_cash=None):
    """Aplica el plan en orden. `opening_cash` mapea turno faltante → fondo declarado por una persona."""
    imported_by, note = _text(imported_by, "quién importa", 80), _text(note, "el motivo", 200)
    cutoff, shifts, operations = parse_plan(raw)
    declared = {}
    for shift_id, amount in (opening_cash or {}).items():
        try:
            declared[str(UUID(str(shift_id)))] = Decimal(str(amount)).quantize(Decimal("0.01"))
        except (ValueError, InvalidOperation):
            raise RecoveryError(f"Fondo de apertura inválido para {shift_id}") from None
        if declared[str(UUID(str(shift_id)))] < 0:
            raise RecoveryError(f"Fondo de apertura negativo para {shift_id}")
    result = ImportResult()
    first_seen = {}
    for _kind, command in operations:
        first_seen.setdefault(command.shift_id, (command.occurred_at.astimezone(UTC), command))
    missing = sorted(shift for shift in first_seen if db.get(PosCashShift, UUID(shift)) is None)
    without_cash = [shift for shift in missing if shift not in declared]
    if without_cash:
        raise RecoveryError("Faltan en ARCA estos turnos; declará su fondo de apertura con --opening-cash: "
                            + ", ".join(without_cash))
    for shift_id in missing:
        first, command = first_seen[shift_id]
        lock_operation(db, UUID(shift_id))
        _identity(db, command)
        _reopen_shift(db, shift_id, shifts[shift_id], first, declared[shift_id], command)
        _audit(db, shift_id, "open_shift", cutoff, imported_by, note)
        db.commit()
        result.shifts_reopened += 1
    for kind, command in operations:
        model, apply, prepare, permission = KINDS[kind]
        principal = _identity(db, command)
        try:
            principal.require(permission)
            if kind == "sale" and any(isinstance(payment, OnAccount) for payment in command.payments):
                principal.require(Permission.SELL_ON_ACCOUNT)
        except AccessDenied:
            raise RecoveryError(f"{kind} {command.operation_id}: el operador ya no tiene ese permiso") from None

        def audited_apply(db, principal, command, operation_id, received_at, apply=apply, kind=kind):
            resource = apply(db, principal, command, operation_id, received_at)
            _audit(db, command.operation_id, kind, cutoff, imported_by, note)
            return resource

        try:
            _receipt, replay = confirm_operation(db, principal, command, kind, audited_apply, prepare=prepare)
        except PosCashError as error:
            db.rollback()
            raise RecoveryError(f"{kind} {command.operation_id}: {error}") from None
        if replay:
            result.present += 1
        else:
            result.imported += 1
    return result
