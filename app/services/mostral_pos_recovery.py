"""Recuperación administrativa de Mostral. No contactar proveedores ni emitir comprobantes."""
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError

from app.models.billing import utcnow
from app.models.credits import CreditCustomer
from app.models.mostral_pos import PosCashShift, PosOperation, PosOperator, PosRecoveryImport, PosStation
from app.services import mostral_pos_cash as cash, mostral_pos_credits as credits, mostral_pos_expenses as expenses
from app.services.mostral_pos_access import AccessDenied, Permission, Principal
from app.services.mostral_pos_corrections import record_correction
from app.services.mostral_pos_sales import record_sale, validate_sale_texts
from contracts.mostral_pos.v1.models import AccountId, Id, Money, OnAccount, OpenShiftCommand, REQUESTS

PLAN_FORMAT = "mostral-recovery/1"
KINDS = {
    "sale": (record_sale, Permission.SELL),
    "create_customer": (credits.register_customer, Permission.CREATE_CREDIT_CUSTOMER),
    "credit_payment": (credits.collect_credit, Permission.COLLECT_CREDIT),
    "sale_correction": (record_correction, Permission.VOID_SALE),
    "open_shift": (cash.open_shift, Permission.OPEN_CASH),
    "cash_movement": (cash.record_movement, Permission.MOVE_CASH),
    "cash_checkpoint": (cash.record_checkpoint, None),
    "close_shift": (cash.close_shift, Permission.CLOSE_CASH),
    "create_supplier": (expenses.create_supplier, None),
    "supplier_payment": (expenses.pay, None),
    "correct_payment": (expenses.correct_payment, None),
    "void_payment": (expenses.void_payment, None),
}


class RecoveryError(ValueError):
    pass


@dataclass
class ImportResult:
    dry_run: bool
    shifts_reopened: int = 0
    imported: int = 0
    present: int = 0
    operations: list = field(default_factory=list)
    decisions: list = field(default_factory=list)
    limitations: list = field(default_factory=list)

    def as_dict(self):
        return asdict(self)


def _timestamp(value):
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is not None:
            return moment.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        pass
    raise RecoveryError("Indicá una fecha y hora válidas con zona horaria.")


def _text(value, label, limit):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or "\x00" in value:
        raise RecoveryError(f"Indicá {label} (1 a {limit} caracteres).")
    return value.strip()


def parse_plan(raw):
    try:
        plan = json.loads(raw)
    except ValueError:
        raise RecoveryError("El plan no es JSON válido.") from None
    if not isinstance(plan, dict) or plan.get("format") != PLAN_FORMAT:
        raise RecoveryError(f"El plan debe tener formato {PLAN_FORMAT}.")
    if not isinstance(plan.get("shifts"), dict) or not isinstance(plan.get("operations"), list):
        raise RecoveryError("Faltan los turnos o las operaciones del plan.")
    for key in ("limitations", "decisions"):
        if not isinstance(plan.get(key, []), list):
            raise RecoveryError("Revisá el informe del puesto.")
    return _timestamp(plan.get("cutoff")), plan


def _funds(opening_cash):
    result = {}
    for key, amount in (opening_cash or {}).items():
        try:
            key = TypeAdapter(Id).validate_python(str(key))
            whole, _, cents = str(amount).partition(".")
            if not whole.isdecimal() or cents not in ("", "0", "00") or str(amount).endswith("."):
                raise ValueError
            result[key] = TypeAdapter(Money).validate_python(whole + ".00")
        except ValueError:
            raise RecoveryError(f"Fondo de apertura inválido para {key}. Usá pesos enteros.") from None
    return result


def _principal(db, command, kind):
    station = db.get(PosStation, UUID(command.station_id), with_for_update={"read": True})
    operator = db.get(PosOperator, UUID(command.operator_id), with_for_update={"read": True})
    if station is None or operator is None:
        raise RecoveryError("El puesto o el operador no existen en la copia restaurada.")
    if station.revoked_at or operator.revoked_at:
        raise RecoveryError("El puesto o el operador están revocados.")
    now = utcnow()
    if command.occurred_at > now + cash.CLOCK_SKEW:
        raise RecoveryError("La hora de la operación está en el futuro.")
    principal = Principal(station.id, operator.id, None, frozenset(map(Permission, operator.permissions)),
                          command.occurred_at, now + timedelta(minutes=5), None)
    permission = KINDS[kind][1]
    if permission:
        principal.require(permission)
    if kind == "cash_checkpoint":
        cash.require_cash_read(principal)
    if kind == "sale" and any(isinstance(p, OnAccount) for p in command.payments):
        principal.require(Permission.SELL_ON_ACCOUNT)
    return principal


