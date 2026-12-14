"""Registrar pedidos sin recepción y permitir nuevos faltantes del mismo producto."""
import sqlalchemy as sa
from alembic import op

revision = "0024_restock_simple"
down_revision = "0023_restock_catalog"
branch_labels = None
depends_on = None

LEGACY_RESOLUTION = (
    "(outcome = 'waiting' AND resolved_at IS NULL) OR "
    "(outcome IN ('received','undelivered','cancelled') AND resolved_at IS NOT NULL)"
)


def replace_pending_index(predicate):
    op.drop_index("uq_restock_active_need", table_name="restock_needs")
    op.create_index("uq_restock_active_need", "restock_needs", ["product_id"], unique=True,
                    postgresql_where=sa.text(predicate))


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    replace_pending_index("status = 'pending'")
    op.drop_constraint("ck_restock_line_resolution", "restock_order_lines", type_="check")
    op.alter_column("restock_order_lines", "outcome", existing_type=sa.String(11), nullable=True)
    op.create_check_constraint("ck_restock_line_resolution", "restock_order_lines",
                               "(outcome IS NULL AND resolved_at IS NULL) OR "
                               f"(outcome IS NOT NULL AND ({LEGACY_RESOLUTION}))")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE restock_needs, restock_order_lines IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT 1 FROM restock_order_lines WHERE outcome IS NULL)
        OR EXISTS (SELECT 1 FROM restock_needs WHERE status IN ('pending','ordered')
                   GROUP BY product_id HAVING count(*) > 1)
    """)):
        raise RuntimeError("Hay pedidos o faltantes del flujo simplificado. Conservá la revisión 0024.")
    op.drop_constraint("ck_restock_line_resolution", "restock_order_lines", type_="check")
    op.alter_column("restock_order_lines", "outcome", existing_type=sa.String(11), nullable=False)
    op.create_check_constraint("ck_restock_line_resolution", "restock_order_lines", LEGACY_RESOLUTION)
    replace_pending_index("status IN ('pending','ordered')")
