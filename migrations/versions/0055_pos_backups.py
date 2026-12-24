"""Copias operativas por puesto y auditoría de descargas."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0055_pos_backups"
down_revision = "0054_credit_daily_sale"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("pos_backups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("station_id", sa.Uuid(), sa.ForeignKey("pos_stations.id"), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("sequences", JSONB(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.UniqueConstraint("station_id", "sha256", name="uq_pos_backup_content"))
    op.create_table("pos_backup_downloads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("admin_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("station_id", sa.Uuid(), sa.ForeignKey("pos_stations.id"), nullable=False),
        sa.Column("backup_id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False))


def downgrade():
    op.drop_table("pos_backup_downloads")
    op.drop_table("pos_backups")
