"""Dispositivos para avisos de vencimiento."""
from alembic import op

revision = "0048_push_subscriptions"
down_revision = "0047_expiry_entries"


def upgrade():
    op.execute("""
        CREATE TABLE push_subscriptions (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            label VARCHAR(80) NOT NULL,
            days INTEGER NOT NULL DEFAULT 30 CHECK (days IN (30,15,7)),
            notified JSONB NOT NULL DEFAULT '[]',
            last_sent_on DATE,
            failures INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)


def downgrade():
    op.drop_table("push_subscriptions")
