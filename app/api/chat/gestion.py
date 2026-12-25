from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator
from sqlalchemy import func, select

from app.api.business import daily_suggestion
from app.api.expense_chat import TYPES, expense
from app.models.business import BusinessEntry
from app.models.registers import EMPLOYEES, SALARY_MEDIA, SalaryPayment
from app.services import business, registers, restock
from app.services.listings import business_today
from .common import DateText, Id, Input, Key, Period, Pesos, failure, money, repeated, required
from .resumen import sale

Component = Annotated[int, Field(ge=0, lt=10**16)]
Employee = Literal[*EMPLOYEES]


class Day(Input):
    fecha: DateText = None


class Save(Input):
    id: Id = None
    version: Id = None
    clave: Key = None

    @model_validator(mode="after")
    def editing(self):
        if bool(self.id) != bool(self.version):
            raise ValueError("Para corregir, mandá el ID y la versión.")
        return self


class Sale(Save):
    fecha: DateText
    efectivo: Component = None
    mercado_pago: Component = None
    fiado: Component = None

    @model_validator(mode="after")
    def amounts(self):
        if self.efectivo is self.mercado_pago is self.fiado is None:
            raise ValueError("Completá por lo menos un importe.")
        return self


class Record(Input):
    id: Id
    version: Id


class Expense(Record):
    fecha: DateText = None
    monto: int | Annotated[Decimal, Field(decimal_places=2)] = Field(default=None, gt=0, lt=10**16)
    tipo: Literal["blanco", "negro"] = None
    proveedor_id: Id | None = None
    descripcion: str = Field(default=None, max_length=2000)


class Delete(Record):
    tipo: Literal["venta", "egreso"]


class Salaries(Period):
    empleado: Employee = None


class Salary(Save, Day):
    empleado: Employee
    importe: Pesos
    medio: Literal[*SALARY_MEDIA] = None


def existing_sale(db, day):
    return db.scalar(select(BusinessEntry).where(BusinessEntry.kind == "sale", BusinessEntry.active,
                                                 BusinessEntry.entry_date == day))


def suggestion(db, ctx, args):
    day = business.record_date(args.fecha) if args.fecha else business_today()
    data = daily_suggestion(db, day)
    pos = data["mostral"]
    existing = existing_sale(db, day)
    return dict(fecha=day, efectivo=money(pos["cash"] or None), mercado_pago=money(data["total"] or None),
                fiado=money(data["credit"] or None), aclaraciones=data["credit_lines"],
                detalle_electronico=pos["electronic_detail"], turnos_abiertos=pos["open_shifts"],
                turnos_cerrados=pos["closed_shifts"], ya_registrada=sale(existing) if existing else None)


def entry(db, identifier, kind):
    row = required(db, BusinessEntry, identifier, "Registro no encontrado.")
    if row.kind != kind:
        raise restock.Conflict("El tipo no coincide con el registro.")
    return row


def save_sale(db, ctx, args):
    day = business.record_date(args.fecha)
    old = entry(db, args.id, "sale") if args.id else None
    if old and not old.active:
        raise LookupError("Venta eliminada.")
    values = dict(kind="sale", version=args.version, entry_date=day)
    for name, column in (("efectivo", "cash_amount"), ("mercado_pago", "mp_amount"), ("fiado", "credit_amount")):
        value = getattr(args, name)
        if value is None and old:
            value = getattr(old, column)
        values[column] = value if value is not None else ""
    previous = None
    if not old:
        key = ctx.key(db, args)
        values["entry_key"] = key
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"sale:{day}", 0))))
        previous = db.scalar(select(BusinessEntry).where(BusinessEntry.entry_key == key))
        existing = existing_sale(db, day)
        if existing and not previous:
            return failure("duplicado", "Ya hay una venta para esa fecha.", existente=sale(existing))
    row = business.save_entry(db, values, ctx.actor, args.id, origin="chat")
    return repeated(previous is not None, venta=sale(row))


def correct(db, ctx, args):
    old = entry(db, args.id, "expense")
    if not old.active:
        raise LookupError("Egreso eliminado.")
    if not args.model_fields_set - {"id", "version"}:
        raise ValueError("Indicá qué dato querés corregir.")
    data = dict(kind="expense", version=args.version, entry_date=args.fecha or old.entry_date,
                expense_type=TYPES.get(args.tipo, old.expense_type), amount=args.monto or old.amount,
                supplier_id=args.proveedor_id if "proveedor_id" in args.model_fields_set else old.supplier_id,
                description=args.descripcion if args.descripcion is not None else old.description)
    return dict(egreso=expense(business.save_entry(db, data, ctx.actor, old.id)))


def delete(db, ctx, args):
    row = entry(db, args.id, "sale" if args.tipo == "venta" else "expense")
    existed = not row.active
    row = business.delete_entry(db, row.id, args.version)
    return repeated(existed, eliminado=True, id=row.id, version=row.version)


def salary(row):
    return dict(id=row.id, version=row.version, fecha=row.entry_date, empleado=row.employee,
                importe=money(row.amount), medio=row.medium)


def salaries(db, ctx, args):
    start, end = args.dates(366)
    query = select(SalaryPayment).where(SalaryPayment.deleted_at.is_(None), SalaryPayment.entry_date.between(start, end))
    if args.empleado:
        query = query.where(SalaryPayment.employee == args.empleado)
    rows = list(db.scalars(query.order_by(SalaryPayment.entry_date.desc(), SalaryPayment.id.desc())))
    return dict(filas=[salary(r) for r in rows], total=money(sum(r.amount for r in rows)))


def pay(db, ctx, args):
    old = required(db, SalaryPayment, args.id, "Sueldo no encontrado.") if args.id else None
    day = args.fecha or (old.entry_date if old else business_today()).isoformat()
    medium = args.medio or (old.medium if old else "mercado pago")
    key = ctx.key(db, args, fecha=day, medio=medium)
    previous = db.scalar(select(SalaryPayment.id).where(SalaryPayment.entry_key == key)) if not old else None
    data = dict(entry_key=key, entry_date=day, employee=args.empleado, medium=medium,
                amount=args.importe, version=args.version)
    if old:
        db.expire(old)
    row = registers.save_register(db, SalaryPayment, data, args.id)
    return repeated(previous is not None, sueldo=salary(row))


def remove_salary(db, ctx, args):
    old = required(db, SalaryPayment, args.id, "Sueldo no encontrado.")
    existed = old.deleted_at is not None
    db.expire(old)
    row = registers.delete_salary(db, args.id, args.version)
    return repeated(existed, eliminado=True, id=row.id, version=row.version)


OPERATIONS = {
    "sugerir_venta_dia": (Day, suggestion), "registrar_venta_dia": (Sale, save_sale),
    "corregir_egreso": (Expense, correct), "eliminar_registro_gestion": (Delete, delete),
    "listar_sueldos": (Salaries, salaries), "registrar_sueldo": (Salary, pay),
    "eliminar_sueldo": (Record, remove_salary),
}
