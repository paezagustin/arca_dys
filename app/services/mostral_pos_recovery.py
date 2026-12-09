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
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select

from app.models.billing import utcnow
from app.models.mostral_pos import (
    PosCashRegister, PosCashShift, PosCashShiftStation, PosLateSale, PosOperation, PosOperator,
    PosRecoveryImport, PosStation,
)
from app.services.mostral_pos_access import AccessDenied, Permission, Principal
from app.services.mostral_pos_cash import BUENOS_AIRES, PosCashError, confirm_operation, lock_operation
from app.services.mostral_pos_credits import collect_credit
from app.services.mostral_pos_sales import prepare_sale, record_sale
from contracts.mostral_pos.v1.models import CreditPaymentCommand, Money, OnAccount, Receipt, SaleCommand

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
        if not isinstance(kind, str) or kind not in KINDS:
            raise RecoveryError(f"Operación {index}: tipo desconocido")
        try:
            command = KINDS[kind][0].model_validate_json(json.dumps(item.get("command")))
        except ValidationError as error:
            raise RecoveryError(f"Operación {index}: comando inválido ({error.error_count()} errores)") from None
        if item.get("operation_id", command.operation_id) != command.operation_id:
            raise RecoveryError(f"Operación {index}: el ID no coincide con el comando")
        if command.operation_id == command.shift_id:
            raise RecoveryError(f"Operación {index}: el ID coincide con el turno")
        if command.shift_id not in shifts:
            raise RecoveryError(f"Operación {index}: falta el turno {command.shift_id} en el plan")
        parsed.append((kind, command))
    parsed.sort(key=lambda pair: (pair[1].occurred_at, pair[1].operation_id))
    return cutoff, shifts, parsed


def _identity(db, command):
    # Match the API's lock order and keep assignments and permissions stable until commit.
    options = dict(with_for_update={"read": True}, populate_existing=True)
    station = db.get(PosStation, UUID(command.station_id), **options)
    operator = db.get(PosOperator, UUID(command.operator_id), **options)
    if station is None or operator is None:
        raise RecoveryError(f"{command.operation_id}: el puesto o el operador no existen en la copia restaurada")
    if station.revoked_at is not None or operator.revoked_at is not None:
        raise RecoveryError(f"{command.operation_id}: el puesto o el operador están revocados")
    now = utcnow()
    return Principal(station.id, operator.id, None, frozenset(map(Permission, operator.permissions)),
                     command.occurred_at, now + timedelta(minutes=5), None)


