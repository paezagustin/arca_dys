"""Historial privado de descargas de listas de proveedores."""
import sqlalchemy as sa
from alembic import op

revision = "0037_supplier_price_download"
down_revision = "0036_pos_catalog_status"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "supplier_price_downloads",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("supplier_id", sa.Integer, sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("batch_id", sa.Uuid, sa.ForeignKey("supplier_price_batches.id")),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("message", sa.String(150), nullable=False),
        sa.CheckConstraint(
            "state IN ('imported', 'unchanged', 'authentication_required', 'format_changed', "
            "'download_error', 'configuration_error')", name="ck_supplier_price_download_state",
        ),
    )
    op.create_index("ix_supplier_price_download_supplier", "supplier_price_downloads", ["supplier_id", "id"])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_price_downloads IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM supplier_price_downloads)")):
        raise RuntimeError("Hay intentos de descarga que se deben conservar")
    op.drop_table("supplier_price_downloads")
