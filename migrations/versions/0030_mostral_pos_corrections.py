"""Anulaciones, devoluciones y compensaciones trazables de Mostral."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0030_mostral_pos_corrections"
down_revision = "0029_mostral_pos_billing"
branch_labels = None
depends_on = None

ORIGINAL_ORIGIN = "pos_operation_id IS NULL OR (kind IN ('purchase', 'payment') AND deleted_at IS NULL)"
ORIGINAL_KIND = (
    "(kind IN ('purchase','opening') AND delta > 0 AND reversal_of IS NULL) OR "
    "(kind = 'payment' AND delta < 0 AND reversal_of IS NULL) OR "
    "(kind = 'reversal' AND reversal_of IS NOT NULL AND reversal_of <> id)"
)


def _replace_credit_constraints(origin, kind):
    for name, expression in [("ck_credit_movement_pos_origin", origin), ("ck_credit_movement_kind", kind)]:
        op.drop_constraint(name, "credit_movements", type_="check")
        op.create_check_constraint(name, "credit_movements", expression)


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    _replace_credit_constraints(
        "pos_operation_id IS NULL OR (kind IN ('purchase', 'payment', 'pos_return') AND deleted_at IS NULL)",
        ORIGINAL_KIND + " OR (kind = 'pos_return' AND delta < 0 AND reversal_of IS NULL AND pos_operation_id IS NOT NULL)",
    )
    op.create_table(
        "pos_sale_corrections",
        sa.Column("id", sa.Uuid, sa.ForeignKey("pos_operations.id"), primary_key=True),
        sa.Column("sale_id", sa.Uuid, sa.ForeignKey("pos_sales.id"), nullable=False),
        sa.Column("shift_id", sa.Uuid, nullable=False),
        sa.Column("station_id", sa.Uuid, nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        *[sa.Column(name, sa.Numeric(18, 2), nullable=False)
          for name in ("amount", "cash_refund", "mp_refund", "debt_reduction")],
        sa.Column("fiscal_request_id", sa.String(36), sa.ForeignKey("billing_requests.id")),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                                "pos_cash_shift_stations.station_id"), name="fk_pos_sale_correction_shift_station"),
        sa.CheckConstraint("kind IN ('void', 'return') AND cash_refund >= 0 AND mp_refund >= 0 "
                           "AND debt_reduction >= 0 AND amount = cash_refund + mp_refund + debt_reduction",
                           name="ck_pos_sale_correction_amounts"),
    )
    op.create_index("ix_pos_sale_corrections_sale_id", "pos_sale_corrections", ["sale_id"])
    op.create_index("ix_pos_sale_corrections_shift_id", "pos_sale_corrections", ["shift_id"])
    op.create_table(
        "pos_sale_credit_refunds",
        sa.Column("correction_id", sa.Uuid, sa.ForeignKey("pos_sale_corrections.id"), primary_key=True),
        sa.Column("credit_payment_id", sa.Uuid, sa.ForeignKey("pos_credit_payments.id"), primary_key=True),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.CheckConstraint("amount > 0 AND amount = trunc(amount)", name="ck_pos_sale_credit_refund_amount"),
    )
    op.create_index("ix_pos_sale_credit_refunds_credit_payment_id", "pos_sale_credit_refunds", ["credit_payment_id"])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE credit_movements, pos_sale_corrections, pos_sale_credit_refunds IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT FROM pos_sale_corrections)
            OR EXISTS (SELECT FROM pos_sale_credit_refunds)
            OR EXISTS (SELECT FROM credit_movements WHERE kind = 'pos_return')
    """)):
        raise RuntimeError("La reversión descartaría correcciones confirmadas de Mostral.")
    op.drop_table("pos_sale_credit_refunds")
    op.drop_table("pos_sale_corrections")
    _replace_credit_constraints(ORIGINAL_ORIGIN, ORIGINAL_KIND)
