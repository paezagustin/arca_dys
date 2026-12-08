"""Confirmaciones por puesto, arqueos y conciliación de ventas tardías."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0028_mostral_pos_close"
down_revision = "0027_mostral_pos_credits"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "pos_cash_checkpoints",
        sa.Column("id", sa.Uuid, sa.ForeignKey("pos_operations.id"), primary_key=True),
        sa.Column("shift_id", sa.Uuid, nullable=False),
        sa.Column("station_id", sa.Uuid, nullable=False),
        sa.Column("last_sale_seq", sa.Integer, nullable=False),
        sa.Column("pending_operations", sa.Integer, nullable=False),
        sa.Column("invalidated_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                                "pos_cash_shift_stations.station_id"), name="fk_pos_cash_checkpoint_station"),
        sa.CheckConstraint("last_sale_seq >= 0 AND pending_operations >= 0", name="ck_pos_cash_checkpoint_sequence"),
    )
    op.create_index("ix_pos_cash_checkpoints_shift_id", "pos_cash_checkpoints", ["shift_id"])
    op.create_index("uq_pos_cash_checkpoint_current", "pos_cash_checkpoints", ["shift_id", "station_id"],
                    unique=True, postgresql_where=sa.text("invalidated_at IS NULL"))
    op.create_table(
        "pos_cash_closures",
        sa.Column("shift_id", sa.Uuid, sa.ForeignKey("pos_cash_shifts.id"), primary_key=True),
        sa.Column("operation_id", sa.Uuid, sa.ForeignKey("pos_operations.id"), nullable=False, unique=True),
        sa.Column("expected_cash", sa.Numeric, nullable=False),
    )
    op.create_table(
        "pos_late_sales",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("shift_id", sa.Uuid, nullable=False),
        sa.Column("station_id", sa.Uuid, nullable=False),
        sa.Column("operator_id", sa.Uuid, sa.ForeignKey("pos_operators.id"), nullable=False),
        sa.Column("command_hash", sa.String(64), nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("resolution_note", sa.String(200)),
        sa.ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                                "pos_cash_shift_stations.station_id"), name="fk_pos_late_sale_station"),
        sa.CheckConstraint("(resolved_at IS NULL AND resolved_by IS NULL AND resolution_note IS NULL) OR "
                           "(resolved_at IS NOT NULL AND resolved_by IS NOT NULL AND resolution_note IS NOT NULL)",
                           name="ck_pos_late_sale_resolution"),
    )
    op.create_index("ix_pos_late_sales_shift_id", "pos_late_sales", ["shift_id"])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE pos_cash_checkpoints, pos_cash_closures, pos_late_sales IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT FROM pos_cash_checkpoints)
            OR EXISTS (SELECT FROM pos_cash_closures)
            OR EXISTS (SELECT FROM pos_late_sales)
    """)):
        raise RuntimeError("La reversión descartaría confirmaciones, arqueos o ventas tardías de Mostral POS.")
    op.drop_table("pos_late_sales")
    op.drop_table("pos_cash_closures")
    op.drop_table("pos_cash_checkpoints")
