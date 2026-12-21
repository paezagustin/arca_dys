"""Fiado en la venta del día y cobros de MP aplicados a Fiados."""
import sqlalchemy as sa
from alembic import op

revision = "0054_credit_daily_sale"
down_revision = "0053_offline_credit"
branch_labels = None
depends_on = None

BREAKDOWN = "ck_business_sale_breakdown"
BEFORE = ("(cash_amount IS NULL AND mp_amount IS NULL) OR (kind='sale' AND cash_amount IS NOT NULL "
          "AND mp_amount IS NOT NULL AND cash_amount>=0 AND mp_amount>=0 AND amount=cash_amount+mp_amount)")
AFTER = ("(cash_amount IS NULL AND mp_amount IS NULL AND credit_amount IS NULL) OR (kind='sale' "
         "AND cash_amount IS NOT NULL AND mp_amount IS NOT NULL AND cash_amount>=0 AND mp_amount>=0 "
         "AND coalesce(credit_amount,0)>=0 AND amount=cash_amount+mp_amount+coalesce(credit_amount,0))")


def upgrade():
    op.add_column("business_entries", sa.Column("credit_amount", sa.Numeric(18, 2)))
    op.drop_constraint(BREAKDOWN, "business_entries", type_="check")
    op.create_check_constraint(BREAKDOWN, "business_entries", AFTER)
    op.create_table("pos_credit_mp_payments",
        sa.Column("payment_id", sa.Integer(), sa.ForeignKey("payments.id"), primary_key=True),
        sa.Column("credit_payment_id", sa.Uuid(), sa.ForeignKey("pos_credit_payments.id"), nullable=False))
    op.create_index("ix_pos_credit_mp_payments_credit_payment_id", "pos_credit_mp_payments", ["credit_payment_id"])


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT FROM business_entries WHERE credit_amount > 0) "
        "OR EXISTS (SELECT FROM pos_credit_mp_payments)"
    )):
        raise RuntimeError("Hay ventas del día con fiado o cobros de Mercado Pago aplicados a Fiados")
    op.drop_table("pos_credit_mp_payments")
    op.drop_constraint(BREAKDOWN, "business_entries", type_="check")
    op.drop_column("business_entries", "credit_amount")
    op.create_check_constraint(BREAKDOWN, "business_entries", BEFORE)
