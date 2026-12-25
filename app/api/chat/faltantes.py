from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import Field
from sqlalchemy import select

from app.models.business import Supplier
from app.models.restock import RestockNeed, RestockProduct, SupplierOrder
from app.services import restock
from app.services.listings import business_today, paginate
from .common import Id, Input, Key, Page, Period, Text, failure, pages, repeated, required

Quantity = Annotated[int, Field(gt=0, lt=10**9)] | Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3)]
Note = Annotated[str, Field(max_length=1000)]
Unit = Annotated[str, Field(max_length=160)]


class Search(Input):
    texto: Text


class Item(Input):
    producto_id: Id
    cantidad: Quantity = None
    unidad: Unit = ""
    nota: Note = ""
    clave: Key = None


class Batch(Input):
    items: list[Item] = Field(min_length=1, max_length=20)


class Filters(Page, Period):
    texto: str = Field(default="", max_length=180)
    proveedor_id: Id = None


class Listing(Filters):
    estado: Literal["pendientes", "pedidos"] = "pendientes"
    sin_proveedor: bool = False


class Change(Input):
    faltante_id: Id
    version: Id
    cantidad: Quantity | None = None
    unidad: Unit = None
    nota: Note = None
    cancelar: bool = False


class NewProduct(Input):
    nombre: Text
    presentacion: Unit = ""
    descripcion: str = Field(default="", max_length=4000)
    codigo_barras: str = Field(default="", max_length=100)
    proveedor_ids: list[Id] = Field(default_factory=list, max_length=20)
    registrar_faltante: bool = True
    cantidad: Quantity = None
    unidad: Unit = ""
    nota: Note = ""
    permitir_duplicado: bool = False
    clave: Key = None


class Provider(Input):
    proveedor_id: Id


class Link(Provider):
    producto_ids: list[Id] = Field(min_length=1, max_length=50)


class Selection(Input):
    faltante_id: Id
    version: Id
    producto_version: Id
    cantidad: Quantity = None
    nota: Note = None


class Order(Provider):
    proveedor_version: Id
    items: list[Selection] = Field(min_length=1, max_length=100)
    notas: Note = ""
    clave: Key = None


class History(Filters):
    pedido_id: Id = None


def product(row):
    return dict(producto_id=row.id, nombre=row.name, presentacion=row.presentation,
                codigo_barras=row.barcode, proveedores=[
                    dict(proveedor_id=link.supplier_id, nombre=link.supplier.name, preferido=link.preferred)
                    for link in row.suppliers])


def search(db, ctx, args):
    ids = [r.id for r in restock.product_search(db, args.texto)]
    products = {r.id: r for r in db.scalars(select(RestockProduct).where(
        RestockProduct.id.in_(ids)).options(restock.association_options()))}
    pending = dict(db.execute(select(RestockNeed.product_id, RestockNeed.id).where(
        RestockNeed.product_id.in_(ids), RestockNeed.status == "pending")).all())
    return dict(productos=[dict(product(products[i]), pendiente=i in pending, faltante_id=pending.get(i))
                           for i in ids])


def purchase(row):
    return dict(cantidad=str(row.quantity) if row.quantity is not None else None, unidad=row.unit, nota=row.notes)


def need(row):
    return dict(product(row.product), **purchase(row), faltante_id=row.id, version=row.version,
                desde=row.created_at.astimezone(restock.LOCAL_ZONE).date(), estado=row.status)


def fields(args):
    return dict(quantity=args.cantidad or "", unit=args.unidad, notes=args.nota)


def register(db, ctx, args):
    # El mismo producto vuelve a faltar otro día: la repetición sin clave vale por el día.
    key = ctx.key(db, args, dia=business_today().isoformat())
    try:
        row = restock.register_need(db, args.producto_id, dict(fields(args), request_key=key))
    except restock.Conflict:
        row = db.scalar(select(RestockNeed).where(RestockNeed.request_key == key))
        if row is None:
            row = db.scalar(select(RestockNeed).where(RestockNeed.product_id == args.producto_id,
                                                     RestockNeed.status == "pending"))
        if row is None or row.product_id != args.producto_id:
            raise
        return repeated(True, faltante=need(row))
    db.flush()
    return repeated(False, faltante=need(row))


def order(row):
    return dict(pedido_id=row.id, proveedor_id=row.supplier_id, proveedor=row.supplier_name,
                fecha=row.created_at.astimezone(restock.LOCAL_ZONE).date(), notas=row.notes, version=row.version)


