"""Intenciones de alta de productos en DYS."""
import sqlalchemy as sa
from alembic import op

revision = "0042_supplier_drafts"
down_revision = "0041_manufacturer_code"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "supplier_drafts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("factor", sa.Numeric(15, 6), nullable=False),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("dys_id", sa.BigInteger()),
        sa.ForeignKeyConstraint(["batch_id", "line_number"],
                                ["supplier_price_rows.batch_id", "supplier_price_rows.line_number"]),
        sa.UniqueConstraint("batch_id", "line_number", name="uq_supplier_draft_row"),
        sa.CheckConstraint("state IN ('pending','created','existing','conflict')", name="ck_supplier_draft_state"),
    )


def downgrade():
    op.drop_table("supplier_drafts")
