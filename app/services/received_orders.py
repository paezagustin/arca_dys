"""Precios de venta guardados por proveedor y número de pedido."""
from datetime import date
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.models.business import Supplier
from app.models.supplier_prices import (
    ReceivedOrder, ReceivedOrderLine, SupplierPriceBatch, SupplierPriceDownload, SupplierPricePart, SupplierPriceRow,
)
from app.services import supplier_costs
from app.services.dys_prices import MAX_PRICE
from app.services.listings import paginate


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


def save(db, *, supplier, batch, number, order_date, lines, actor_id):
    data = OrderInput(number=number, order_date=order_date, lines=lines)
    codes = {line.code for line in data.lines}
    products = {}
    for source in order_batches(db, batch):
        rows = db.scalars(select(SupplierPriceRow).where(
            SupplierPriceRow.batch_id == source.id, SupplierPriceRow.state == "candidate",
            SupplierPriceRow.code.in_(codes))).all()
        costs = supplier_costs.costs_for_rows(db, source, rows)
        for row in rows:
            codes.discard(row.code)
            cost = costs.get(row.code)
            if (cost and cost.usable(row, supplier_active=supplier.active)
                    and cost.chosen_supplier_id in (None, supplier.id)):
                products[row.code] = cost.product.id
        if not codes:
            break
    if batch.supplier_id != supplier.id or codes:
        raise ValueError("Revisá los códigos y la lista del proveedor.")

    # El upsert conserva la URL y serializa dos correcciones del mismo pedido.
    values = dict(order_date=data.order_date, batch_id=batch.id, saved_by=actor_id, saved_at=func.now())
    statement = insert(ReceivedOrder).values(id=uuid4(), supplier_id=supplier.id, number=data.number, **values)
    order_id = db.scalar(statement.on_conflict_do_update(
        index_elements=["supplier_id", "number"], set_=values).returning(ReceivedOrder.id))
    db.execute(delete(ReceivedOrderLine).where(ReceivedOrderLine.order_id == order_id))
    db.execute(insert(ReceivedOrderLine), [
        dict(order_id=order_id, position=i, product_id=products.get(line.code), **line.model_dump())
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


def detail(db, order_id, q):
    header = db.execute(_headers().where(ReceivedOrder.id == order_id)).one_or_none()
    line = ReceivedOrderLine
    statement = select(line.name, line.quantity, line.sale_unit, line.sale_price).where(line.order_id == order_id)
    if q:
        statement = statement.where(line.name.icontains(q, autoescape=True) | line.code.icontains(q, autoescape=True))
    return header, db.execute(statement.order_by(line.position)).all()
