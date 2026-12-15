"""Código de fábrica de la presentación en la copia de DYS."""
from alembic import op
import sqlalchemy as sa

revision = "0041_manufacturer_code"
down_revision = "0040_merge_restock_simple"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("restock_products", sa.Column("manufacturer_code", sa.String(100), nullable=True))
    op.create_index("ix_restock_product_manufacturer_code", "restock_products", ["manufacturer_code"])


def downgrade():
    op.drop_index("ix_restock_product_manufacturer_code", table_name="restock_products")
    op.drop_column("restock_products", "manufacturer_code")
