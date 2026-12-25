"""Órdenes de cobro QR atendido por puesto."""
from alembic import op
import sqlalchemy as sa

revision = "0060_mp_qr_orders"
down_revision = "0058_pos_recovery_imports"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mp_qr_orders",
        sa.Column("request_id", sa.Uuid, primary_key=True),
        sa.Column("station_id", sa.Uuid, sa.ForeignKey("pos_stations.id"), nullable=False),
        sa.Column("operator_id", sa.Uuid, sa.ForeignKey("pos_operators.id"), nullable=False),
        sa.Column("shift_id", sa.Uuid, sa.ForeignKey("pos_cash_shifts.id"), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("external_pos_id", sa.String(40), nullable=False),
        sa.Column("collector_id", sa.String(64), nullable=False),
        sa.Column("mp_order_id", sa.String(100), unique=True),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("reference", sa.String(50)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("message", sa.String(200)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_refresh", sa.DateTime(timezone=True)),
        sa.Column("refreshing_until", sa.DateTime(timezone=True)),
        sa.CheckConstraint("amount > 0", name="ck_mp_qr_amount"),
    )
    active = sa.text("state IN ('creating', 'waiting', 'verifying', 'review')")
    op.create_index("uq_mp_qr_station", "mp_qr_orders", ["station_id"], unique=True, postgresql_where=active)
    op.create_index("uq_mp_qr_pos", "mp_qr_orders", ["external_pos_id"], unique=True, postgresql_where=active)


def downgrade():
    op.drop_table("mp_qr_orders")
