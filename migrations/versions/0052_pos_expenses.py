"""Egresos del puesto y baja lógica de retiros."""
import sqlalchemy as sa
from alembic import op

revision = "0052_pos_expenses"
down_revision = "0051_chat_operators"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("business_entries", sa.Column("payment_method", sa.String(20)))
    op.add_column("business_entries", sa.Column("receipt_number", sa.String(80)))
    op.add_column("business_entries", sa.Column("pos_operation_id", sa.Uuid(), sa.ForeignKey("pos_operations.id")))
    op.add_column("business_entries", sa.Column("pos_shift_id", sa.Uuid(), sa.ForeignKey("pos_cash_shifts.id")))
    op.create_unique_constraint("uq_business_pos_operation", "business_entries", ["pos_operation_id"])
    op.create_index("ix_business_entries_pos_shift_id", "business_entries", ["pos_shift_id"])
    op.add_column("pos_cash_movements", sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT FROM business_entries WHERE pos_operation_id IS NOT NULL "
        "OR payment_method IS NOT NULL OR receipt_number IS NOT NULL OR pos_shift_id IS NOT NULL) "
        "OR EXISTS (SELECT FROM pos_cash_movements WHERE NOT active)"
    )):
        raise RuntimeError("Hay pagos de caja o retiros anulados")
    op.drop_column("pos_cash_movements", "active")
    for field in ("pos_shift_id", "pos_operation_id", "receipt_number", "payment_method"):
        op.drop_column("business_entries", field)
