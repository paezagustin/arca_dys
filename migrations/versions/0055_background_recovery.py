"""Cursor de búsqueda MP y esperas persistentes de recuperación fiscal."""
import sqlalchemy as sa
from alembic import op

revision = "0055_background_recovery"
down_revision = "0054_credit_daily_sale"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("billing_requests", sa.Column("recovery_attempts", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("billing_requests", sa.Column("next_attempt_at", sa.DateTime(timezone=True)))
    op.create_table("mp_search_state",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("initial_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cursor_at", sa.DateTime(timezone=True)),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("result", sa.String(20)),
        sa.Column("new_count", sa.Integer()),
        sa.Column("updated_count", sa.Integer()))


def downgrade():
    op.drop_table("mp_search_state")
    op.drop_column("billing_requests", "next_attempt_at")
    op.drop_column("billing_requests", "recovery_attempts")
