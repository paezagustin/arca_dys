"""Último reporte de catálogo, ventas pendientes y etiquetas por puesto."""
import sqlalchemy as sa
from alembic import op

revision = "0036_pos_catalog_status"
down_revision = "0035_supplier_price_publish"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "pos_catalog_status",
        sa.Column("station_id", sa.Uuid, sa.ForeignKey("pos_stations.id"), primary_key=True),
        sa.Column("report_seq", sa.Integer, nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("catalog_revision", sa.String(64)),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
        sa.Column("pending_sales", sa.Integer, nullable=False),
        sa.Column("pending_labels", sa.Integer, nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("report_seq > 0 AND pending_sales >= 0 AND pending_labels >= 0",
                           name="ck_pos_catalog_status_counters"),
        sa.CheckConstraint("(catalog_revision IS NULL AND applied_at IS NULL) OR "
                           "(catalog_revision IS NOT NULL AND catalog_revision ~ '^[0-9a-f]{64}$' "
                           "AND applied_at IS NOT NULL AND applied_at <= observed_at)",
                           name="ck_pos_catalog_status_application"),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE pos_catalog_status IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM pos_catalog_status)")):
        raise RuntimeError("Hay confirmaciones de catálogo por puesto que se deben conservar")
    op.drop_table("pos_catalog_status")
