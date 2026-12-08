"""Equivalencias vigentes y términos de costo de listas de proveedores."""
import sqlalchemy as sa
from alembic import op

revision = "0032_supplier_cost_revisions"
down_revision = "0031_supplier_price_csv"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("restock_products", sa.Column("catalog_sale_unit", sa.String(20)))
    op.create_table(
        "supplier_cost_revisions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("supplier_id", sa.Integer, sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("code", sa.String(120), nullable=False),
        sa.Column("valid_from", sa.Date, nullable=False),
        sa.Column("product_id", sa.Integer, sa.ForeignKey("restock_products.id"), nullable=False),
        sa.Column("sale_unit", sa.String(20), nullable=False),
        sa.Column("conversion", sa.Numeric(15, 6), nullable=False),
        sa.Column("discount_pct", sa.Numeric(7, 4), nullable=False),
        sa.Column("vat_mode", sa.String(10), nullable=False),
        sa.Column("vat_pct", sa.Numeric(7, 4), nullable=False),
        sa.Column("vat_recoverable", sa.Boolean, nullable=False),
        sa.Column("freight", sa.Numeric(18, 2), nullable=False),
        sa.Column("batch_id", sa.Uuid, nullable=False),
        sa.Column("line_number", sa.Integer, nullable=False),
        sa.Column("approved_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("supplier_id", "code", "valid_from", name="uq_supplier_cost_revision_date"),
        sa.ForeignKeyConstraint(
            ("batch_id", "line_number"), ("supplier_price_rows.batch_id", "supplier_price_rows.line_number"),
            name="fk_supplier_cost_revision_row",
        ),
        sa.CheckConstraint("conversion > 0", name="ck_supplier_cost_conversion"),
        sa.CheckConstraint("discount_pct >= 0 AND discount_pct < 100 AND freight >= 0", name="ck_supplier_cost_adjustments"),
        sa.CheckConstraint(
            "(vat_mode = 'none' AND vat_pct = 0 AND vat_recoverable = false) OR "
            "(vat_mode IN ('added', 'included') AND vat_pct > 0 AND vat_pct <= 100)",
            name="ck_supplier_cost_vat",
        ),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_cost_revisions IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM supplier_cost_revisions)")):
        raise RuntimeError("Hay equivalencias aprobadas que se deben conservar")
    op.drop_table("supplier_cost_revisions")
    op.drop_column("restock_products", "catalog_sale_unit")
