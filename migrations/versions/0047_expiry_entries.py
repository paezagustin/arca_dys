"""Fechas y omisiones por renglón de pedido recibido."""
from alembic import op

revision = "0047_expiry_entries"
down_revision = "0046_order_sheet"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE expiry_entries (
            id SERIAL PRIMARY KEY,
            request_key UUID NOT NULL UNIQUE,
            order_id UUID NOT NULL REFERENCES supplier_orders_received(id),
            saved_at TIMESTAMPTZ NOT NULL,
            position INTEGER NOT NULL,
            product_id INTEGER NOT NULL REFERENCES restock_products(id),
            actor_id INTEGER NOT NULL REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL,
            action VARCHAR(12) NOT NULL,
            expiry_id INTEGER UNIQUE REFERENCES expiries(id),
            CONSTRAINT ck_expiry_entry_action CHECK (
                (action = 'date' AND expiry_id IS NOT NULL) OR
                (action IN ('missing', 'exempt') AND expiry_id IS NULL)
            )
        )
    """)
    op.create_index("ix_expiry_entry_order", "expiry_entries", ["order_id", "saved_at", "position"])


def downgrade():
    op.drop_table("expiry_entries")