def listing(db, ctx, args):
    if args.sin_proveedor and args.proveedor_id:
        raise ValueError("Elegí un proveedor o filtrá los faltantes sin proveedor.")
    query = restock.need_statement(args.texto, "none" if args.sin_proveedor else args.proveedor_id,
        "ordered" if args.estado == "pedidos" else "pending", args.desde, args.hasta)
    page = paginate(db, query, args.pagina)
    orders = restock.need_orders(db, page.items)
    return dict(**pages(page), faltantes=[dict(need(r), pedido=order(orders[r.id]) if r.id in orders else None)
                                           for r in page.items])


def change(db, ctx, args):
    row = required(db, RestockNeed, args.faltante_id, "Faltante no encontrado.")
    data = dict(quantity=row.quantity or "", notes=row.notes, unit=row.unit, version=args.version)
    for field, target in (("cantidad", "quantity"), ("unidad", "unit"), ("nota", "notes")):
        if field in args.model_fields_set:
            data[target] = getattr(args, field) or ""
    if not args.cancelar and not args.model_fields_set.intersection({"cantidad", "nota", "unidad"}):
        raise ValueError("Indicá qué querés cambiar.")
    db.expire(row)
    restock.change_need(db, args.faltante_id, data, cancel=args.cancelar)
    return dict(faltante=need(row))


def create(db, ctx, args):
    key = ctx.key(db, args, proveedor_ids=sorted(set(args.proveedor_ids)))
    previous = db.scalar(select(RestockProduct.id).where(RestockProduct.request_key == key))
    data = dict(fields(args), request_key=key, name=args.nombre, presentation=args.presentacion,
                description=args.descripcion, barcode=args.codigo_barras, allow_duplicate="1" if args.permitir_duplicado else "0")
    try:
        row = restock.save_product(db, data, args.proveedor_ids, add_need=args.registrar_faltante)
    except restock.SimilarProducts as error:
        return failure("duplicado", str(error), parecidos=[product(r) for r in error.candidates])
    db.flush()
    db.expire(row, ["suppliers"])
    item = db.scalar(select(RestockNeed).where(RestockNeed.request_key == key))
    return repeated(previous is not None, producto=product(row), faltante=need(item) if item else None)


def link(db, ctx, args):
    return dict(asociados=restock.add_supplier_products(db, args.proveedor_id, args.producto_ids))


def prepare(db, ctx, args):
    supplier = required(db, Supplier, args.proveedor_id, "Proveedor no encontrado.")
    if not supplier.active:
        raise restock.Conflict("Este proveedor está archivado.")
    rows = restock.eligible_needs(db, supplier.id)
    message = restock.order_message(rows)
    phone = restock.whatsapp_destination(supplier.contact)
    return dict(proveedor=dict(proveedor_id=supplier.id, nombre=supplier.name, version=supplier.version),
                items=[dict(faltante_id=r.id, version=r.version, producto_version=r.product.version,
                            nombre=r.product.name, **purchase(r)) for r in rows], mensaje=message,
                enlace_whatsapp=f"https://wa.me/{phone}?text={quote(message, safe='')}" if phone and message else None)


def place(db, ctx, args):
    selections = []
    for item in args.items:
        row = required(db, RestockNeed, item.faltante_id, "Faltante no encontrado.")
        details = restock.purchase_fields(dict(quantity=item.cantidad or row.quantity or "",
                                               notes=row.notes if item.nota is None else item.nota))
        selections.append(restock.Selection(row.id, item.version, item.producto_version, details))
    key = ctx.key(db, args)
    existed = db.scalar(select(SupplierOrder.id).where(SupplierOrder.request_key == key))
    db.expire_all()
    row = restock.register_order(db, args.proveedor_id, dict(request_key=key, order_notes=args.notas,
                                 supplier_version=args.proveedor_version), selections)
    db.flush()
    return repeated(existed is not None, pedido=order(row))


def history(db, ctx, args):
    if args.pedido_id:
        row = required(db, SupplierOrder, args.pedido_id, "Pedido no encontrado.")
        return dict(pedido=order(row), renglones=[dict(purchase(line), faltante_id=line.need_id,
                    nombre=line.product_name, presentacion=line.presentation) for line in row.lines])
    query = restock.order_history(args.texto, args.proveedor_id, args.desde, args.hasta)
    page = paginate(db, query, args.pagina, scalars=False)
    return dict(**pages(page), pedidos=[dict(order(row), renglones=count) for row, count in page.items])


OPERATIONS = {
    "buscar_producto_faltante": (Search, search), "registrar_faltantes": (Batch, register),
    "listar_faltantes": (Listing, listing), "cambiar_faltante": (Change, change),
    "crear_producto_faltante": (NewProduct, create), "asociar_productos_proveedor": (Link, link),
    "preparar_pedido_proveedor": (Provider, prepare), "registrar_pedido_proveedor": (Order, place),
    "historial_pedidos_proveedor": (History, history),
}
