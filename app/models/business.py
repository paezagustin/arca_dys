"""Registro de gestión independiente de cobros y documentos fiscales."""
from sqlalchemy import Uuid, UniqueConstraint, Column, Integer, String, Text, Boolean, Date, DateTime, Numeric, JSON, ForeignKey, Index, CheckConstraint, text
from app.core.database import Base
from app.models.billing import utcnow


class Supplier(Base):
    __tablename__ = "suppliers"
    id = Column(Integer, primary_key=True)
    name = Column(String(150), nullable=False)
    name_key = Column(String(150), nullable=False, unique=True)
    contact = Column(String(200), nullable=False, default="")
    notes = Column(Text, nullable=False, default="")
    cbu = Column(String(22))
    alias = Column(String(20))
    active = Column(Boolean, nullable=False, default=True)
    version = Column(Integer, nullable=False, default=1)


class BusinessEntry(Base):
    __tablename__ = "business_entries"
    __table_args__ = (
        CheckConstraint("kind IN ('sale','expense')", name="ck_business_kind"),
        CheckConstraint("amount >= 0 AND (kind = 'sale' OR amount > 0)", name="ck_business_amount"),
        CheckConstraint("expense_type IS NULL OR (kind='expense' AND expense_type IN ('white','black'))", name="ck_business_expense_type"),
        CheckConstraint("supplier_id IS NULL OR kind = 'expense'", name="ck_business_supplier"),
        CheckConstraint("(cash_amount IS NULL AND mp_amount IS NULL AND credit_amount IS NULL) OR (kind='sale' AND cash_amount IS NOT NULL AND mp_amount IS NOT NULL AND cash_amount>=0 AND mp_amount>=0 AND coalesce(credit_amount,0)>=0 AND amount=cash_amount+mp_amount+coalesce(credit_amount,0))", name="ck_business_sale_breakdown"),
        UniqueConstraint("pos_operation_id", name="uq_business_pos_operation"),
        Index("ix_business_date", "entry_date", "id"),
        Index("ix_business_kind_date", "kind", "active", "entry_date"),
        Index("ix_business_supplier_date", "supplier_id", "entry_date"),
        Index("uq_business_daily_sale", "entry_date", unique=True,
              postgresql_where=text("kind = 'sale' AND active")),
    )
    id = Column(Integer, primary_key=True)
    entry_key = Column(String(100), nullable=False, unique=True)
    created_by = Column(ForeignKey("users.id"))
    kind = Column(String(10), nullable=False)
    entry_date = Column(Date, nullable=False)
    amount = Column(Numeric(18, 2), nullable=False)
    cash_amount = Column(Numeric(18, 2))
    mp_amount = Column(Numeric(18, 2))
    credit_amount = Column(Numeric(18, 2))
    payment_method = Column(String(20))
    receipt_number = Column(String(80))
    pos_operation_id = Column(Uuid, ForeignKey("pos_operations.id"))
    pos_shift_id = Column(Uuid, ForeignKey("pos_cash_shifts.id"), index=True)
    expense_type = Column(String(10))
    supplier_id = Column(Integer, ForeignKey("suppliers.id"))
    description = Column(Text, nullable=False, default="")
    origin = Column(String(20), nullable=False, default="manual")
    active = Column(Boolean, nullable=False, default=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class MoneyMigrationAudit(Base):
    __tablename__ = "money_migration_audit"
    table_name = Column(String(40), primary_key=True)
    record_id = Column(Integer, primary_key=True)
    original_text = Column(String(100))
    converted = Column(Numeric(18, 2))
