"""Estado de cuentas y autor de los nuevos egresos por chat."""
import sqlalchemy as sa
from alembic import op

revision = "0051_chat_operators"
down_revision = "0050_supplier_price_settings"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("business_entries", sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id")))


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT FROM users WHERE NOT active) OR "
        "EXISTS (SELECT FROM business_entries WHERE created_by IS NOT NULL)"
    )):
        raise RuntimeError("Hay cuentas inactivas o egresos con autor")
    op.drop_column("business_entries", "created_by")
    op.drop_column("users", "active")
