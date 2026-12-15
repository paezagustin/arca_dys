"""Propuestas y pedidos manuales."""
from alembic import op
import sqlalchemy as sa

revision = "0045_order_prices"
down_revision = "0044_received_orders"
HEADER = "supplier_orders_received"
LINE = "supplier_order_received_lines"
OPERATIONS = "supplier_price_operations"


def upgrade():
    for field in ("number", "batch_id", "saved_by"):
        op.alter_column(HEADER, field, nullable=True)
    op.alter_column(OPERATIONS, "decision_id", nullable=True)
    op.alter_column(LINE, "sale_price", nullable=True)
    for column in (
        sa.Column("price_unit", sa.String(60)),
        sa.Column("cost", sa.Numeric(18, 2)),
        sa.Column("vat_included", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("vat_pct", sa.Numeric(7, 4), nullable=False, server_default="21"),
        sa.Column("factor", sa.Numeric(12, 3), nullable=False, server_default="1"),
        sa.Column("markup", sa.Numeric(7, 4), nullable=False, server_default="40"),
        sa.Column("proposed", sa.BigInteger),
        sa.Column("version", sa.Uuid, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column("operation_id", sa.Uuid, sa.ForeignKey("supplier_price_operations.operation_id")),
        sa.Column("name_key", sa.Text),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ):
        op.add_column(LINE, column)
    op.execute("UPDATE supplier_order_received_lines SET price_unit = sale_unit")


def downgrade():
    op.execute("DELETE FROM supplier_order_received_lines WHERE sale_price IS NULL OR order_id IN "
               "(SELECT id FROM supplier_orders_received WHERE batch_id IS NULL)")
    op.execute("DELETE FROM supplier_orders_received WHERE batch_id IS NULL")
    op.execute("UPDATE supplier_order_received_lines SET sale_unit = price_unit WHERE price_unit IS NOT NULL")
    for field in ("price_unit", "cost", "vat_included", "vat_pct", "factor", "markup", "proposed", "version",
                  "operation_id", "name_key", "changed_at"):
        op.drop_column(LINE, field)
    op.execute("WITH removed AS (DELETE FROM supplier_price_operations WHERE decision_id IS NULL "
               "RETURNING publication_id) DELETE FROM supplier_price_publications "
               "WHERE id IN (SELECT publication_id FROM removed) AND NOT EXISTS "
               "(SELECT 1 FROM supplier_price_operations WHERE publication_id = supplier_price_publications.id "
               "AND decision_id IS NOT NULL)")
    op.alter_column(OPERATIONS, "decision_id", nullable=False)
    op.alter_column(LINE, "sale_price", nullable=False)
    for field in ("number", "batch_id", "saved_by"):
        op.alter_column(HEADER, field, nullable=False)
