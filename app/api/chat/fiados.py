from typing import Literal

from pydantic import Field, model_validator
from sqlalchemy import func, select

from app.models.credits import CreditCustomer, CreditMovement, CreditMovementChange
from app.services import credits
from app.services.listings import business_today, paginate
from .common import DateText, Id, Input, Key, Page, Pesos, failure, money, pages, repeated, required


class Search(Page):
    texto: str = Field(default="", max_length=150)
    estado: Literal["con_deuda", "sin_deuda", "todas"] = "con_deuda"


class Account(Input):
    persona_id: Id
    historial: bool = False


class Detail(Account, Page):
    pass


class Person(Input):
    persona_id: Id = None
    version: Id = None
    nombre: str = Field(min_length=1, max_length=150)
    referencia: str = Field(default="", max_length=80)
    celular: str = Field(default="", max_length=15)
    limite: Pesos | None = None
    es_otra_persona: bool = False
    clave: Key = None

    @model_validator(mode="after")
    def editing(self):
        if bool(self.persona_id) != bool(self.version):
            raise ValueError("Para editar, mandá persona y versión.")
        return self


class Purchase(Input):
    persona_id: Id
    version: Id
    importe: Pesos
    fecha: DateText = None
    detalle: str = Field(default="", max_length=2000)
    clave: Key = None


class Payment(Purchase):
    importe: Pesos = None
    saldar: bool = False

    @model_validator(mode="after")
    def amount(self):
        if bool(self.importe) == self.saldar:
            raise ValueError("Indicá el importe o elegí saldar.")
        return self


class Delete(Input):
    movimiento_id: Id
    version: Id
    persona_version: Id
    clave: Key = None


class Correction(Delete):
    importe: Pesos = None
    fecha: DateText = None
    detalle: str = Field(default=None, max_length=2000)


def person(row, balance):
    return dict(persona_id=row.id, nombre=row.name, referencia=row.alias, celular=row.phone,
                saldo=money(balance), limite=money(row.credit_limit), version=row.version)


def account(db, row):
    return person(row, credits.account_balance(db, row.id))


def search(db, ctx, args):
    state = {"con_deuda": "debt", "sin_deuda": "clear", "todas": "all"}[args.estado]
    query = credits.accounts_statement(args.texto, state, include_phone=True)
    total = db.scalar(select(func.sum(query.order_by(None).subquery().c.balance)))
    page = paginate(db, query, args.pagina, scalars=False)
    return dict(**pages(page), saldo_total=money(total or 0), cuentas=[person(*pair) for pair in page.items])


def movements(db, pairs):
    rows = [row for row, _ in pairs]
    products = credits.purchase_details(db, rows)
    reversed_ids = set(db.scalars(select(CreditMovement.reversal_of).where(
        CreditMovement.reversal_of.in_([r.id for r in rows]))))
    return [dict(movimiento_id=r.id, fecha=r.entry_date, tipo=r.kind, importe=money(abs(r.delta)),
                 saldo=money(balance), detalle=r.observation, productos=products.get(r.id, {}).get("lines", []),
                 version=r.version, de_mostral=r.pos_operation_id is not None,
                 editable=r.pos_operation_id is None and r.kind in {"purchase", "payment"}
                 and r.id not in reversed_ids and not r.deleted_at)
            for r, balance in pairs]


def detail(db, ctx, args):
    owner = credits.customer(db, args.persona_id)
    query = credits.history_statement(owner.id)
    if not args.historial:
        query = query.where(CreditMovement.account_seq > credits.current_boundary(db, owner.id))
    page = paginate(db, query.order_by(CreditMovement.account_seq.desc()), args.pagina, scalars=False)
    return dict(**pages(page), persona=account(db, owner), movimientos=movements(db, page.items))


def save(db, ctx, args):
    key = ctx.key(db, args)
    data = dict(name=args.nombre, entry_key=key, version=args.version,
                distinct_person="1" if args.es_otra_persona else "0")
    old = credits.customer(db, args.persona_id) if args.persona_id else None
    previous = db.scalar(select(CreditCustomer).where(CreditCustomer.entry_key == key))
    if previous and old:
        raise credits.CreditConflict("Ya usaste esa clave para dar de alta una persona.")
    data["alias"] = old.alias if old and "referencia" not in args.model_fields_set else args.referencia
    data["phone"] = old.phone if old and "celular" not in args.model_fields_set else args.celular
    if "limite" in args.model_fields_set:
        data["credit_limit"] = args.limite or ""
    if old:
        db.expire(old)
    try:
        row = credits.save_customer(db, data, args.persona_id)
    except credits.SimilarCustomers as error:
        return failure("duplicado", str(error), parecidas=[account(db, r) for r in error.candidates])
    return repeated(previous is not None, persona=account(db, row))


def result(db, row, existed):
    owner = credits.customer(db, row.customer_id)
    balance = credits.account_balance(db, owner.id)
    running = db.execute(credits.history_statement(owner.id).where(CreditMovement.id == row.id)).one_or_none()
    return repeated(existed, movimiento=movements(db, [running or (row, None)])[0],
                    saldo=money(balance), version=owner.version,
                    supera_limite=owner.credit_limit is not None and balance > owner.credit_limit)


def record(db, ctx, args):
    day = args.fecha or business_today().isoformat()
    key = ctx.key(db, args, fecha=day, version=None)
    previous = db.scalar(select(CreditMovement).where(CreditMovement.entry_key == key))
    settle = isinstance(args, Payment) and args.saldar
    amount = args.importe
    if settle:
        amount = abs(previous.delta) if previous else credits.account_balance(db, args.persona_id)
    if not previous:
        credits.customer(db, args.persona_id)
    kind = "settlement" if settle else "payment" if isinstance(args, Payment) else "purchase"
    row = credits.save_movement(db, dict(entry_key=key, customer_id=args.persona_id, version=args.version,
        kind=kind, amount=int(amount), entry_date=day, observation=args.detalle), ctx.author)
    return result(db, row, previous is not None)


def change(db, ctx, args):
    delete = not isinstance(args, Correction)
    if not delete and not args.model_fields_set.intersection({"importe", "fecha", "detalle"}):
        raise ValueError("Indicá qué dato querés corregir.")
    key = ctx.key(db, args, persona_version=None)
    previous = db.scalar(select(CreditMovementChange).where(CreditMovementChange.entry_key == key))
    data = dict(entry_key=key, version=args.persona_version, movement_version=args.version)
    if not delete:
        row = required(db, CreditMovement, args.movimiento_id, "Movimiento no encontrado.")
        data.update(amount=args.importe or int(abs(row.delta)), entry_date=args.fecha or row.entry_date,
                    observation=args.detalle if args.detalle is not None else row.observation)
    row = credits.change_movement(db, args.movimiento_id, data, delete=delete, actor=ctx.author)
    return result(db, row, previous is not None)


def message(db, ctx, args):
    data = credits.whatsapp_statement(db, args.persona_id, entire=args.historial)
    return dict(mensaje=data["message"], enlaces_whatsapp=data["whatsapp_links"])


OPERATIONS = {
    "buscar_fiado": (Search, search), "ver_fiado": (Detail, detail),
    "guardar_persona_fiado": (Person, save), "registrar_fiado": (Purchase, record),
    "registrar_pago_fiado": (Payment, record), "corregir_movimiento_fiado": (Correction, change),
    "eliminar_movimiento_fiado": (Delete, change), "mensaje_fiado": (Account, message),
}
