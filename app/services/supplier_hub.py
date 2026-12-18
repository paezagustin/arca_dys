"""Consultas administrativas de listas y pedidos por proveedor."""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.models.business import Supplier
from app.models.supplier_prices import (
    ReceivedOrder, ReceivedOrderLine, SupplierCostRevision, SupplierPriceBatch, SupplierPriceDownload, SupplierPriceRow,
    SupplierPriceSettings,
)
from app.services import received_orders, supplier_costs, supplier_price_review, supplier_settings
from app.services.listings import paginate
from app.services.supplier_price_download import SUCCESS


def _downloads(db, supplier_id=None):
    completed = aliased(SupplierPriceDownload)
    last_success = (select(completed.finished_at)
                    .where(completed.supplier_id == SupplierPriceDownload.supplier_id, completed.state.in_(SUCCESS))
                    .order_by(completed.id.desc()).limit(1).scalar_subquery())
    statement = (
        select(SupplierPriceDownload, Supplier, last_success)
        .join(Supplier, Supplier.id == SupplierPriceDownload.supplier_id)
        .distinct(SupplierPriceDownload.supplier_id)
        .order_by(SupplierPriceDownload.supplier_id, SupplierPriceDownload.id.desc())
    )
    if supplier_id is not None:
        statement = statement.where(Supplier.id == supplier_id)
    return db.execute(statement)


def _last_downloads(db):
    records = _downloads(db)
    for attempt, supplier, success in records:
        changed = 0
        batch_id = None
        if supplier.active and supplier_costs.is_be_natural(supplier):
            batch = db.scalar(select(SupplierPriceBatch).where(
                SupplierPriceBatch.supplier_id == supplier.id, SupplierPriceBatch.state != "rejected",
            ).order_by(SupplierPriceBatch.uploaded_at.desc(), SupplierPriceBatch.id.desc()).limit(1))
            if batch:
                batch_id = batch.id
                changed = len(supplier_price_review.changed_lines(db, batch))
        yield attempt, supplier.name, success, batch_id, changed


def preselected_supplier(db, value):
    value = (value or "").strip().lstrip("0")
    if not value or not value.isascii() or not value.isdecimal() or len(value) > 10 or int(value) > 2147483647:
        return None
    supplier = db.get(Supplier, int(value))
    return supplier if supplier and supplier.active else None


def update_mode(*, has_download, has_list):
    if has_download:
        return "automatica"
    return "subida_manual" if has_list else "solo_pedidos"


def inferred_mode(db, supplier_id):
    has_download, has_list = db.execute(select(
        select(SupplierPriceDownload.id).where(SupplierPriceDownload.supplier_id == supplier_id).exists(),
        select(SupplierPriceBatch.id).where(SupplierPriceBatch.supplier_id == supplier_id).exists(),
    )).one()
    return update_mode(has_download=has_download, has_list=has_list)


@dataclass
class Summary:
    supplier: Supplier
    update_mode: str
    schedule: str
    pending_orders: int
    attempt: SupplierPriceDownload | None
    success: datetime | None
    latest: SupplierPriceBatch | None
    parts: list[tuple[SupplierPriceBatch, int]]

    @property
    def mode(self):
        return supplier_settings.MODES[self.update_mode]

    @property
    def changes(self):
        return sum(count for _, count in self.parts)


def summaries(db, supplier_id=None):
    has_list = select(SupplierPriceBatch.id).where(SupplierPriceBatch.supplier_id == Supplier.id).exists()
    has_order = select(ReceivedOrder.id).where(ReceivedOrder.supplier_id == Supplier.id).exists()
    suppliers = (select(Supplier, has_list, SupplierPriceSettings)
                 .outerjoin(SupplierPriceSettings, SupplierPriceSettings.supplier_id == Supplier.id)
                 .order_by(Supplier.name, Supplier.id))
    orders = (select(ReceivedOrder.supplier_id, func.count(ReceivedOrder.id.distinct()))
              .join(ReceivedOrderLine, ReceivedOrderLine.order_id == ReceivedOrder.id)
              .where(ReceivedOrderLine.proposed.is_not(None)).group_by(ReceivedOrder.supplier_id))
    batches = (select(SupplierPriceBatch).where(SupplierPriceBatch.state != "rejected")
               .distinct(SupplierPriceBatch.supplier_id)
               .order_by(SupplierPriceBatch.supplier_id, SupplierPriceBatch.uploaded_at.desc(), SupplierPriceBatch.id.desc()))
    if supplier_id is None:
        suppliers = suppliers.where(Supplier.active, has_list | has_order)
    else:
        suppliers = suppliers.where(Supplier.id == supplier_id)
        orders = orders.where(ReceivedOrder.supplier_id == supplier_id)
        batches = batches.where(SupplierPriceBatch.supplier_id == supplier_id)

    pending = dict(db.execute(orders).all())
    latest = {batch.supplier_id: batch for batch in db.scalars(batches)}
    downloads = {attempt.supplier_id: (attempt, success) for attempt, _, success in _downloads(db, supplier_id)}
    for supplier, has_batch, settings in db.execute(suppliers):
        attempt, success = downloads.get(supplier.id, (None, None))
        batch = latest.get(supplier.id)
        parts = []
        if supplier.active and batch:
            parts = [(part, len(supplier_price_review.changed_lines(db, part)))
                     for part in received_orders.order_batches(db, batch) if part.state != "rejected"]
        mode = settings.update_mode if settings else update_mode(has_download=attempt is not None, has_list=has_batch)
        yield Summary(supplier, mode, settings.schedule if settings else "", pending.get(supplier.id, 0),
                      attempt, success, batch, parts)


def unlinked(db, batch):
    linked = select(SupplierCostRevision.id).where(
        SupplierCostRevision.supplier_id == batch.supplier_id,
        SupplierCostRevision.code == SupplierPriceRow.code,
        SupplierCostRevision.valid_from <= batch.list_date,
    ).exists()
    return db.scalar(select(func.count()).select_from(SupplierPriceRow).where(
        SupplierPriceRow.batch_id == batch.id,
        supplier_price_review.undecided_candidate(batch.supplier_id), ~linked,
    ))


def history(db, supplier_id, page):
    statement = (select(SupplierPriceBatch).where(SupplierPriceBatch.supplier_id == supplier_id)
                 .order_by(SupplierPriceBatch.uploaded_at.desc(), SupplierPriceBatch.id.desc()))
    return paginate(db, statement, page)
