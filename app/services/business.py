"""Gestión manual: sin dependencias de facturación ni de Mercado Pago."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID
from sqlalchemy import select, func
from app.models.business import BusinessEntry, Supplier

KINDS = {"sale": "Venta del día", "expense": "Egreso"}
EXPENSE_TYPES = {"white": "En Blanco", "black": "En Negro"}
PAYMENT_METHODS = {"cash": "Efectivo", "transfer": "Transferencia", "mercado_pago": "Mercado Pago", "debit": "Débito"}


def clean_text(value, label, maximum, required=False):
    value = str(value or "").strip()
    if len(value) > maximum or (required and not value):
        raise ValueError(f"Revisá {label}: {'es obligatorio y ' if required else ''}admite hasta {maximum} caracteres")
    return value


def money(value, *, allow_zero=False):
    try:
        value = str(value).strip().replace(",", ".")
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero) or amount >= Decimal("10000000000000000") or amount != amount.quantize(Decimal("0.01")):
            raise ValueError()
        return amount.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Ingresá un importe válido dentro del rango permitido") from None


def record_date(value):
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        raise ValueError("Ingresá una fecha válida") from None


def snapshot(row):
    fields = ("kind", "entry_date", "amount", "cash_amount", "mp_amount", "credit_amount", "expense_type", "supplier_id", "description", "version") if isinstance(row, BusinessEntry) else ("name", "contact", "notes", "cbu", "alias", "active", "version")
    return {key: str(getattr(row, key)) if isinstance(getattr(row, key), (date, Decimal)) else getattr(row, key) for key in fields}


class VersionConflict(ValueError):
    pass


def check_version(row, value):
    try:
        matches = row.version == int(value)
    except (ValueError, TypeError):
        matches = False
    if not matches:
        raise VersionConflict("Este registro cambió en otra ventana. Volvé a abrirlo antes de corregirlo")


def _lock_entry(db, entry_id):
    # El POS toma primero el turno y después el egreso. Mantener ese orden también en Gestión.
    from app.models.mostral_pos import PosCashMovement, PosCashShift

    shift_id = db.scalar(select(func.coalesce(BusinessEntry.pos_shift_id, PosCashMovement.shift_id))
                         .select_from(BusinessEntry).outerjoin(PosCashMovement, PosCashMovement.expense_id == BusinessEntry.id)
                         .where(BusinessEntry.id == entry_id))
    if shift_id:
        db.get(PosCashShift, shift_id, with_for_update=True)
    return db.scalar(select(BusinessEntry).where(BusinessEntry.id == entry_id)
                     .with_for_update().execution_options(populate_existing=True))


def _sync_expense(db, row):
    from app.models.mostral_pos import PosCashMovement, PosCashShift
    from app.services.mostral_pos_expenses import sync_movement

    shift_id = row.pos_shift_id or db.scalar(select(PosCashMovement.shift_id).where(PosCashMovement.expense_id == row.id))
    if not shift_id:
        return
    shift = db.get(PosCashShift, shift_id, with_for_update=True)
    if row.pos_shift_id and not shift.closed_at and row.entry_date != shift.business_date:
        raise ValueError("La fecha del pago debe coincidir con el turno.")
    sync_movement(db, row, shift)


def save_entry(db, values, actor, entry_id=None, *, origin="manual"):
    row = _lock_entry(db, entry_id) if entry_id else None
    if entry_id and (row is None or not row.active):
        raise ValueError("Registro no encontrado")
    if row:
        check_version(row, values.get("version"))
    kind = str(values.get("kind", ""))
    if kind not in KINDS:
        raise ValueError("Elegí venta o egreso")
    expense_type = values.get("expense_type") if kind == "expense" else None
    if kind == "expense" and expense_type not in EXPENSE_TYPES:
        raise ValueError("Elegí En Blanco o En Negro")
    if row and row.kind != kind:
        raise ValueError("No se puede convertir una venta en un egreso ni un egreso en venta")
    supplier_id = None
    if values.get("supplier_id"):
        try:
            supplier_id = int(values["supplier_id"])
        except (ValueError, TypeError):
            raise ValueError("Elegí un proveedor válido") from None
        supplier = db.get(Supplier, supplier_id)
        if kind != "expense" or supplier is None or (not supplier.active and (row is None or row.supplier_id != supplier_id)):
            raise ValueError("El proveedor debe estar activo y solo se usa para egresos")
    cash, mp, credit = None, None, None
    if kind == "sale":
        cash_input = str(values.get("cash_amount", "")).strip()
        mp_input = str(values.get("mp_amount", "")).strip()
        # Un formulario abierto antes de la actualización puede omitir el fiado.
        saved_credit = row.credit_amount if row and row.credit_amount is not None else ""
        credit_input = str(values.get("credit_amount", saved_credit)).strip()
        if not cash_input and not mp_input and not credit_input:
            raise ValueError("Ingresá un monto en efectivo, Mercado Pago o fiado")
        cash = money(cash_input or "0", allow_zero=True)
        mp = money(mp_input or "0", allow_zero=True)
        credit = money(credit_input or "0", allow_zero=True)
    data = {"kind": kind, "entry_date": record_date(values.get("entry_date")),
        "amount": money(cash + mp + credit, allow_zero=True) if kind == "sale" else money(values.get("amount")),
        "cash_amount": cash, "mp_amount": mp, "credit_amount": credit,
        "expense_type": expense_type, "supplier_id": supplier_id,
        "description": clean_text(values.get("description"), "la descripción", 2000) if kind == "expense" else ""}
    if row is None:
        try:
            key = str(UUID(str(values.get("entry_key", ""))))
        except (ValueError, TypeError):
            raise ValueError("Reabrí el formulario para guardar el registro") from None
        existing = db.scalar(select(BusinessEntry).where(BusinessEntry.entry_key == key))
        if existing:
            if not existing.active:
                raise ValueError("Este registro fue eliminado. Abrí un formulario nuevo si querés cargar otro")
            if all(getattr(existing, key) == value for key, value in data.items()):
                return existing
            raise ValueError("El formulario ya fue utilizado. Abrí uno nuevo")
        row = BusinessEntry(entry_key=key, origin=origin, version=1, **data)
        if origin == "chat":
            row.created_by = actor
        db.add(row)
    else:
        for key, value in data.items():
            setattr(row, key, value)
        if row.pos_operation_id:
            row.receipt_number = clean_text(values.get("receipt_number", row.receipt_number), "el comprobante", 80) or None
            method = values.get("payment_method", row.payment_method)
            if method not in PAYMENT_METHODS:
                raise ValueError("Elegí el medio de pago")
            row.payment_method = method
        if kind == "expense":
            _sync_expense(db, row)
        row.version += 1
    db.flush()
    db.commit()
    return row


def delete_entry(db, entry_id, version):
    row = _lock_entry(db, entry_id)
    if row is None:
        raise LookupError("Registro no encontrado")
    if row.active:
        check_version(row, version)
        # Conservar IDs, datos originales y referencias de importación.
        row.active = False
        if row.kind == "expense":
            _sync_expense(db, row)
        row.version += 1
        db.commit()
    return row


def save_supplier(db, values, actor, supplier_id=None):
    row = db.scalar(select(Supplier).where(Supplier.id == supplier_id).with_for_update()) if supplier_id else None
    if supplier_id and row is None:
        raise ValueError("Proveedor no encontrado")
    if row:
        check_version(row, values.get("version"))
    name = clean_text(values.get("name"), "el nombre", 150, True)
    # Un formulario abierto antes de la actualización puede omitir estos campos.
    cbu = str(values.get("cbu", row.cbu if row else None) or "").strip()
    alias = str(values.get("alias", row.alias if row else None) or "").strip()
    if cbu and not re.fullmatch(r"[0-9]{22}", cbu):
        raise ValueError("El CBU debe tener 22 dígitos")
    if alias and not re.fullmatch(r"[A-Za-z0-9.\-]{6,20}", alias):
        raise ValueError("El alias debe tener de 6 a 20 caracteres: letras sin acentos, números, puntos o guiones medios")
    data = {"name": name, "name_key": clean_text(" ".join(name.casefold().split()), "el nombre normalizado", 150, True),
        "contact": clean_text(values.get("contact"), "el contacto", 200),
        "notes": clean_text(values.get("notes"), "las notas", 2000), "active": values.get("active", "1") == "1",
        "cbu": cbu or None, "alias": alias or None}

    if row is None:
        row = Supplier(version=1, **data)
        db.add(row)
    else:
        for key, value in data.items():
            setattr(row, key, value)
        row.version += 1
    db.flush()
    db.commit()
    return row
