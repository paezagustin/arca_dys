"""Nombre corto y formas de venta del pedido recibido."""
from alembic import op
import sqlalchemy as sa

revision = "0046_order_sheet"
down_revision = "0045_order_prices"
LINE = "supplier_order_received_lines"


def upgrade():
    op.add_column(LINE, sa.Column("short_name", sa.String(40)))
    op.add_column(LINE, sa.Column("parent_position", sa.Integer))
    op.create_check_constraint("ck_received_parent", LINE, "parent_position < position")
    op.create_foreign_key("fk_received_parent", LINE, LINE, ["order_id", "parent_position"], ["order_id", "position"])


def downgrade():
    # Las formas siguen siendo renglones independientes en 0045.
    op.drop_constraint("fk_received_parent", LINE, type_="foreignkey")
    op.drop_constraint("ck_received_parent", LINE, type_="check")
    op.drop_column(LINE, "parent_position")
    op.drop_column(LINE, "short_name")
