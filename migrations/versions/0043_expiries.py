"""Controles de vencimientos y su historial."""

from alembic import op
from sqlalchemy import (
    UUID,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

revision = "0043_expiries"
down_revision = "0042_supplier_drafts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "expiries",
        Column("id", Integer, primary_key=True),
        Column("request_key", UUID, unique=True, nullable=False),
        Column("product_id", Integer, ForeignKey("restock_products.id"), nullable=False),
        Column("expires_on", Date, nullable=False),
        Column("lot", String(100), nullable=False),
        Column("location", String(160), nullable=False),
        Column("quantity", Numeric(12, 3)),
        Column("unit", String(160), nullable=False),
        Column("notes", Text, nullable=False),
        Column("status", String(12), nullable=False),
        Column("version", Integer, nullable=False),
        Column("created_by", Integer, ForeignKey("users.id"), nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("closed_by", Integer, ForeignKey("users.id")),
        Column("closed_at", DateTime(timezone=True)),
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
    )
    op.create_index("ix_expiry_open", "expiries", ["expires_on", "id"], postgresql_where=text("status = 'open'"))
    op.create_index("ix_expiry_product", "expiries", ["product_id"])
    op.create_table(
        "expiry_events",
        Column("id", Integer, primary_key=True),
        Column("expiry_id", Integer, ForeignKey("expiries.id"), nullable=False),
        Column("action", String(12), nullable=False),
        Column("actor_id", Integer, ForeignKey("users.id"), nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("before", JSONB(none_as_null=True)),
        Column("after", JSONB, nullable=False),
    )
    op.create_index("ix_expiry_history", "expiry_events", ["expiry_id", "id"])


def downgrade():
    op.drop_table("expiry_events")
    op.drop_table("expiries")
