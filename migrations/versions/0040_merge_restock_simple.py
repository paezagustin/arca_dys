"""Unir Faltantes simple (producción desde el 30/11) con Caja Mostral y listas de proveedores.

Producción quedó en `0024_restock_simple`, rama paralela a `0024_mostral_pos_access`…`0039`.
Esta revisión no cambia el esquema: solo junta ambas ramas para que `alembic upgrade head`
lleve producción al head sin `stamp` manual (ARCA-72).
"""

revision = "0040_merge_restock_simple"
down_revision = ("0039_supplier_ignored_codes", "0024_restock_simple")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