def _ensure_shift(db, command, info, declared, cutoff, imported_by, note):
    shift_id = UUID(command.shift_id)
    if not isinstance(info, dict):
        raise RecoveryError(f"Turno {shift_id}: los datos del turno son inválidos")
    register_id = info.get("cash_register_id")
    if register_id is not None:
        try:
            register_id = UUID(str(register_id))
        except ValueError:
            raise RecoveryError(f"Turno {shift_id}: el cajón indicado es inválido") from None

    shift = db.get(PosCashShift, shift_id)
    if shift is None:
        lock_operation(db, shift_id)
        # A concurrent import or API opening can commit while we wait for this lock.
        shift = db.get(PosCashShift, shift_id)
    if shift is not None:
        if register_id is not None and shift.cash_register_id != register_id:
            raise RecoveryError(f"Turno {shift_id}: el cajón del plan no coincide con el de ARCA")
        return False
    if command.shift_id not in declared:
        raise RecoveryError(f"Turno {shift_id}: declará su fondo de apertura con --opening-cash")
    if db.get(PosOperation, shift_id) is not None or db.get(PosLateSale, shift_id) is not None:
        raise RecoveryError(f"Turno {shift_id}: el ID ya corresponde a otra operación")
    if register_id is None:
        raise RecoveryError(f"Turno {shift_id}: el plan no indica su cajón")
    station_id = UUID(command.station_id)
    if db.get(PosCashRegister, register_id, with_for_update={"key_share": True}) is None:
        raise RecoveryError(f"Turno {shift_id}: el cajón no existe en la copia restaurada")
    if db.get(PosStation, station_id).cash_register_id != register_id:
        raise RecoveryError(f"Turno {shift_id}: el puesto ya no está asignado a ese cajón")
    if db.scalar(select(PosCashShift.id).where(PosCashShift.cash_register_id == register_id,
                                               PosCashShift.closed_at.is_(None))):
        raise RecoveryError(f"Turno {shift_id}: el cajón ya tiene otro turno abierto. Cerralo antes de importar.")
    opening_cash = declared[command.shift_id]
    opened_at = command.occurred_at.astimezone(UTC)
    if info.get("opened_at") is not None:
        opened_at = min(_timestamp(info["opened_at"], f"Turno {shift_id}"), opened_at)
    business_date = opened_at.astimezone(BUENOS_AIRES).date()
    if info.get("business_date") is not None:
        try:
            recorded_date = date.fromisoformat(info["business_date"])
        except (TypeError, ValueError):
            raise RecoveryError(f"Turno {shift_id}: fecha comercial inválida") from None
        if recorded_date > business_date:
            raise RecoveryError(f"Turno {shift_id}: la fecha comercial es posterior a la primera operación")
        if recorded_date < business_date:
            # The export may only know a sale made after midnight, not the opening time.
            opened_at = datetime.combine(recorded_date, time.max, BUENOS_AIRES).astimezone(UTC)
            business_date = recorded_date
    data = dict(operation_id=command.shift_id, station_id=command.station_id, operator_id=command.operator_id,
                cash_register_id=str(register_id), opening_cash=format(opening_cash, ".2f"),
                opened_at=opened_at.isoformat())
    fingerprint = sha256(json.dumps(["open_shift_recovery", data], sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()
    received_at = utcnow()
    receipt = Receipt(operation_id=command.shift_id, operation_type="open_shift", resource_id=command.shift_id,
                      received_at=received_at)
    db.add(PosOperation(id=shift_id, station_id=station_id, operator_id=UUID(command.operator_id),
                        occurred_at=opened_at, command_hash=fingerprint, receipt=receipt.model_dump(mode="json")))
    db.flush()
    db.add(PosCashShift(id=shift_id, cash_register_id=register_id, opened_at=opened_at,
                        business_date=business_date, opening_cash=opening_cash))
    db.flush()
    members = db.scalars(select(PosStation.id).where(PosStation.cash_register_id == register_id))
    db.add_all(PosCashShiftStation(shift_id=shift_id, station_id=member) for member in members)
    _audit(db, command.shift_id, "open_shift", cutoff, imported_by, note)
    return True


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
            value = Decimal(str(amount))
            cents = value.quantize(Decimal("0.01"))
            if value != cents:
                raise ValueError
            _OPENING_MONEY.validate_python(format(cents, ".2f"))
            declared[str(UUID(str(shift_id)))] = cents
        except (ValueError, InvalidOperation):
            raise RecoveryError(f"Fondo de apertura inválido para {shift_id}") from None
    required = {command.shift_id for _, command in operations} - declared.keys()
    without_cash = sorted(shift for shift in required if db.get(PosCashShift, UUID(shift)) is None)
    if without_cash:
        raise RecoveryError("Faltan en ARCA estos turnos; declará su fondo de apertura con --opening-cash: "
                            + ", ".join(without_cash))
    result = ImportResult()
    for kind, command in operations:
        _, apply, prepare, permission = KINDS[kind]
        reopened = False

        def prepare_import(db, principal, command, operation_id, received_at, fingerprint):
            nonlocal reopened
            reopened = _ensure_shift(db, command, shifts[command.shift_id], declared, cutoff, imported_by, note)
            if prepare is not None:
                prepare(db, principal, command, operation_id, received_at, fingerprint)

        def audited_apply(db, principal, command, operation_id, received_at):
            resource = apply(db, principal, command, operation_id, received_at)
            _audit(db, command.operation_id, kind, cutoff, imported_by, note)
            return resource

        try:
            principal = _identity(db, command)
            principal.require(permission)
            if kind == "sale" and any(isinstance(payment, OnAccount) for payment in command.payments):
                principal.require(Permission.SELL_ON_ACCOUNT)
            _receipt, replay = confirm_operation(db, principal, command, kind, audited_apply, prepare=prepare_import)
            if replay:
                db.rollback()  # Replays do not commit in confirm_operation. Release their locks here.
        except AccessDenied:
            db.rollback()
            raise RecoveryError(f"{kind} {command.operation_id}: el operador ya no tiene ese permiso") from None
        except PosCashError as error:
            db.rollback()
            raise RecoveryError(f"{kind} {command.operation_id}: {error}") from None
        except Exception:
            db.rollback()
            raise
        result.shifts_reopened += reopened
        if replay:
            result.present += 1
        else:
            result.imported += 1
    return result
