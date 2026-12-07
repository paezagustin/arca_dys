"""Identidades, sesiones y auditoría de acceso para Mostral POS."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0024_mostral_pos_access"
down_revision = "0023_restock_catalog"
branch_labels = None
depends_on = None

TABLES = ("pos_access_events", "pos_sessions", "pos_operators", "pos_stations")


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "pos_stations",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("login_failures", sa.Integer, nullable=False),
        sa.Column("login_window_until", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "pos_operators",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("username", sa.String(80), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(256), nullable=False),
        sa.Column("permissions", ARRAY(sa.String(32)), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "pos_sessions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("station_id", sa.Uuid, sa.ForeignKey("pos_stations.id"), nullable=False),
        sa.Column("operator_id", sa.Uuid, sa.ForeignKey("pos_operators.id"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("offline_cash_until", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_pos_sessions_station_id", "pos_sessions", ["station_id"])
    op.create_index("ix_pos_sessions_operator_id", "pos_sessions", ["operator_id"])
    op.create_table(
        "pos_access_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("station_id", sa.Uuid, sa.ForeignKey("pos_stations.id")),
        sa.Column("operator_id", sa.Uuid, sa.ForeignKey("pos_operators.id")),
        sa.Column("session_id", sa.Uuid, sa.ForeignKey("pos_sessions.id")),
        sa.Column("permissions", ARRAY(sa.String(32))),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE pos_access_events, pos_sessions, pos_operators, pos_stations IN ACCESS EXCLUSIVE MODE")
    connection = op.get_bind()
    for name in TABLES:
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {name})")):
            raise RuntimeError("La reversión descartaría registros de acceso de Mostral POS.")
    for name in TABLES:
        op.drop_table(name)
