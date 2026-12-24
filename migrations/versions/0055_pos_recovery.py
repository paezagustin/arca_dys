"""Conciliaciones en turno abierto y cierres web por pérdida de un puesto."""
from alembic import op
import sqlalchemy as sa

revision = "0055_pos_recovery"
down_revision = "0054_credit_daily_sale"
branch_labels = None
depends_on = None

TABLE = "pos_cash_closures"


def upgrade():
    # Antes de esta revisión todas las conciliaciones eran posteriores al cierre.
    op.add_column("pos_late_sales", sa.Column("after_close", sa.Boolean, nullable=False, server_default=sa.true()))
    op.alter_column(TABLE, "operation_id", nullable=True)
    op.add_column(TABLE, sa.Column("admin_id", sa.Integer, sa.ForeignKey("users.id")))
    op.add_column(TABLE, sa.Column("lost_station_id", sa.Uuid, sa.ForeignKey("pos_stations.id")))
    op.add_column(TABLE, sa.Column("last_known_seq", sa.Integer))
    op.add_column(TABLE, sa.Column("reason", sa.String(200)))
    op.create_check_constraint("ck_pos_closure_source", TABLE,
            "(operation_id IS NOT NULL AND admin_id IS NULL AND lost_station_id IS NULL "
            "AND last_known_seq IS NULL AND reason IS NULL) OR "
            "(operation_id IS NULL AND admin_id IS NOT NULL AND lost_station_id IS NOT NULL "
            "AND last_known_seq IS NOT NULL AND last_known_seq >= 0 AND reason IS NOT NULL AND trim(reason) <> '')")


def downgrade():
    op.execute("LOCK TABLE pos_late_sales, pos_cash_closures IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT FROM pos_cash_closures WHERE admin_id IS NOT NULL) "
        "OR EXISTS (SELECT FROM pos_late_sales WHERE NOT after_close)"
    )):
        raise RuntimeError("Hay cierres excepcionales o conciliaciones que 0054 no puede representar.")
    op.drop_constraint("ck_pos_closure_source", TABLE, type_="check")
    for name in ("reason", "last_known_seq", "lost_station_id", "admin_id"):
        op.drop_column(TABLE, name)
    op.alter_column(TABLE, "operation_id", nullable=False)
    op.drop_column("pos_late_sales", "after_close")
