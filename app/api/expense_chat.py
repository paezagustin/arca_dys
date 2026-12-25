"""Operaciones de Gestión habilitadas en el enlace privado de chat."""
import json
from calendar import monthrange
from decimal import Decimal
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.models.business import BusinessEntry, Supplier
from app.services import business, restock
from app.services.listings import business_today

DateText = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
TYPES = {"blanco": "white", "negro": "black"}


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class SupplierSearch(Input):
    texto: str = Field(min_length=1, max_length=150)


class Expense(Input):
    fecha: DateText
    monto: int | Annotated[Decimal, Field(decimal_places=2)] = Field(gt=0, lt=10**16)
    tipo: Literal["blanco", "negro"]
    proveedor_id: int = Field(default=None, ge=1, le=2147483647)
    descripcion: str = Field(min_length=1, max_length=2000)
    clave: str = Field(default=None, min_length=1, max_length=128)


class Listing(Input):
    desde: DateText = None
    hasta: DateText = None


def expense(row):
    return dict(id=row.id, version=row.version, fecha=row.entry_date.isoformat(), monto=str(row.amount),
                tipo={"white": "blanco", "black": "negro"}.get(row.expense_type),
                proveedor_id=row.supplier_id, descripcion=row.description)


def _register(db, channel, actor, args):
    values = dict(kind="expense", entry_date=business.record_date(args.fecha), amount=business.money(args.monto),
                  expense_type=TYPES[args.tipo], supplier_id=args.proveedor_id,
                  description=restock.checked_text(args.descripcion, "la descripción", 2000, required=True))
    identity = ["clave", args.clave] if args.clave else ["datos", values]
    key = uuid5(NAMESPACE_URL, json.dumps(["expense", channel, actor, identity], sort_keys=True, default=str))
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"expense:{key}", 0))))
    existed = db.scalar(select(BusinessEntry.id).where(BusinessEntry.entry_key == str(key))) is not None
    row = business.save_entry(db, dict(values, entry_key=key), actor, origin="chat")
    if existed:
        return {"egreso": expense(row), "ya_registrado": True,
                "mensaje": "Ya había un egreso idéntico. No se guardó otro. Si es un egreso distinto, repetí con una clave nueva."}
    return {"egreso": expense(row), "ya_registrado": False}


def _listing(db, args):
    today = business_today()
    start = business.record_date(args.desde) if args.desde else today.replace(day=1)
    end = business.record_date(args.hasta) if args.hasta else today.replace(day=monthrange(today.year, today.month)[1])
    if not 0 <= (end - start).days < 93:
        raise ValueError("Revisá el período.")
    query = (select(BusinessEntry, Supplier.name).outerjoin(Supplier, Supplier.id == BusinessEntry.supplier_id)
             .where(BusinessEntry.kind == "expense", BusinessEntry.active.is_(True),
                    BusinessEntry.entry_date.between(start, end))
             .order_by(BusinessEntry.entry_date.desc(), BusinessEntry.id.desc()))
    rows, total = [], Decimal("0.00")
    for row, name in db.execute(query):
        rows.append(dict(expense(row), proveedor=name))
        total += row.amount
    return dict(desde=start.isoformat(), hasta=end.isoformat(), filas=rows, total=str(total))


def handle(db, channel, actor, operation, data):
    if operation == "buscar_proveedor":
        term = SupplierSearch.model_validate(data).texto
        query = (select(Supplier.id, Supplier.name).where(Supplier.active.is_(True),
                 Supplier.name_key.contains(" ".join(term.casefold().split()), autoescape=True))
                 .order_by(Supplier.name_key, Supplier.id).limit(20))
        return {"proveedores": [{"id": key, "nombre": name} for key, name in db.execute(query)]}
    if operation == "registrar_egreso":
        return _register(db, channel, actor, Expense.model_validate(data))
    if operation == "listar_egresos":
        return _listing(db, Listing.model_validate(data))
    raise ValueError("Operación desconocida")
