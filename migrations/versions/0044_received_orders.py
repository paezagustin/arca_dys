"""Pedidos recibidos con precios de venta."""
from alembic import op
import sqlalchemy as sa

revision = "0044_received_orders"
down_revision = "0043_expiries"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "supplier_orders_received",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("supplier_id", sa.Integer, sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("number", sa.String(40), nullable=False),
        sa.Column("order_date", sa.Date, nullable=False),
        sa.Column("batch_id", sa.Uuid, sa.ForeignKey("supplier_price_batches.id"), nullable=False),
        sa.Column("saved_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("supplier_id", "number"),
    )
    op.create_table(
        "supplier_order_received_lines",
        sa.Column("order_id", sa.Uuid, sa.ForeignKey("supplier_orders_received.id"), primary_key=True),
        sa.Column("position", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(120), nullable=False),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("quantity", sa.String(200), nullable=False),
        sa.Column("sale_unit", sa.String(60), nullable=False),
        sa.Column("sale_price", sa.BigInteger, nullable=False),
        sa.Column("product_id", sa.Integer, sa.ForeignKey("restock_products.id")),
        sa.CheckConstraint("sale_price > 0", name="ck_received_sale_price"),
    )


def downgrade():
    op.drop_table("supplier_order_received_lines")
    op.drop_table("supplier_orders_received")
