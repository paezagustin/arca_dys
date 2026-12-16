from sqlalchemy import (
    UUID,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.models.billing import utcnow


class Expiry(Base):
    __tablename__ = "expiries"
    __table_args__ = (
        CheckConstraint("status IN ('open','sold','removed','discarded')", name="ck_expiry_status"),
        CheckConstraint(
            "(status = 'open' AND closed_by IS NULL AND closed_at IS NULL) OR "
            "(status <> 'open' AND closed_by IS NOT NULL AND closed_at IS NOT NULL)",
            name="ck_expiry_close",
        ),
        CheckConstraint(
            "(quantity IS NULL AND unit = '') OR (quantity IS NOT NULL AND quantity > 0 AND unit <> '')",
            name="ck_expiry_quantity",
        ),
        CheckConstraint("notice_days BETWEEN 1 AND 365", name="ck_expiry_notice_days"),
        Index("ix_expiry_open", "expires_on", "id", postgresql_where=text("status = 'open'")),
        Index("ix_expiry_product", "product_id"),
    )

    id = Column(Integer, primary_key=True)
    request_key = Column(UUID, unique=True, nullable=False)
    product_id = Column(ForeignKey("restock_products.id"), nullable=False)
    expires_on = Column(Date, nullable=False)
    notice_days = Column(Integer)
    lot = Column(String(100), nullable=False)
    location = Column(String(160), nullable=False)
    quantity = Column(Numeric(12, 3))
    unit = Column(String(160), nullable=False)
    notes = Column(Text, nullable=False)
    status = Column(String(12), nullable=False, default="open")
    version = Column(Integer, nullable=False, default=1)
    created_by = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    closed_by = Column(ForeignKey("users.id"))
    closed_at = Column(DateTime(timezone=True))
    product = relationship("RestockProduct")


class ExpiryEvent(Base):
    __tablename__ = "expiry_events"
    __table_args__ = (Index("ix_expiry_history", "expiry_id", "id"),)

    id = Column(Integer, primary_key=True)
    expiry_id = Column(ForeignKey("expiries.id"), nullable=False)
    action = Column(String(12), nullable=False)
    actor_id = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    before = Column(JSONB(none_as_null=True))
    after = Column(JSONB, nullable=False)


class ExpiryEntry(Base):
    __tablename__ = "expiry_entries"
    __table_args__ = (
        CheckConstraint(
            "(action = 'date' AND expiry_id IS NOT NULL) OR "
            "(action IN ('missing', 'exempt') AND expiry_id IS NULL)", name="ck_expiry_entry_action"
        ),
        Index("ix_expiry_entry_order", "order_id", "saved_at", "position"),
    )

    id = Column(Integer, primary_key=True)
    request_key = Column(UUID, unique=True, nullable=False)
    order_id = Column(UUID, ForeignKey("supplier_orders_received.id"), nullable=False)
    saved_at = Column(DateTime(timezone=True), nullable=False)
    position = Column(Integer, nullable=False)
    product_id = Column(ForeignKey("restock_products.id"), nullable=False)
    actor_id = Column(ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    action = Column(String(12), nullable=False)
    expiry_id = Column(ForeignKey("expiries.id"), unique=True)
    expiry = relationship("Expiry")


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    __table_args__ = (CheckConstraint("days IN (30,15,7)"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    endpoint = Column(Text, unique=True, nullable=False)
    p256dh = Column(Text, nullable=False)
    auth = Column(Text, nullable=False)
    label = Column(String(80), nullable=False)
    days = Column(Integer, nullable=False, server_default="30")
    notified = Column(JSONB, nullable=False, server_default="[]")
    last_sent_on = Column(Date)
    failures = Column(Integer, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
