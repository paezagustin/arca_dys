"""Pagos de caja. El UUID de alta también identifica al proveedor sin conexión."""
import json
from decimal import Decimal
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models.billing import utcnow
from app.models.business import BusinessEntry, Supplier
from app.models.mostral_pos import PosCashMovement, PosCashShift, PosCashShiftStation, PosOperation
from app.services.mostral_pos_cash import (
    CLOCK_SKEW, SHIFT_PERMISSIONS, PosCashError, invalidate_checkpoint, lock_member_shift, shift_details,
)
from contracts.mostral_pos.v1.models import SupplierItem, SupplierList

METHODS = {"cash": "Efectivo", "transfer": "Transferencia", "mercado_pago": "Mercado Pago", "debit": "Débito"}


def suppliers(db):
    items = [SupplierItem(id=row.id, name=row.name, alias=row.alias) for row in db.scalars(
        select(Supplier).where(Supplier.active).order_by(Supplier.name_key))]
    version = sha256(json.dumps([item.model_dump() for item in items]).encode()).hexdigest()
    return SupplierList(items=items, version=version, generated_at=utcnow())


def create_supplier(db, principal, command, operation_id, received_at):
    name = " ".join(command.name.split())
    key = name.casefold()
    if not key or len(key) > 150:
        raise PosCashError(422, "invalid_request", "Revisá el nombre del proveedor.")
    db.execute(insert(Supplier).values(name=name, name_key=key).on_conflict_do_nothing(index_elements=["name_key"]))
    supplier = db.scalar(select(Supplier).where(Supplier.name_key == key).with_for_update(read=True))
    if not supplier.active:
        raise PosCashError(409, "reconciliation_required", "El proveedor está archivado. Revisalo en Gestión.")
    return supplier.id


def _supplier(db, key, station_id):
    if key is None:
        return None
    if isinstance(key, str):
        op = db.get(PosOperation, UUID(key))
        if not op or op.station_id != station_id or op.receipt["operation_type"] != "create_supplier":
            raise PosCashError(409, "reconciliation_required", "Falta sincronizar el proveedor de este puesto.")
        key = op.receipt["resource_id"]
    supplier = db.get(Supplier, key, with_for_update={"read": True})
    if supplier is None or not supplier.active:
        raise PosCashError(409, "reconciliation_required", "Elegí un proveedor activo.")
    return supplier


def _open(db, principal, command, now):
    shift = lock_member_shift(db, principal, command.shift_id)
    if shift.closed_at:
        raise PosCashError(409, "shift_conflict", "El turno ya está cerrado.")
    # Una cola puede sobrevivir a la sesión que la creó. confirm_operation valida puesto y operador.
    if not shift.opened_at - CLOCK_SKEW <= command.occurred_at <= now + CLOCK_SKEW:
        raise PosCashError(409, "reconciliation_required", "La hora del pago queda fuera del turno.")
    return shift


def reason(supplier, detail):
    return (("Pago a proveedor · " + supplier.name if supplier else "Gasto del local")
            + (" · " + detail if detail else ""))[:200]


def pay(db, principal, command, operation_id, received_at):
    shift = _open(db, principal, command, received_at)
    supplier = _supplier(db, command.supplier_id, principal.station_id)
    expense = BusinessEntry(
        entry_key=f"mostral:{operation_id}", pos_operation_id=operation_id, pos_shift_id=shift.id,
        origin="mostral", kind="expense", entry_date=shift.business_date, amount=Decimal(command.amount),
        supplier_id=supplier.id if supplier else None, expense_type=command.expense_type,
        payment_method=command.payment_method, receipt_number=command.receipt_number.strip() or None,
        description=command.description.strip() or ("" if supplier else "Gasto del local"),
    )
    db.add(expense)
    db.flush()
    if command.payment_method == "cash":
        db.add(PosCashMovement(id=operation_id, shift_id=shift.id, kind="withdrawal", amount=expense.amount,
                               reason=reason(supplier, command.description.strip()), expense_id=expense.id))
    invalidate_checkpoint(db, shift.id, principal.station_id)


def void_payment(db, principal, command, operation_id, received_at):
    shift = _open(db, principal, command, received_at)
    target = UUID(command.payment_id)
    movement = db.scalar(select(PosCashMovement).where(PosCashMovement.id == target,
                          PosCashMovement.shift_id == shift.id, PosCashMovement.kind == "withdrawal"))
    if movement:
        if not movement.expense_id:
            raise PosCashError(422, "invalid_request", "El retiro no corresponde a un egreso.")
        condition = BusinessEntry.id == movement.expense_id
    else:
        condition = (BusinessEntry.pos_operation_id == target) & (BusinessEntry.pos_shift_id == shift.id)
    expense = db.scalar(select(BusinessEntry).where(condition).with_for_update())
    if not expense:
        raise PosCashError(404, "not_found", "No encontramos el pago en este turno.")
    if expense.active:
        expense.active = False
        expense.version += 1
        if movement:
            movement.active = False
        original = db.get(PosOperation, target)
        invalidate_checkpoint(db, shift.id, original.station_id)
        invalidate_checkpoint(db, shift.id, principal.station_id)
    return command.payment_id


def payment_state(db, principal):
    # El alta está habilitada incluso para operadores sin acceso al arqueo.
    statement = (select(PosCashShift).join(PosCashShiftStation)
                 .where(PosCashShiftStation.station_id == principal.station_id, PosCashShift.closed_at.is_(None)))
    shift = db.scalar(statement.with_for_update(of=PosCashShift, read=True))
    if not shift:
        return {"shift_id": None, "expected_cash": None, "items": []}
    expected = shift_details(db, statement).expected_cash if principal.permissions & SHIFT_PERMISSIONS else None
    rows = db.execute(select(BusinessEntry, Supplier.name, PosOperation.occurred_at)
                      .join(PosOperation, PosOperation.id == BusinessEntry.pos_operation_id)
                      .outerjoin(Supplier, Supplier.id == BusinessEntry.supplier_id)
                      .where(BusinessEntry.pos_shift_id == shift.id).order_by(PosOperation.occurred_at))
    return {"shift_id": str(shift.id), "expected_cash": expected, "items": [
        dict(payment_id=str(e.pos_operation_id), active=e.active, name=name or "Gasto del local",
             amount=format(e.amount, ".2f"), payment_method=e.payment_method, expense_type=e.expense_type,
             description=e.description, receipt_number=e.receipt_number, occurred_at=at)
        for e, name, at in rows]}
