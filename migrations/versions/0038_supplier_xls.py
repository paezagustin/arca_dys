"""Evidencia BIFF8 y partes CSV de cada intento de descarga."""
import sqlalchemy as sa
from alembic import op

revision = "0038_supplier_xls"
down_revision = "0037_supplier_price_download"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "supplier_price_workbooks",
        sa.Column("sha256", sa.String(64), primary_key=True),
        sa.Column("content", sa.LargeBinary, nullable=False),
    )
    op.add_column("supplier_price_downloads", sa.Column("xls_sha256", sa.String(64),
                  sa.ForeignKey("supplier_price_workbooks.sha256")))
    op.add_column("supplier_price_downloads", sa.Column("xls_filename", sa.String(200)))
    op.add_column("supplier_price_downloads", sa.Column("list_date", sa.Date))
    op.create_table(
        "supplier_price_parts",
        sa.Column("download_id", sa.BigInteger, sa.ForeignKey("supplier_price_downloads.id"), primary_key=True),
        sa.Column("number", sa.Integer, primary_key=True),
        sa.Column("partial", sa.Boolean, nullable=False),
        sa.Column("batch_id", sa.Uuid, sa.ForeignKey("supplier_price_batches.id"), nullable=False),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_price_downloads, supplier_price_workbooks, "
               "supplier_price_parts IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT FROM supplier_price_workbooks) OR EXISTS (SELECT FROM supplier_price_parts)"
    )):
        raise RuntimeError("Hay listas parciales o evidencia XLS que se deben conservar")
    op.drop_table("supplier_price_parts")
    for field in ("xls_sha256", "xls_filename", "list_date"):
        op.drop_column("supplier_price_downloads", field)
    op.drop_table("supplier_price_workbooks")
