"""Precios de venta guardados por proveedor y número de pedido."""
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
import re
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.models.business import Supplier
from app.models.restock import RestockProduct
from app.models.supplier_prices import (
    ReceivedOrder, ReceivedOrderLine, SupplierMarkupRevision, SupplierPriceBatch, SupplierPriceDownload,
    SupplierPriceOperation, SupplierPricePart, SupplierPricePublication, SupplierPriceRow,
)
from app.services import dys_prices, supplier_costs, supplier_markups, supplier_price_publication as publication
from app.services.dys_prices import MAX_PRICE
from app.services.listings import paginate
from app.services.restock import Conflict, matching
from app.services.restock_catalog import SOURCE
from app.services.supplier_price_review import rounded_price
from app.services.supplier_suggestions import pack_factor
from app.utils.text import normalized


def printable(value):
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError("Revisá los caracteres del texto.")
    return value.strip()


class Line(BaseModel, strict=True, extra="forbid"):
    code: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=500)
    quantity: str = Field(default="", max_length=200)
    sale_unit: str = Field(min_length=1, max_length=60)
    sale_price: int = Field(ge=1, le=MAX_PRICE)

    _clean = field_validator("code", "name", "quantity", "sale_unit", mode="before")(printable)


class OrderInput(BaseModel, extra="forbid"):
    replace_token: str = Field(default="", max_length=64)
    number: str = Field(min_length=1, max_length=40)
    order_date: date
    lines: list[Line] = Field(min_length=1, max_length=1000)

    _clean = field_validator("number", mode="before")(printable)


def order_batches(db, batch):
    # Una parte idéntica puede reutilizarse en varias descargas. No mezclar versiones.
    part = SupplierPricePart
    download = db.scalar(select(part.download_id).join(SupplierPriceDownload).where(
        part.batch_id == batch.id, SupplierPriceDownload.supplier_id == batch.supplier_id,
    ).order_by(part.download_id.desc()).limit(1))
    yield batch
    if download is not None:
        yield from db.scalars(select(SupplierPriceBatch).join(part).where(
            part.download_id == download, SupplierPriceBatch.supplier_id == batch.supplier_id,
            SupplierPriceBatch.id != batch.id,
        ).order_by(part.number)).unique()


def latest_markups(db, batch, costs):
    revision = SupplierMarkupRevision
    return dict(db.execute(select(revision.product_id, revision.markup_pct).where(
        revision.product_id.in_([cost.product.id for cost in costs.values()]),
        revision.valid_from <= batch.list_date,
    ).distinct(revision.product_id).order_by(
        revision.product_id, revision.valid_from.desc(), revision.id.desc())).all()) if costs else {}


def save(db, *, supplier, batch, number, order_date, lines, actor_id, replace_token=''):
    data = OrderInput(number=number, order_date=order_date, lines=lines)
    codes = {line.code for line in data.lines}
    products = {}
    prices = {}
    for source in order_batches(db, batch):
        rows = db.scalars(select(SupplierPriceRow).where(
            SupplierPriceRow.batch_id == source.id, SupplierPriceRow.state == "candidate",
            SupplierPriceRow.code.in_(codes))).all()
        costs = supplier_costs.costs_for_rows(db, source, rows)
        markups = latest_markups(db, source, costs)
        for row in rows:
            if row.code not in codes:
                continue
            codes.discard(row.code)
            prices[row.code] = (row, None, supplier_markups.DEFAULT_MARKUP)
            cost = costs.get(row.code)
            if (cost and cost.usable(row, supplier_active=supplier.active)
                    and cost.chosen_supplier_id in (None, supplier.id)):
                products[row.code] = cost.product.id
                prices[row.code] = (row, cost.revision, markups.get(cost.product.id, supplier_markups.DEFAULT_MARKUP))
        if not codes:
            break
    if batch.supplier_id != supplier.id or codes:
        raise ValueError("Revisá los códigos y la lista del proveedor.")

    # El upsert conserva la URL y serializa dos correcciones del mismo pedido.
    values = dict(order_date=data.order_date, batch_id=batch.id, saved_by=actor_id, saved_at=func.now())
    statement = insert(ReceivedOrder).values(id=uuid4(), supplier_id=supplier.id, number=data.number, **values)
    order_id = db.scalar(statement.on_conflict_do_update(
        index_elements=["supplier_id", "number"], set_=values).returning(ReceivedOrder.id))
    existing = db.scalars(select(ReceivedOrderLine).where(
        ReceivedOrderLine.order_id == order_id).order_by(ReceivedOrderLine.position)).all()
    if any(line.proposed for line in existing) or replace_token:
        token = sha256(b"".join(line.version.bytes for line in existing)).hexdigest()
        if token != replace_token:
            raise ConfirmReplacement(token)
    db.execute(delete(ReceivedOrderLine).where(ReceivedOrderLine.order_id == order_id))
    db.execute(insert(ReceivedOrderLine), [
        dict(order_id=order_id, position=i, product_id=products.get(line.code),
             name_key=normalized(line.name), price_unit=line.sale_unit, **list_terms(*prices[line.code], line.sale_unit), **line.model_dump())
        for i, line in enumerate(data.lines, 1)
    ])
    db.commit()
    return order_id


