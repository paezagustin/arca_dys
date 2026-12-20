"""Fiados del puesto desconectado y revisión de límites."""
import sqlalchemy as sa
from alembic import op

revision = "0053_offline_credit"
down_revision = "0051_chat_operators"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("credit_customers", sa.Column("credit_limit", sa.Numeric(), nullable=True))
    op.create_check_constraint("ck_credit_limit", "credit_customers",
                               "credit_limit >= 0 AND credit_limit = trunc(credit_limit) AND credit_limit < 10000000000000000")
    for table, field in (("credit_customers", "possible_duplicate"), ("credit_movements", "offline"),
                         ("credit_movements", "over_limit"), ("credit_movements", "after_close")):
        op.add_column(table, sa.Column(field, sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT FROM credit_customers WHERE credit_limit IS NOT NULL OR possible_duplicate) "
        "OR EXISTS (SELECT FROM credit_movements WHERE offline OR over_limit OR after_close)"
    )):
        raise RuntimeError("Hay límites o marcas de revisión en Fiados")
    op.drop_column("credit_movements", "after_close")
    op.drop_column("credit_movements", "over_limit")
    op.drop_column("credit_movements", "offline")
    op.drop_column("credit_customers", "possible_duplicate")
    op.drop_constraint("ck_credit_limit", "credit_customers", type_="check")
    op.drop_column("credit_customers", "credit_limit")