def _customer(db, raw, item):
    """Resolver sólo UUID locales aún sin número. Nunca traducir un número histórico a otro."""
    reference = raw.get("customer_id")
    if reference is None:
        return raw
    person = item.get("customer")
    if not isinstance(person, dict) or not person.get("creation_id") or "phone" not in person:
        raise RecoveryError(f"Cuenta {reference}: falta el UUID del alta o la identidad original. Verificá en Fiados.")
    if isinstance(reference, str):
        if reference != person["creation_id"]:
            raise RecoveryError("El UUID local no coincide con el alta de la cuenta.")
        creation = db.get(PosOperation, UUID(reference))
        if not creation or creation.receipt["operation_type"] != "create_customer":
            raise RecoveryError(f"Falta el alta {reference}. Importala antes del movimiento.")
        reference = creation.receipt["resource_id"]
    identifier = TypeAdapter(AccountId).validate_python(reference, strict=True)
    row = db.get(CreditCustomer, identifier, with_for_update=True)
    if row is None:
        raise RecoveryError(f"Cuenta {identifier}: falta el alta en la copia restaurada.")
    if (credits.creation_ids(db, [row])[identifier] != person["creation_id"]
            or row.name.casefold() != " ".join(person.get("name", "").split()).casefold()
            or (row.phone or None) != person["phone"]):
        raise RecoveryError(f"Cuenta {identifier}: cambió el UUID de alta, el nombre o el teléfono. "
                            "Puede ser un número reutilizado. Frená esta cuenta y verificá en Fiados.")
    return dict(raw, customer_id=identifier)


def _register(db, args, original):
    if original is None:
        return credits.register_customer(*args)
    # No reasignar el número que todavía figura en los dos puestos. La secuencia
    # se adelanta en la misma transacción, sin setval (que sobrevive al rollback).
    identifier = TypeAdapter(AccountId).validate_python(original, strict=True)
    db.execute(text("LOCK TABLE credit_customers IN SHARE ROW EXCLUSIVE MODE"))
    if db.get(CreditCustomer, identifier):
        raise RecoveryError(f"Cuenta {identifier}: número reutilizado por otra alta. Verificá en Fiados.")
    result = credits.register_customer(*args, recovered_id=identifier)
    current = db.scalar(text("SELECT last_value FROM credit_customers_id_seq"))
    if current <= identifier:
        db.execute(text(f"ALTER SEQUENCE credit_customers_id_seq RESTART WITH {identifier + 1}"))
    return result


