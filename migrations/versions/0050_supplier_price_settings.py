"""Condiciones iniciales de listas y pedidos por proveedor."""
import sqlalchemy as sa
from alembic import op

revision = "0050_supplier_price_settings"
down_revision = "0049_expiry_notice_days"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "supplier_price_settings",
        sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id"), primary_key=True),
        sa.Column("update_mode", sa.String(20), nullable=False),
        sa.Column("schedule", sa.String(80), nullable=False, server_default=""),
        sa.Column("vat_mode", sa.String(10), nullable=False),
        sa.Column("vat_pct", sa.Numeric(7, 4), nullable=False),
        sa.Column("markup_pct", sa.Numeric(7, 4)),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("update_mode IN ('automatica','subida_manual','solo_pedidos')",
                           name="ck_supplier_settings_mode"),
        sa.CheckConstraint("(vat_mode = 'none' AND vat_pct = 0) OR "
                           "(vat_mode IN ('added','included') AND vat_pct > 0 AND vat_pct <= 100)",
                           name="ck_supplier_settings_vat"),
        sa.CheckConstraint("markup_pct >= 0", name="ck_supplier_settings_markup"),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_price_settings IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM supplier_price_settings)")):
        raise RuntimeError("Hay configuraciones de precios de proveedores que se deben conservar")
    op.drop_table("supplier_price_settings")
