"""Auditoría de la importación de recuperación de Mostral POS (ARCA-71)."""
import sqlalchemy as sa
from alembic import op

revision = "0038_pos_recovery_imports"
down_revision = "0037_supplier_price_download"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "pos_recovery_imports",
        sa.Column("operation_id", sa.Uuid, sa.ForeignKey("pos_operations.id"), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("imported_by", sa.String(80), nullable=False),
        sa.Column("note", sa.String(200), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('open_shift', 'sale', 'credit_payment')", name="ck_pos_recovery_imports_kind"),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE pos_recovery_imports IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM pos_recovery_imports)")):
        raise RuntimeError("Hay importaciones de recuperación auditadas que se deben conservar")
    op.drop_table("pos_recovery_imports")
