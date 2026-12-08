"""Recargos recordados por presentación con origen y vigencia."""
import sqlalchemy as sa
from alembic import op

revision = "0033_supplier_markup"
down_revision = "0032_supplier_cost_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "supplier_markup_revisions",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("product_id", sa.Integer, sa.ForeignKey("restock_products.id"), nullable=False),
        sa.Column("cost_revision_id", sa.Integer, sa.ForeignKey("supplier_cost_revisions.id"), nullable=False),
        sa.Column("batch_id", sa.Uuid, nullable=False),
        sa.Column("line_number", sa.Integer, nullable=False),
        sa.Column("markup_pct", sa.Numeric(7, 4), nullable=False),
        sa.Column("previous_pct", sa.Numeric(7, 4), nullable=False),
        sa.Column("valid_from", sa.Date, nullable=False),
        sa.Column("approved_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ("batch_id", "line_number"), ("supplier_price_rows.batch_id", "supplier_price_rows.line_number"),
            name="fk_supplier_markup_revision_row",
        ),
        sa.CheckConstraint("markup_pct >= 0 AND previous_pct >= 0 AND markup_pct <> previous_pct",
                           name="ck_supplier_markup_change"),
    )
    op.create_index("ix_supplier_markup_product_date", "supplier_markup_revisions", ["product_id", "valid_from", "id"])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_markup_revisions IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM supplier_markup_revisions)")):
        raise RuntimeError("Hay cambios de recargo aprobados que se deben conservar")
    op.drop_table("supplier_markup_revisions")
