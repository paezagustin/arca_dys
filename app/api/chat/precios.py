"""Costos y pedidos recibidos. Solo la aprobación puede encolar una publicación."""
from collections import defaultdict
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import Field
from sqlalchemy import and_, or_, select

from app.models.restock import RestockProduct
from app.models.supplier_prices import ReceivedOrder, SupplierPriceRow
from app.services import received_orders as orders, restock, supplier_hub, supplier_price_review as review
from app.services.listings import paginate
from .common import DateText, Id, Input, Key, Page, Pesos, Text, Uuid, money, pages, repeated
from .faltantes import Quantity

Number = int | Decimal
Unit = Annotated[str, Field(min_length=1, max_length=60)]
Position = Annotated[int, Field(ge=1, le=1000)]


class Listing(Page):
    proveedor_id: Id = None


class Detail(Input):
    pedido_id: Uuid


class Terms(Input):
    factor: Number = Field(default=None, gt=0, lt=10**9)
    recargo_pct: Number = Field(default=None, ge=0, lt=1000)
    iva_incluido: bool = None
    iva_pct: Number = Field(default=None, ge=0, le=100)
    unidad_venta: Unit = None


class Line(Terms):
    nombre: str = Field(min_length=1, max_length=500)
    codigo: str = Field(default="", max_length=120)
    cantidad: Quantity
    costo: Number = Field(gt=0, lt=10**16)


class Manual(Input):
    proveedor_id: Id
    numero: str = Field(default="", max_length=40)
    fecha: DateText
    lineas: list[Line] = Field(min_length=1, max_length=100)
    clave: Key = None


class Proposal(Terms):
    posicion: Position
    version: Uuid
    costo: Number = Field(default=None, gt=0, lt=10**16)
    precio: Pesos = None


class Propose(Detail):
    lineas: list[Proposal] = Field(min_length=1, max_length=50)


class ApproveLine(Input):
    posicion: Position
    version: Uuid
    producto_id: Id = None
    precio_esperado: int = Field(default=None, ge=0, le=orders.MAX_PRICE)
    revision: str = Field(default=None, pattern="^[a-f0-9]{64}$")
    unidad: str = Field(default=None, min_length=1, max_length=20)


class Approval(Detail):
    lineas: list[ApproveLine] = Field(min_length=1, max_length=25)


class Search(Input):
    texto: Text


class Product(Input):
    producto_id: Id


