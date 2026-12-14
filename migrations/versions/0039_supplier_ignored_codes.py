"""Preferencia reversible por proveedor y código, sin modificar filas ni decisiones."""
import sqlalchemy as sa
from alembic import op

revision = "0039_supplier_ignored_codes"
down_revision = "0038_supplier_xls"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "supplier_ignored_codes",
        sa.Column("supplier_id", sa.Integer, sa.ForeignKey("suppliers.id"), primary_key=True),
        sa.Column("code", sa.String(120), primary_key=True),
        sa.Column("ignored", sa.Boolean, nullable=False),
        sa.Column("batch_id", sa.Uuid, nullable=False),
        sa.Column("line_number", sa.Integer, nullable=False),
        sa.Column("updated_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ("batch_id", "line_number"), ("supplier_price_rows.batch_id", "supplier_price_rows.line_number"),
            name="fk_ignored_code_row",
        ),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_ignored_codes IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM supplier_ignored_codes)")):
        raise RuntimeError("Hay preferencias de códigos que se deben conservar")
    op.drop_table("supplier_ignored_codes")
