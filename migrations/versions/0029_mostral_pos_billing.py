"""Vínculos de ventas Mostral a cobros MP y solicitudes fiscales."""
import sqlalchemy as sa
from alembic import op

revision = "0029_mostral_pos_billing"
down_revision = "0028_mostral_pos_close"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "pos_sale_mp_payments",
        sa.Column("payment_id", sa.Integer, sa.ForeignKey("payments.id"), primary_key=True),
        sa.Column("sale_id", sa.Uuid, sa.ForeignKey("pos_sales.id"), nullable=False),
    )
    op.create_index("ix_pos_sale_mp_payments_sale_id", "pos_sale_mp_payments", ["sale_id"])
    op.add_column("billing_requests", sa.Column("pos_sale_id", sa.Uuid))
    op.create_foreign_key("fk_billing_requests_pos_sale", "billing_requests", "pos_sales",
                          ["pos_sale_id"], ["id"])
    op.create_unique_constraint("uq_billing_requests_pos_sale", "billing_requests", ["pos_sale_id"])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE billing_requests, pos_sale_mp_payments IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT FROM pos_sale_mp_payments)
            OR EXISTS (SELECT FROM billing_requests WHERE pos_sale_id IS NOT NULL)
    """)):
        raise RuntimeError("La reversión descartaría vínculos de cobro o facturación de Mostral POS.")
    op.drop_constraint("uq_billing_requests_pos_sale", "billing_requests", type_="unique")
    op.drop_constraint("fk_billing_requests_pos_sale", "billing_requests", type_="foreignkey")
    op.drop_column("billing_requests", "pos_sale_id")
    op.drop_table("pos_sale_mp_payments")