def _headers():
    return select(ReceivedOrder.id, Supplier.name.label("supplier"), ReceivedOrder.number,
                  ReceivedOrder.order_date).join_from(ReceivedOrder, Supplier)


def listing(db, page):
    statement = (_headers().add_columns(func.count(ReceivedOrderLine.position).label("products"))
                 .join(ReceivedOrderLine, ReceivedOrderLine.order_id == ReceivedOrder.id)
                 .group_by(ReceivedOrder.id, Supplier.name)
                 .order_by(ReceivedOrder.order_date.desc(), ReceivedOrder.saved_at.desc(), ReceivedOrder.id))
    return paginate(db, statement, page, scalars=False)


def gross_cost(terms):
    return terms.cost if terms.vat_included else terms.cost * (1 + terms.vat_pct / 100)


def detail(db, order_id, q):
    header = db.execute(_headers().where(ReceivedOrder.id == order_id)).one_or_none()
    line = ReceivedOrderLine
    statement = select(line, SupplierPriceOperation, SupplierPricePublication).outerjoin(
        SupplierPriceOperation, SupplierPriceOperation.operation_id == line.operation_id
    ).outerjoin(SupplierPricePublication, SupplierPricePublication.id == SupplierPriceOperation.publication_id).where(line.order_id == order_id)
    if q:
        statement = statement.where(line.name.icontains(q, autoescape=True) | line.code.icontains(q, autoescape=True))
    rows = []
    for row, operation, job in db.execute(statement.order_by(line.position)):
        row.unit_cost = row.cost and gross_cost(row) / row.factor
        row.status = ""
        if operation:
            attempt = publication.attempt(operation, job)
            if not job.finished_at:
                row.status = "Publicando"
            elif attempt.can_correct:
                row.status = "Rechazado · " + (job.last_error or attempt.label)
            else:
                row.status = "Publicado"
        rows.append(row)
    return header, rows


class ConfirmReplacement(ValueError):
    pass


def suggested_factor(description, unit, fallback):
    text = normalized(description)
    packs = re.search(r"\bbulto\s*x\s*(\d{1,5})\s*paq", text)
    grams = re.search(r"x\s*(\d{1,5})\s*g", text)
    if packs and int(packs[1]):
        amount = Decimal(packs[1])
        if unit == "kg" and grams and int(grams[1]):
            return amount * Decimal(grams[1]) / 1000
        return amount
    units = re.search(r"\bbulto\s*(\d{1,5})\s*u\s*x\s*\d", text)
    kilos = re.search(r"\bbulto\s*x\s*(\d{1,5})\s*kg", text)
    match = units or (kilos if unit == "kg" else None)
    return Decimal(match[1]) if match and int(match[1]) else fallback


def list_terms(row, terms, pct, unit):
    fallback = terms.conversion if terms else Decimal(pack_factor(row.description) or 1)
    factor = suggested_factor(row.description, unit, fallback)
    return dict(cost=row.list_cost, factor=max(Decimal(".001"), round(factor, 3)), markup=pct,
                vat_pct=terms.vat_pct if terms and terms.vat_pct else Decimal(21),
                vat_included=bool(terms and terms.vat_mode == "included"))


