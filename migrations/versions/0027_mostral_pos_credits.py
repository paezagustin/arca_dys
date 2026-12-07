"""Origen POS en Fiados y cobranzas de deuda por turno."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0027_mostral_pos_credits"
down_revision = "0026_mostral_pos_sales"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("credit_movements", sa.Column("pos_operation_id", sa.Uuid))
    op.create_foreign_key("fk_credit_movement_pos_operation", "credit_movements", "pos_operations",
                          ["pos_operation_id"], ["id"])
    op.create_unique_constraint("uq_credit_movement_pos_operation", "credit_movements", ["pos_operation_id"])
    op.create_check_constraint("ck_credit_movement_pos_origin", "credit_movements",
                               "pos_operation_id IS NULL OR (kind IN ('purchase', 'payment') AND deleted_at IS NULL)")
    op.create_table(
        "pos_credit_payments",
        sa.Column("id", sa.Uuid, sa.ForeignKey("pos_operations.id"), primary_key=True),
        sa.Column("shift_id", sa.Uuid, nullable=False),
        sa.Column("station_id", sa.Uuid, nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("cash_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                                "pos_cash_shift_stations.station_id"), name="fk_pos_credit_payment_shift_station"),
        sa.CheckConstraint("amount > 0 AND amount = trunc(amount) AND cash_amount BETWEEN 0 AND amount",
                           name="ck_pos_credit_payment_amounts"),
    )
    op.create_index("ix_pos_credit_payments_shift_id", "pos_credit_payments", ["shift_id"])
    op.execute("""
        CREATE FUNCTION protect_credit_pos_origin() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF OLD.pos_operation_id IS NOT NULL OR NEW.pos_operation_id IS NOT NULL THEN
                    RAISE EXCEPTION 'Conservar el movimiento original de Mostral POS' USING ERRCODE='23514';
                END IF;
            ELSIF EXISTS (
                SELECT FROM credit_movements WHERE id = NEW.reversal_of AND pos_operation_id IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'La anulación debe registrarse en Mostral POS' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER credit_movements_pos_origin BEFORE INSERT OR UPDATE ON credit_movements
        FOR EACH ROW EXECUTE FUNCTION protect_credit_pos_origin()
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE credit_movements, pos_credit_payments IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT FROM credit_movements WHERE pos_operation_id IS NOT NULL)
            OR EXISTS (SELECT FROM pos_credit_payments)
    """)):
        raise RuntimeError("La reversión descartaría movimientos confirmados de Mostral POS.")
    op.execute("DROP TRIGGER credit_movements_pos_origin ON credit_movements")
    op.execute("DROP FUNCTION protect_credit_pos_origin()")
    op.drop_table("pos_credit_payments")
    op.drop_column("credit_movements", "pos_operation_id")
