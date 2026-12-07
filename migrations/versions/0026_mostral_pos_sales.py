"""Ventas confirmadas con snapshot y efectivo neto de Mostral POS."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026_mostral_pos_sales"
down_revision = "0025_mostral_pos_cash"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "pos_sales",
        sa.Column("id", sa.Uuid, sa.ForeignKey("pos_operations.id"), primary_key=True),
        sa.Column("shift_id", sa.Uuid, nullable=False),
        sa.Column("station_id", sa.Uuid, nullable=False),
        sa.Column("station_sale_seq", sa.Integer, nullable=False),
        sa.Column("total", sa.Numeric(18, 2), nullable=False),
        sa.Column("cash_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                                "pos_cash_shift_stations.station_id"), name="fk_pos_sales_shift_station"),
        sa.UniqueConstraint("shift_id", "station_id", "station_sale_seq", name="uq_pos_sales_station_seq"),
        sa.CheckConstraint("station_sale_seq > 0", name="ck_pos_sales_sequence"),
        sa.CheckConstraint("total > 0 AND cash_amount BETWEEN 0 AND total", name="ck_pos_sales_amounts"),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE pos_sales IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM pos_sales)")):
        raise RuntimeError("La reversión descartaría ventas confirmadas de Mostral POS.")
    op.drop_table("pos_sales")