class Calculation(BaseModel, extra="forbid"):
    cost: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    factor: Decimal = Field(default=Decimal(1), gt=0, max_digits=12, decimal_places=3)
    markup: Decimal = Field(default=supplier_markups.DEFAULT_MARKUP, ge=0, max_digits=7, decimal_places=4)
    vat_included: bool = Field(default=False, strict=True)
    vat_pct: Decimal = Field(default=Decimal(21), ge=0, le=100, max_digits=7, decimal_places=4)
    sale_unit: str = Field(min_length=1, max_length=60)

    _clean = field_validator("sale_unit", mode="before")(printable)

    @field_validator("cost", "factor", "markup", "vat_pct", mode="before")
    @classmethod
    def decimal_input(cls, value):
        if isinstance(value, str):
            if not re.fullmatch(r"[0-9]{1,16}(?:[.,][0-9]{1,4})?", value):
                raise ValueError("Revisá el número.")
            return value.replace(",", ".")
        return value

    def price(self):
        with localcontext() as ctx:
            ctx.prec = 42
            result = rounded_price(supplier_markups.calculate(gross_cost(self) / self.factor, self.markup))
        if not 1 <= result <= MAX_PRICE:
            raise ValueError("El precio es demasiado alto. Revisá el costo y cuántos salen.")
        return int(result)


class ManualLine(Calculation):
    sale_unit: str = Field(default="unidad", min_length=1, max_length=60)
    code: str = Field(default="", max_length=120)
    name: str = Field(min_length=1, max_length=500)
    quantity: str = Field(min_length=1, max_length=20)

    _texts = field_validator("name", "code", "quantity", mode="before")(printable)

    @field_validator("quantity")
    @classmethod
    def positive(cls, value):
        if not re.fullmatch(r"\d{1,9}([.,]\d{1,3})?", value) or Decimal(value.replace(",", ".")) <= 0:
            raise ValueError("Revisá la cantidad.")
        return value


class ManualOrder(BaseModel, extra="forbid"):
    supplier_id: int = Field(gt=0, le=2147483647, strict=True)
    number: str = Field(default="", max_length=40)
    order_date: date
    lines: list[ManualLine] = Field(min_length=1, max_length=1000)

    _clean = field_validator("number", mode="before")(printable)


class Version(BaseModel, extra="forbid"):
    version: UUID


class Proposal(Calculation, Version):
    proposed: int | None = Field(default=None, ge=1, le=MAX_PRICE, strict=True)


def history(db, supplier_id, codes, names):
    line = ReceivedOrderLine
    rows = db.scalars(select(line).join(ReceivedOrder).where(
        ReceivedOrder.supplier_id == supplier_id,
        line.sale_price.is_not(None) | line.proposed.is_not(None),
        line.code.in_(codes - {""}) | line.name_key.in_(names) | line.name_key.is_(None),
    ).order_by(line.changed_at.desc(), ReceivedOrder.saved_at.desc(), line.position))
    by_code, by_name = {}, {}
    for row in rows:
        if row.code:
            by_code.setdefault(row.code, row)
        by_name.setdefault(row.name_key or normalized(row.name), row)
    return by_code, by_name


def manual(db, data, actor_id):
    supplier = db.get(Supplier, data.supplier_id, with_for_update=True)
    if not supplier or not supplier.active:
        raise ValueError("Elegí un proveedor activo.")
    by_code, by_name = history(db, supplier.id, {r.code for r in data.lines}, {normalized(r.name) for r in data.lines})
    key = db.scalar(insert(ReceivedOrder).values(
        id=uuid4(), supplier_id=supplier.id, number=data.number or None, order_date=data.order_date,
        saved_by=actor_id, saved_at=func.now()).on_conflict_do_nothing().returning(ReceivedOrder.id))
    if not key:
        raise Conflict("Ese proveedor ya tiene un pedido con ese número. Revisalo.")
    for position, item in enumerate(data.lines, 1):
        name = normalized(item.name)
        previous = by_code.get(item.code) or by_name.get(name)
        if previous:
            defaults = {k: getattr(previous, k) for k in ("factor", "markup", "sale_unit")
                        if k not in item.model_fields_set}
            item = item.model_copy(update=defaults)
        db.add(ReceivedOrderLine(order_id=key, position=position, name_key=name, proposed=item.price(),
                                 product_id=previous.product_id if previous else None, **item.model_dump()))
    db.commit()
    return key


