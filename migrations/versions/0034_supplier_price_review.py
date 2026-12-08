"""Decisiones de revisión de precios por fila de un CSV privado."""
import sqlalchemy as sa
from alembic import op

revision = "0034_supplier_price_review"
down_revision = "0033_supplier_markup"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "supplier_price_decisions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("batch_id", sa.Uuid, nullable=False),
        sa.Column("line_number", sa.Integer, nullable=False),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("list_date", sa.Date, nullable=False),
        sa.Column("product_id", sa.Integer, sa.ForeignKey("restock_products.id")),
        sa.Column("cost_revision_id", sa.Integer, sa.ForeignKey("supplier_cost_revisions.id")),
        sa.Column("effective_cost", sa.Numeric),
        sa.Column("expected_price", sa.Numeric(12, 0)),
        sa.Column("approved_price", sa.Numeric(12, 0)),
        sa.Column("reason", sa.String(300)),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("decided_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("batch_id", "line_number", name="uq_supplier_price_decision_row"),
        sa.ForeignKeyConstraint(
            ("batch_id", "line_number"), ("supplier_price_rows.batch_id", "supplier_price_rows.line_number"),
            name="fk_supplier_price_decision_row",
        ),
        sa.CheckConstraint(
            "(state = 'approved' AND product_id IS NOT NULL AND cost_revision_id IS NOT NULL "
            "AND effective_cost > 0 AND effective_cost IS NOT NULL AND expected_price IS NOT NULL "
            "AND expected_price >= 0 AND approved_price > 0 AND approved_price IS NOT NULL AND reason IS NULL) "
            "OR (state = 'discarded' AND effective_cost IS NULL AND expected_price IS NULL "
            "AND approved_price IS NULL AND reason IS NOT NULL AND length(trim(reason)) > 0)",
            name="ck_supplier_price_decision_state",
        ),
    )
    op.create_index("ix_supplier_price_decision_product_date", "supplier_price_decisions", ["product_id", "list_date"])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_price_decisions IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM supplier_price_decisions)")):
        raise RuntimeError("Hay decisiones de precios que se deben conservar")
    op.drop_table("supplier_price_decisions")
