"""Anticipación opcional por lote."""
import sqlalchemy as sa
from alembic import op

revision = "0049_expiry_notice_days"
down_revision = "0048_push_subscriptions"


def upgrade():
    op.add_column("expiries", sa.Column("notice_days", sa.Integer(), nullable=True))
    op.create_check_constraint("ck_expiry_notice_days", "expiries", "notice_days BETWEEN 1 AND 365")


def downgrade():
    op.drop_column("expiries", "notice_days")
