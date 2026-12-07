"""Cajones, turnos y movimientos de caja de Mostral POS."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0025_mostral_pos_cash"
down_revision = "0024_mostral_pos_access"
branch_labels = None
depends_on = None

TABLES = ("pos_cash_movements", "pos_cash_shift_stations", "pos_cash_shifts",
          "pos_operations", "pos_cash_registers")


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "pos_cash_registers",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
    )
    op.add_column("pos_stations", sa.Column("cash_register_id", sa.Uuid))
    op.create_foreign_key("fk_pos_stations_cash_register_id", "pos_stations", "pos_cash_registers",
                          ["cash_register_id"], ["id"])
    op.create_index("ix_pos_stations_cash_register_id", "pos_stations", ["cash_register_id"])
    op.create_table(
        "pos_operations",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("station_id", sa.Uuid, sa.ForeignKey("pos_stations.id"), nullable=False),
        sa.Column("operator_id", sa.Uuid, sa.ForeignKey("pos_operators.id"), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("command_hash", sa.String(64), nullable=False),
        sa.Column("receipt", JSONB, nullable=False),
    )
    op.create_table(
        "pos_cash_shifts",
        sa.Column("id", sa.Uuid, sa.ForeignKey("pos_operations.id"), primary_key=True),
        sa.Column("cash_register_id", sa.Uuid, sa.ForeignKey("pos_cash_registers.id"), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("business_date", sa.Date, nullable=False),
        sa.Column("opening_cash", sa.Numeric(18, 2), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("counted_cash", sa.Numeric(18, 2)),
        sa.CheckConstraint("opening_cash >= 0", name="ck_pos_cash_shifts_opening"),
        sa.CheckConstraint("(closed_at IS NULL AND counted_cash IS NULL) OR "
                           "(closed_at IS NOT NULL AND closed_at >= opened_at "
                           "AND counted_cash IS NOT NULL AND counted_cash >= 0)", name="ck_pos_cash_shifts_close"),
    )
    op.create_index("uq_pos_cash_shifts_open", "pos_cash_shifts", ["cash_register_id"], unique=True,
                    postgresql_where=sa.text("closed_at IS NULL"))
    op.create_table(
        "pos_cash_shift_stations",
        sa.Column("shift_id", sa.Uuid, sa.ForeignKey("pos_cash_shifts.id"), primary_key=True),
        sa.Column("station_id", sa.Uuid, sa.ForeignKey("pos_stations.id"), primary_key=True),
    )
    op.create_table(
        "pos_cash_movements",
        sa.Column("id", sa.Uuid, sa.ForeignKey("pos_operations.id"), primary_key=True),
        sa.Column("shift_id", sa.Uuid, sa.ForeignKey("pos_cash_shifts.id"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("expense_id", sa.Integer, sa.ForeignKey("business_entries.id"), unique=True),
        sa.CheckConstraint("kind IN ('deposit', 'withdrawal') AND amount > 0", name="ck_pos_cash_movements_amount"),
        sa.CheckConstraint("expense_id IS NULL OR kind = 'withdrawal'", name="ck_pos_cash_movements_expense"),
    )
    op.create_index("ix_pos_cash_movements_shift_id", "pos_cash_movements", ["shift_id"])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE pos_stations, " + ", ".join(TABLES) + " IN ACCESS EXCLUSIVE MODE")
    if any(op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {name})")) for name in TABLES):
        raise RuntimeError("La reversión descartaría registros de caja de Mostral POS.")
    op.drop_column("pos_stations", "cash_register_id")
    for name in TABLES:
        op.drop_table(name)