def _ensure_shift(db, principal, command, shifts, funds, audit):
    key = command.shift_id
    if key not in shifts or not isinstance(shifts[key], (dict, type(None))):
        raise RecoveryError(f"Falta el turno {key} en el plan.")
    info = shifts[key] or {}
    register = info.get("cash_register_id")
    shift_id = UUID(key)
    cash.lock_operation(db, shift_id)
    shift = db.get(PosCashShift, shift_id, with_for_update={"key_share": True})
    day = date.fromisoformat(info["business_date"]) if info.get("business_date") else None
    if shift:
        if (register and register != str(shift.cash_register_id)) or (day and day != shift.business_date):
            raise RecoveryError(f"Turno {key}: el cajón o la fecha comercial no coinciden.")
        if key in funds and Decimal(funds[key]) != shift.opening_cash:
            raise RecoveryError(f"Turno {key}: el fondo declarado no coincide.")
        if command.occurred_at < shift.opened_at and not shift.closed_at:
            recovered = db.get(PosRecoveryImport, shift_id)
            if (recovered and recovered.kind == "open_shift"
                    and command.occurred_at.astimezone(cash.BUENOS_AIRES).date() >= shift.business_date):
                shift.opened_at = command.occurred_at
                db.flush()
        return False
    if key not in funds:
        raise RecoveryError(f"Turno {key}: declará el fondo con --opening-cash {key}=IMPORTE.")
    if not register:
        raise RecoveryError(f"Turno {key}: falta el cajón original. Revisá el plan del otro puesto.")
    opened = min(command.occurred_at, _timestamp(info["opened_at"])) if info.get("opened_at") else command.occurred_at
    if day and day > opened.astimezone(cash.BUENOS_AIRES).date():
        raise RecoveryError(f"Turno {key}: revisá la fecha comercial y la primera hora registrada.")
    opening = OpenShiftCommand(operation_id=key, station_id=command.station_id, operator_id=command.operator_id,
                               occurred_at=opened, cash_register_id=register, opening_cash=funds[key])

    def reopen(db, principal, cmd, operation_id, received):
        cash.open_shift(db, principal, cmd, operation_id, opened)
        if day:
            db.get(PosCashShift, operation_id).business_date = day

    _, replay = cash.confirm_operation(db, principal, opening, "open_shift", reopen, commit=False)
    if replay:
        raise RecoveryError("Ya existe el recibo de apertura pero falta el turno. Revisá Caja Mostral.")
    audit(shift_id, "open_shift")
    db.flush()  # Membresía de ambos puestos aun con autoflush desactivado.
    return True


def _process(db, item, shifts, funds, audit, blocked_accounts, blocked_shifts):
    kind, raw = item["kind"], item["command"]
    if kind not in KINDS or item.get("operation_id") != raw["operation_id"]:
        raise RecoveryError("Tipo desconocido o ID distinto del comando.")
    if item.get("state", "confirmed") not in ("confirmed", "pending", "review"):
        raise RecoveryError("Estado de operación desconocido.")
    if kind in ("sale", "credit_payment") and isinstance(raw.get("customer_id"), str):
        raw = _customer(db, raw, item)
    command = REQUESTS[kind].model_validate_json(json.dumps(raw))
    principal = _principal(db, command, kind)
    reopened = False

    def apply_one(db, principal, cmd, operation_id, received):
        nonlocal reopened
        # confirm_operation ya consultó el UUID y comparó la huella, incluso en revisión.
        if item.get("state") == "review":
            raise RecoveryError("En revisión en el puesto. Verificá el rechazo y conciliá el ID original.")
        if kind == "sale":
            validate_sale_texts(cmd)
        if kind in ("sale", "credit_payment") and raw.get("customer_id") is not None:
            if raw["customer_id"] in blocked_accounts or item["command"]["customer_id"] in blocked_accounts:
                raise RecoveryError(f"Cuenta {cmd.customer_id}: resolvé primero la operación anterior en Fiados.")
            _customer(db, raw, item)
        if kind in ("cash_checkpoint", "close_shift") and cmd.shift_id in blocked_shifts:
            raise RecoveryError("Resolvé las operaciones pendientes del turno antes de preparar o cerrar la caja.")
        if hasattr(cmd, "shift_id"):
            reopened = _ensure_shift(db, principal, cmd, shifts, funds, audit)
        args = db, principal, cmd, operation_id, received
        if kind == "create_customer":
            return _register(db, args, item.get("customer_id"))
        if kind in ("open_shift", "close_shift"):
            if kind == "close_shift" and (not item.get("received_at") or item.get("state") != "confirmed"):
                raise RecoveryError("Cierre sin confirmar. Verificá el conteo y la preparación de ambos puestos.")
            original = _timestamp(item["received_at"]) if item.get("received_at") else cmd.occurred_at
            if original > received + cash.CLOCK_SKEW or original < cmd.occurred_at - cash.CLOCK_SKEW:
                raise RecoveryError("Revisá la hora del recibo de caja.")
            if kind == "open_shift":
                if cmd.operation_id in funds and Decimal(cmd.opening_cash) != Decimal(funds[cmd.operation_id]):
                    raise RecoveryError("El fondo declarado difiere del comando de apertura.")
                return cash.open_shift(db, principal, cmd, operation_id, original)
            resource = cash.close_shift(db, principal, cmd, operation_id, original)
            db.get(PosCashShift, UUID(cmd.shift_id)).closed_at = original
            return resource
        return KINDS[kind][0](*args)

    # No usar prepare_sale: su rama de rechazo confirma una revisión en otra transacción.
    # record_sale conserva las validaciones de turno, autorización offline, secuencia, MP y saldo.
    receipt, replay = cash.confirm_operation(db, principal, command, kind, apply_one, commit=False)
    if kind == "create_customer" and item.get("customer_id") not in (None, receipt.resource_id):
        raise RecoveryError("El número de cuenta no coincide con el recibo del alta.")
    if not replay:
        audit(UUID(command.operation_id), kind)
    db.flush()
    return replay, reopened, receipt.resource_id