def changes(db, ctx, args):
    summaries = list(supplier_hub.summaries(db, args.proveedor_id))
    if not args.proveedor_id:
        count = len(summaries)
        last = max(1, (count + 24) // 25)
        page = min(last, args.pagina)
        return dict(total=count, pagina=page, paginas=last, proveedores=[
            dict(proveedor_id=s.supplier.id, nombre=s.supplier.name, modo=s.mode,
                 ultima_lista=s.latest.list_date if s.latest else None, cambios=s.changes,
                 pedidos_pendientes=s.pending_orders) for s in summaries[(page-1)*25:page*25]])
    if not summaries:
        raise LookupError("Proveedor no encontrado.")
    summary = summaries[0]
    parts = {batch.id: batch for batch, count in summary.parts if count}
    queries = [and_(SupplierPriceRow.batch_id == batch.id,
               SupplierPriceRow.line_number.in_(review.changed_lines(db, batch))) for batch in parts.values()]
    if not queries:
        return dict(total=0, pagina=1, paginas=1, cambios=[])
    query = select(SupplierPriceRow).where(or_(*queries)).order_by(
        SupplierPriceRow.batch_id, SupplierPriceRow.line_number)
    page = paginate(db, query, args.pagina)
    groups = defaultdict(list)
    for row in page.items:
        groups[row.batch_id].append(row)
    result = []
    for key, rows in groups.items():
        for item in review.review_rows(db, parts[key], summary.supplier, rows):
            product = item.cost.product if item.cost else None
            result.append(dict(codigo=item.row.code, producto_id=product.id if product else None,
                               producto=product.name if product else item.row.description,
                               costo_anterior=money(item.previous), costo_nuevo=money(item.amount),
                               variacion_pct=money(item.variation), precio_sugerido=money(review.rounded_price(item.suggestion))))
    return dict(**pages(page), cambios=result)


def header(row):
    return dict(pedido_id=row.id, numero=row.number, fecha=row.order_date,
                proveedor_id=row.supplier_id, proveedor=row.supplier)


def listing(db, ctx, args):
    page = orders.listing(db, args.pagina, args.proveedor_id)
    return dict(**pages(page), pedidos=[dict(header(r), productos=r.products) for r in page.items])


def detail(db, ctx, args):
    order, rows = orders.detail(db, args.pedido_id, "")
    if not order:
        raise LookupError("Pedido no encontrado.")
    products = dict(db.execute(select(RestockProduct.id, RestockProduct.name).where(
        RestockProduct.id.in_({r.product_id for r in rows if r.product_id}))).all())
    return dict(pedido=header(order), renglones=[
        dict(posicion=r.position, version=r.version, codigo=r.code, nombre=r.name, cantidad=r.quantity,
             costo=money(r.cost), iva_pct=str(r.vat_pct), iva_incluido=r.vat_included, factor=str(r.factor),
             recargo_pct=str(r.markup), unidad_venta=r.sale_unit, precio_vigente=money(r.sale_price),
             propuesta=money(r.proposed), estado=r.status or ("Propuesto" if r.proposed else "Sin propuesta"),
             producto_id=r.product_id, producto=products.get(r.product_id)) for r in rows])


TERMS = dict(costo="cost", factor="factor", recargo_pct="markup", iva_incluido="vat_included",
             iva_pct="vat_pct", unidad_venta="sale_unit")


def terms(item):
    return {target: getattr(item, key) for key, target in TERMS.items() if key in item.model_fields_set}


def create(db, ctx, args):
    lines = [orders.ManualLine(name=r.nombre, code=r.codigo, quantity=str(r.cantidad), **terms(r)) for r in args.lineas]
    data = orders.ManualOrder(supplier_id=args.proveedor_id, number=args.numero, order_date=args.fecha, lines=lines)
    key = UUID(ctx.key(db, args))
    existing = db.get(ReceivedOrder, key)
    if existing:
        if (existing.supplier_id, existing.number, existing.order_date) != (data.supplier_id, data.number or None, data.order_date):
            raise restock.Conflict("Ya usaste esa clave para otro pedido.")
    else:
        orders.manual(db, data, ctx.actor, order_id=key)
    return repeated(existing is not None, pedido_id=key)


def propose(db, ctx, args):
    orders.lock_order(db, args.pedido_id)
    lines = []
    for item in args.lineas:
        row = orders.checked_line(db, args.pedido_id, item.posicion, item.version)
        values = {name: getattr(row, name) for name in TERMS.values()}
        values.update(terms(item))
        lines.append(orders.SheetLine(position=item.posicion, version=item.version, proposed=item.precio, **values))
    orders.proposals(db, args.pedido_id, lines)
    return dict(guardadas=len(lines), pedido_id=args.pedido_id)


def live(db, ctx, identifier):
    product, state = orders.live_product(db, identifier, ctx.state.restock_product_fetch)
    return dict(producto_id=identifier, nombre=product.name, presentacion=product.presentation,
                unidad=product.sale_unit, precio_esperado=money(state.price), revision=state.revision)


def search(db, ctx, args):
    return dict(productos=[live(db, ctx, row.id) for row in orders.find_products(db, args.texto)])


def product(db, ctx, args):
    return live(db, ctx, args.producto_id)


def approve(db, ctx, args):
    lines = []
    for item in args.lineas:
        if item.producto_id:
            if item.precio_esperado is None or not item.revision or not item.unidad:
                raise ValueError("Revisá el precio, la revisión y la unidad de la ficha antes de aprobar.")
            lines.append(orders.Review(position=item.posicion, version=item.version, product_id=item.producto_id,
                                       expected=item.precio_esperado, revision=item.revision, unit=item.unidad))
        else:
            if item.model_fields_set - {"posicion", "version"}:
                raise ValueError("Indicá el producto de la ficha que revisaste.")
            lines.append(orders.Review(position=item.posicion, version=item.version))
    orders.approve(db, args.pedido_id, orders.Approval(lines=lines), ctx.actor, ctx.state.restock_product_fetch)
    return dict(aprobadas=len(lines), encoladas=sum(bool(r.product_id) for r in lines), pedido_id=args.pedido_id)


OPERATIONS = {
    "cambios_de_costo": (Listing, changes), "listar_pedidos_recibidos": (Listing, listing),
    "ver_pedido_recibido": (Detail, detail), "cargar_pedido_recibido": (Manual, create),
    "proponer_precios_pedido": (Propose, propose), "aprobar_precios_pedido": (Approval, approve),
    "buscar_ficha_precio": (Search, search), "ver_ficha_precio": (Product, product),
}
