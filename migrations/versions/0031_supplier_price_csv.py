"""Historial privado de listas CSV de proveedores y sus originales."""
import sqlalchemy as sa
from alembic import op

revision = "0031_supplier_price_csv"
down_revision = "0030_mostral_pos_corrections"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "supplier_price_batches",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("supplier_id", sa.Integer, sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("uploaded_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("list_date", sa.Date, nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("origin", sa.String(150), nullable=False),
        sa.Column("filename", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("encoding", sa.String(10)),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("row_count", sa.Integer, nullable=False),
        sa.Column("candidate_count", sa.Integer, nullable=False),
        sa.Column("error", sa.String(240)),
        sa.UniqueConstraint("supplier_id", "sha256", name="uq_supplier_price_batch_hash"),
        sa.CheckConstraint("state IN ('validated', 'with_issues', 'rejected')", name="ck_supplier_price_batch_state"),
        sa.CheckConstraint("encoding IN ('utf-8', 'cp1252')", name="ck_supplier_price_batch_encoding"),
    )
    op.create_index("ix_supplier_price_batches_uploaded_at", "supplier_price_batches", ["uploaded_at"])
    op.create_table(
        "supplier_price_originals",
        sa.Column("batch_id", sa.Uuid, sa.ForeignKey("supplier_price_batches.id"), primary_key=True),
        sa.Column("content", sa.LargeBinary, nullable=False),
    )
    op.create_table(
        "supplier_price_rows",
        sa.Column("batch_id", sa.Uuid, sa.ForeignKey("supplier_price_batches.id"), primary_key=True),
        sa.Column("line_number", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(120)),
        sa.Column("description", sa.String(500)),
        sa.Column("raw_price", sa.String(60)),
        sa.Column("list_cost", sa.Numeric(18, 2)),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("error", sa.String(360)),
        sa.CheckConstraint("state IN ('candidate', 'invalid', 'duplicate', 'conflict')", name="ck_supplier_price_row_state"),
        sa.CheckConstraint("list_cost > 0", name="ck_supplier_price_row_cost"),
        sa.CheckConstraint("state <> 'candidate' OR (code IS NOT NULL AND description IS NOT NULL AND list_cost IS NOT NULL)",
                           name="ck_supplier_price_row_candidate"),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_price_batches IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM supplier_price_batches)")):
        raise RuntimeError("Hay listas CSV de proveedores que se deben conservar")
    op.drop_table("supplier_price_rows")
    op.drop_table("supplier_price_originals")
    op.drop_table("supplier_price_batches")
