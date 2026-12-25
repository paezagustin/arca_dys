from pydantic import Field, model_validator
from sqlalchemy import func, select

from app.models.business import BusinessEntry, Supplier
from app.services import business, metrics
from app.services.listings import business_today
from .common import Id, Input, failure, money, required


class Provider(Input):
    proveedor_id: Id


class Save(Input):
    proveedor_id: Id = None
    version: Id = None
    nombre: str = Field(default=None, min_length=1, max_length=150)
    contacto: str = Field(default=None, max_length=200)
    notas: str = Field(default=None, max_length=2000)
    activo: bool = None

    @model_validator(mode="after")
    def check(self):
        if bool(self.proveedor_id) != bool(self.version) or not (self.proveedor_id or self.nombre):
            raise ValueError("Indicá nombre para crear o proveedor y versión para editar.")
        return self


def info(row):
    return dict(proveedor_id=row.id, nombre=row.name, contacto=row.contact, notas=row.notes,
                activo=row.active, version=row.version)


def detail(db, ctx, args):
    row = required(db, Supplier, args.proveedor_id, "Proveedor no encontrado.")
    today = business_today()
    start, end = metrics.bounds(today.year, today.month)
    count, total = db.execute(select(func.count(), func.sum(BusinessEntry.amount)).where(
        BusinessEntry.kind == "expense", BusinessEntry.active, BusinessEntry.supplier_id == row.id,
        BusinessEntry.entry_date.between(start, end))).one()
    return dict(info(row), cbu=row.cbu, alias=row.alias, egresos_mes=dict(cantidad=count, total=money(total)))


def save(db, ctx, args):
    old = required(db, Supplier, args.proveedor_id, "Proveedor no encontrado.") if args.proveedor_id else None
    name = args.nombre if args.nombre is not None else old.name
    key = " ".join(name.casefold().split())
    if not old:
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("supplier:" + key, 0))))
        existing = db.scalar(select(Supplier).where(Supplier.name_key == key))
        if existing:
            return failure("duplicado", "Ya hay un proveedor con ese nombre.", existente=info(existing))
    active = args.activo if args.activo is not None else (old.active if old else True)
    values = dict(name=name, version=args.version, active="1" if active else "0",
                  contact=old.contact if old and args.contacto is None else args.contacto,
                  notes=old.notes if old and args.notas is None else args.notas)
    if old:
        db.expire(old)
    return dict(proveedor=info(business.save_supplier(db, values, ctx.actor, args.proveedor_id)))


OPERATIONS = {"ver_proveedor": (Provider, detail), "guardar_proveedor": (Save, save)}
