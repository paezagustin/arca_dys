"""Cola de publicaciones DYS y evidencia de cada aprobación de envío."""
import sqlalchemy as sa
from alembic import op

revision = "0035_supplier_price_publish"
down_revision = "0034_supplier_price_review"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "supplier_price_publications",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("approved_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(200)),
        sa.Column("receipt", sa.JSON(none_as_null=True)),
    )
    op.create_index("ix_supplier_price_publication_queue", "supplier_price_publications", ["retry_at", "id"],
                    postgresql_where=sa.text("finished_at IS NULL"))
    op.create_table(
        "supplier_price_operations",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("operation_id", sa.Uuid, nullable=False, unique=True),
        sa.Column("decision_id", sa.Uuid, sa.ForeignKey("supplier_price_decisions.id"), nullable=False),
        sa.Column("publication_id", sa.Uuid, sa.ForeignKey("supplier_price_publications.id"), nullable=False),
        sa.Column("product_external_id", sa.BigInteger, nullable=False),
        sa.Column("expected_price", sa.BigInteger, nullable=False),
        sa.Column("expected_revision", sa.String(64), nullable=False),
        sa.Column("new_price", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("publication_id", "product_external_id", name="uq_supplier_price_operation_product"),
        sa.CheckConstraint("product_external_id > 0 AND expected_price BETWEEN 0 AND 999999999999 "
                           "AND new_price BETWEEN 1 AND 999999999999", name="ck_supplier_price_operation_values"),
    )
    op.create_index("ix_supplier_price_operation_decision", "supplier_price_operations", ["decision_id", "id"])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE supplier_price_operations, supplier_price_publications IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM supplier_price_publications)")):
        raise RuntimeError("Hay publicaciones de precios que se deben conservar")
    op.drop_table("supplier_price_operations")
    op.drop_table("supplier_price_publications")