def _order(item):
    try:
        moment = _timestamp(item["command"]["occurred_at"])
        return moment, {"open_shift": 0, "create_customer": 1, "create_supplier": 1,
                        "cash_checkpoint": 3, "close_shift": 4}.get(item["kind"], 2)
    except (KeyError, TypeError, ValueError):
        return datetime.max.replace(tzinfo=UTC), 0


def _preview_sequences(db, operations):
    # nextval por sí solo no se revierte. RESTART en PostgreSQL es transaccional:
    # el ensayo usa la misma numeración y el rollback descarta hasta los avances.
    kinds = {item["kind"] for item in operations if isinstance(item, dict) and isinstance(item.get("kind"), str)}
    for table, triggers in (
        ("credit_customers", {"create_customer"}),
        ("credit_movements", {"sale", "credit_payment", "sale_correction"}),
        ("suppliers", {"create_supplier"}),
        ("business_entries", {"supplier_payment"}),
    ):
        if triggers & kinds:
            db.execute(text(f"LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE"))
            sequence = table + "_id_seq"
            current, called = db.execute(text(f"SELECT last_value, is_called FROM {sequence}")).one()
            db.execute(text(f"ALTER SEQUENCE {sequence} RESTART WITH {current + int(called)}"))


def import_plan(db, raw, *, imported_by, note, opening_cash=None, apply=False):
    """Usar una sesión exclusiva. El ensayo conserva las dependencias hasta el rollback final."""
    imported_by = _text(imported_by, "quién importa", 80)
    note = _text(note, "el motivo", 200)
    cutoff, plan = parse_plan(raw)
    funds = _funds(opening_cash)
    result = ImportResult(not apply, decisions=list(plan.get("decisions", [])),
                          limitations=list(plan.get("limitations", [])))

    def audit(identifier, kind):
        db.add(PosRecoveryImport(operation_id=identifier, kind=kind, cutoff=cutoff,
                                 imported_by=imported_by, note=note, imported_at=utcnow()))

    blocked_accounts, blocked_shifts = set(), set()
    try:
        if not apply:
            _preview_sequences(db, plan["operations"])
        for item in sorted(plan["operations"], key=_order):
            info = {key: item.get(key) for key in ("operation_id", "kind")} if isinstance(item, dict) else {}
            try:
                with db.begin_nested():
                    replay, reopened, resource = _process(
                        db, item, plan["shifts"], funds, audit, blocked_accounts, blocked_shifts)
                if apply:
                    db.commit()
            except (RecoveryError, cash.PosCashError) as error:
                reason = str(error)
            except AccessDenied:
                reason = "El operador no tiene permiso o el puesto no pertenece al cajón."
            except (IntegrityError, DataError):
                reason = "Conflicto de datos. Revisá la operación y sus vínculos originales."
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                reason = "Comando inválido. Revisá los datos originales del puesto."
            else:
                result.present += int(replay)
                result.imported += int(not replay)
                result.shifts_reopened += int(reopened)
                status = "presente" if replay else "importada" if apply else "importable"
                result.operations.append(dict(info, status=status, resource_id=resource))
                continue
            if apply:
                db.rollback()
            if isinstance(item, dict) and isinstance(item.get("command"), dict):
                cmd = item["command"]
                if isinstance(cmd.get("customer_id"), (str, int)):
                    blocked_accounts.add(cmd["customer_id"])
                if isinstance(cmd.get("shift_id"), str):
                    blocked_shifts.add(cmd["shift_id"])
            result.decisions.append(dict(info, reason=reason))
    finally:
        db.rollback()
    return result
