from sqlalchemy import (
    CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, LargeBinary,
    Numeric, String, UniqueConstraint, Uuid,
)

from app.core.database import Base
from app.models.billing import utcnow


class SupplierPriceBatch(Base):
    __tablename__ = "supplier_price_batches"
    __table_args__ = (
        UniqueConstraint("supplier_id", "sha256", name="uq_supplier_price_batch_hash"),
        CheckConstraint("state IN ('validated', 'with_issues', 'rejected')", name="ck_supplier_price_batch_state"),
        CheckConstraint("encoding IN ('utf-8', 'cp1252')", name="ck_supplier_price_batch_encoding"),
    )

    id = Column(Uuid, primary_key=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    list_date = Column(Date, nullable=False)
    uploaded_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    origin = Column(String(150), nullable=False)
    filename = Column(String(200), nullable=False)
    sha256 = Column(String(64), nullable=False)
    encoding = Column(String(10))
    state = Column(String(12), nullable=False)
    row_count = Column(Integer, nullable=False)
    candidate_count = Column(Integer, nullable=False)
    error = Column(String(240))


class SupplierPriceOriginal(Base):
    __tablename__ = "supplier_price_originals"

    batch_id = Column(Uuid, ForeignKey("supplier_price_batches.id"), primary_key=True)
    content = Column(LargeBinary, nullable=False)


class SupplierPriceRow(Base):
    __tablename__ = "supplier_price_rows"
    __table_args__ = (
        CheckConstraint("state IN ('candidate', 'invalid', 'duplicate', 'conflict')", name="ck_supplier_price_row_state"),
        CheckConstraint("list_cost > 0", name="ck_supplier_price_row_cost"),
        CheckConstraint("state <> 'candidate' OR (code IS NOT NULL AND description IS NOT NULL AND list_cost IS NOT NULL)",
                        name="ck_supplier_price_row_candidate"),
    )

    batch_id = Column(Uuid, ForeignKey("supplier_price_batches.id"), primary_key=True)
    line_number = Column(Integer, primary_key=True)
    code = Column(String(120))
    description = Column(String(500))
    raw_price = Column(String(60))
    list_cost = Column(Numeric(18, 2))
    state = Column(String(10), nullable=False)
    error = Column(String(360))