def lock_order(db, key):
    if not db.get(ReceivedOrder, key, with_for_update=True):
        raise Conflict("No encontramos el pedido. Volvé a abrirlo.")


def checked_line(db, key, position, version):
    row = db.get(ReceivedOrderLine, (key, position), with_for_update=True)
    if not row or row.version != version:
        raise Conflict("Otra persona cambió este producto. Volvé a abrir el pedido.")
    return row


def propose(db, key, position, data):
    lock_order(db, key)
    row = checked_line(db, key, position, data.version)
    price = data.price()
    for field, value in data.model_dump(exclude={"version", "proposed"}).items():
        setattr(row, field, value)
    row.proposed = data.proposed or price
    row.version = uuid4()
    row.changed_at = func.now()
    db.commit()


def duplicate(db, key, position, data):
    lock_order(db, key)
    row = checked_line(db, key, position, data.version)
    last = db.scalar(select(func.max(ReceivedOrderLine.position)).where(ReceivedOrderLine.order_id == key))
    if last >= 1000:
        raise ValueError("El pedido ya tiene 1000 productos.")
    fields = ("code", "name", "quantity", "cost", "vat_included", "vat_pct", "factor", "markup", "sale_unit")
    db.add(ReceivedOrderLine(order_id=key, position=last + 1, name_key=normalized(row.name),
                             **{field: getattr(row, field) for field in fields}))
    row.version = uuid4()
    db.commit()
    return last + 1


class Review(Version):
    position: int = Field(ge=1, le=1000, strict=True)
    product_id: int | None = Field(default=None, gt=0, le=2147483647, strict=True)
    expected: int | None = Field(default=None, ge=0, le=MAX_PRICE, strict=True)
    revision: str = Field(default="", pattern="^[a-f0-9]{64}$")
    unit: str = Field(default="", max_length=20)


class Approval(BaseModel, extra="forbid"):
    lines: list[Review] = Field(min_length=1, max_length=25)


def find_products(db, q):
    product = RestockProduct
    return db.scalars(select(product).where(
        product.source == SOURCE, product.active, product.catalog_status == "active",
        *matching(product.search_text, q),
    ).order_by(product.name, product.id).limit(15))


def live_product(db, product_id, fetch):
    product = db.get(RestockProduct, product_id)
    if not product or product.source != SOURCE or not product.available or not fetch:
        raise ValueError("No pudimos leer la ficha de Dulce y Salado.")
    external = publication.external_id(product.external_id)
    detail = fetch(product.external_id)
    if (not detail or detail.external_id != product.external_id or not detail.active or not detail.sale_unit
            or (detail.category and not detail.category.active)):
        raise ValueError("Revisá la ficha y su unidad en Dulce y Salado.")
    state = dys_prices.require_client().product(external)
    if not state.active or state.product_id != external:
        raise ValueError("No pudimos verificar la ficha de Dulce y Salado.")
    return detail, state


def approve(db, key, data, actor_id, fetch):
    if len({item.position for item in data.lines}) != len(data.lines):
        raise Conflict("Elegí cada producto una sola vez.")
    operations = []
    seen = set()
    links = []
    lock_order(db, key)
    for item in data.lines:
        row = checked_line(db, key, item.position, item.version)
        if not row.proposed:
            raise Conflict("Este producto ya no tiene una propuesta.")
        if row.product_id and row.product_id != item.product_id:
            raise Conflict("Revisá la ficha vinculada.")
        if item.product_id:
            detail, state = live_product(db, item.product_id, fetch)
            publication.check_reviewed(state, str(item.expected), item.revision)
            if item.unit != detail.sale_unit:
                raise Conflict("Cambió la unidad de venta. Volvé a revisar.")
            if state.product_id in seen:
                raise Conflict("Hay dos productos con la misma ficha. Elegí uno solo.")
            seen.add(state.product_id)
            row.product_id = item.product_id
            operation_id = uuid4()
            links.append((row, operation_id))
            operations.append((None, operation_id, state, row.proposed))
        row.sale_price, row.proposed = row.proposed, None
        row.price_unit = row.sale_unit
        row.version = uuid4()
        row.changed_at = func.now()
    if operations:
        # La operación debe existir antes de guardar su clave en el renglón.
        publication.queue(db, operations, actor_id)
        db.flush()
        for row, operation_id in links:
            row.operation_id = operation_id
    db.commit()
