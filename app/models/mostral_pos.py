from uuid import uuid4

from sqlalchemy import (
    Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, LargeBinary, Numeric,
    String, UniqueConstraint, Uuid, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from app.core.database import Base
from app.models.billing import utcnow


class PosStation(Base):
    __tablename__ = "pos_stations"
    id = Column(Uuid, primary_key=True, default=uuid4)
    name = Column(String(80), nullable=False, unique=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True))
    login_failures = Column(Integer, nullable=False, default=0)
    login_window_until = Column(DateTime(timezone=True))
    cash_register_id = Column(Uuid, ForeignKey("pos_cash_registers.id"), index=True)


class PosBackup(Base):
    __tablename__ = "pos_backups"
    __table_args__ = (UniqueConstraint("station_id", "sha256", name="uq_pos_backup_content"),)
    id = Column(Uuid, primary_key=True, default=uuid4)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"), nullable=False)
    received_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    sha256 = Column(String(64), nullable=False)
    size = Column(Integer, nullable=False)
    version = Column(Integer, nullable=False)
    sequences = Column(JSONB, nullable=False)
    content = Column(LargeBinary, nullable=False)


class PosBackupDownload(Base):
    __tablename__ = "pos_backup_downloads"
    id = Column(Integer, primary_key=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    admin_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"), nullable=False)
    # La auditoría sobrevive a la rotación del archivo.
    backup_id = Column(Uuid, nullable=False)
    sha256 = Column(String(64), nullable=False)


class PosOperator(Base):
    __tablename__ = "pos_operators"
    id = Column(Uuid, primary_key=True, default=uuid4)
    username = Column(String(80), nullable=False, unique=True)
    password_hash = Column(String(256), nullable=False)
    permissions = Column(ARRAY(String(32)), nullable=False)
    revoked_at = Column(DateTime(timezone=True))


class PosCatalogStatus(Base):
    __tablename__ = "pos_catalog_status"
    __table_args__ = (
        CheckConstraint("report_seq > 0 AND pending_sales >= 0 AND pending_labels >= 0",
                        name="ck_pos_catalog_status_counters"),
        CheckConstraint("(catalog_revision IS NULL AND applied_at IS NULL) OR "
                        "(catalog_revision IS NOT NULL AND catalog_revision ~ '^[0-9a-f]{64}$' "
                        "AND applied_at IS NOT NULL AND applied_at <= observed_at)",
                        name="ck_pos_catalog_status_application"),
    )
    station_id = Column(Uuid, ForeignKey("pos_stations.id"), primary_key=True)
    report_seq = Column(Integer, nullable=False)
    observed_at = Column(DateTime(timezone=True), nullable=False)
    catalog_revision = Column(String(64))
    applied_at = Column(DateTime(timezone=True))
    pending_sales = Column(Integer, nullable=False)
    pending_labels = Column(Integer, nullable=False)
    received_at = Column(DateTime(timezone=True), nullable=False)


class PosSession(Base):
    __tablename__ = "pos_sessions"
    id = Column(Uuid, primary_key=True, default=uuid4)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"), nullable=False, index=True)
    operator_id = Column(Uuid, ForeignKey("pos_operators.id"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    issued_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    offline_cash_until = Column(DateTime(timezone=True))
    revoked_at = Column(DateTime(timezone=True))


class PosAccessEvent(Base):
    __tablename__ = "pos_access_events"
    id = Column(Integer, primary_key=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    action = Column(String(32), nullable=False)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"))
    operator_id = Column(Uuid, ForeignKey("pos_operators.id"))
    session_id = Column(Uuid, ForeignKey("pos_sessions.id"))
    permissions = Column(ARRAY(String(32)))


class PosCashRegister(Base):
    __tablename__ = "pos_cash_registers"
    id = Column(Uuid, primary_key=True, default=uuid4)
    name = Column(String(80), nullable=False, unique=True)


class PosOperation(Base):
    __tablename__ = "pos_operations"
    id = Column(Uuid, primary_key=True)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"), nullable=False)
    operator_id = Column(Uuid, ForeignKey("pos_operators.id"), nullable=False)
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    command_hash = Column(String(64), nullable=False)
    receipt = Column(JSONB, nullable=False)


class PosCashShift(Base):
    __tablename__ = "pos_cash_shifts"
    __table_args__ = (
        Index("uq_pos_cash_shifts_open", "cash_register_id", unique=True,
              postgresql_where=text("closed_at IS NULL")),
        CheckConstraint("opening_cash >= 0", name="ck_pos_cash_shifts_opening"),
        CheckConstraint("(closed_at IS NULL AND counted_cash IS NULL) OR "
                        "(closed_at IS NOT NULL AND closed_at >= opened_at "
                        "AND counted_cash IS NOT NULL AND counted_cash >= 0)", name="ck_pos_cash_shifts_close"),
    )
    id = Column(Uuid, ForeignKey("pos_operations.id"), primary_key=True)
    cash_register_id = Column(Uuid, ForeignKey("pos_cash_registers.id"), nullable=False)
    opened_at = Column(DateTime(timezone=True), nullable=False)
    business_date = Column(Date, nullable=False)
    opening_cash = Column(Numeric(18, 2), nullable=False)
    closed_at = Column(DateTime(timezone=True))
    counted_cash = Column(Numeric(18, 2))


class MPQrOrder(Base):
    __tablename__ = "mp_qr_orders"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_mp_qr_amount"),
        Index("uq_mp_qr_station", "station_id", unique=True,
              postgresql_where=text("state IN ('creating', 'waiting', 'verifying', 'review')")),
        Index("uq_mp_qr_pos", "external_pos_id", unique=True,
              postgresql_where=text("state IN ('creating', 'waiting', 'verifying', 'review')")),
    )
    request_id = Column(Uuid, primary_key=True)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"), nullable=False)
    operator_id = Column(Uuid, ForeignKey("pos_operators.id"), nullable=False)
    shift_id = Column(Uuid, ForeignKey("pos_cash_shifts.id"), nullable=False)
    amount = Column(Numeric(18, 2), nullable=False)
    external_pos_id = Column(String(40), nullable=False)
    collector_id = Column(String(64), nullable=False)
    mp_order_id = Column(String(100), unique=True)
    state = Column(String(12), nullable=False)
    reference = Column(String(50))
    expires_at = Column(DateTime(timezone=True))
    message = Column(String(200))
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)
    next_refresh = Column(DateTime(timezone=True))
    refreshing_until = Column(DateTime(timezone=True))


class PosCashShiftStation(Base):
    __tablename__ = "pos_cash_shift_stations"
    shift_id = Column(Uuid, ForeignKey("pos_cash_shifts.id"), primary_key=True)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"), primary_key=True)


class PosCashMovement(Base):
    __tablename__ = "pos_cash_movements"
    __table_args__ = (
        CheckConstraint("kind IN ('deposit', 'withdrawal') AND amount > 0", name="ck_pos_cash_movements_amount"),
        CheckConstraint("expense_id IS NULL OR kind = 'withdrawal'", name="ck_pos_cash_movements_expense"),
    )
    id = Column(Uuid, ForeignKey("pos_operations.id"), primary_key=True)
    shift_id = Column(Uuid, ForeignKey("pos_cash_shifts.id"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)
    amount = Column(Numeric(18, 2), nullable=False)
    reason = Column(String(200), nullable=False)
    active = Column(Boolean, nullable=False, server_default=text("true"))
    expense_id = Column(Integer, ForeignKey("business_entries.id"), unique=True)


class PosSale(Base):
    __tablename__ = "pos_sales"
    __table_args__ = (
        ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                             "pos_cash_shift_stations.station_id"), name="fk_pos_sales_shift_station"),
        UniqueConstraint("shift_id", "station_id", "station_sale_seq", name="uq_pos_sales_station_seq"),
        CheckConstraint("station_sale_seq > 0", name="ck_pos_sales_sequence"),
        CheckConstraint("total > 0 AND cash_amount BETWEEN 0 AND total", name="ck_pos_sales_amounts"),
    )
    id = Column(Uuid, ForeignKey("pos_operations.id"), primary_key=True)
    shift_id = Column(Uuid, nullable=False)
    station_id = Column(Uuid, nullable=False)
    station_sale_seq = Column(Integer, nullable=False)
    total = Column(Numeric(18, 2), nullable=False)
    cash_amount = Column(Numeric(18, 2), nullable=False)
    snapshot = Column(JSONB, nullable=False)


class PosCreditPayment(Base):
    __tablename__ = "pos_credit_payments"
    __table_args__ = (
        ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                             "pos_cash_shift_stations.station_id"), name="fk_pos_credit_payment_shift_station"),
        CheckConstraint("amount > 0 AND amount = trunc(amount) AND cash_amount BETWEEN 0 AND amount",
                        name="ck_pos_credit_payment_amounts"),
    )
    id = Column(Uuid, ForeignKey("pos_operations.id"), primary_key=True)
    shift_id = Column(Uuid, nullable=False, index=True)
    station_id = Column(Uuid, nullable=False)
    amount = Column(Numeric(18, 2), nullable=False)
    cash_amount = Column(Numeric(18, 2), nullable=False)
    snapshot = Column(JSONB, nullable=False)


class PosSaleMPPayment(Base):
    __tablename__ = "pos_sale_mp_payments"
    payment_id = Column(Integer, ForeignKey("payments.id"), primary_key=True)
    sale_id = Column(Uuid, ForeignKey("pos_sales.id"), nullable=False, index=True)


class PosCreditMPPayment(Base):
    """Cobro de MP aplicado a un fiado: la venta ya contó al fiarse."""
    __tablename__ = "pos_credit_mp_payments"
    payment_id = Column(Integer, ForeignKey("payments.id"), primary_key=True)
    credit_payment_id = Column(Uuid, ForeignKey("pos_credit_payments.id"), nullable=False, index=True)


class PosSaleCorrection(Base):
    __tablename__ = "pos_sale_corrections"
    __table_args__ = (
        ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                             "pos_cash_shift_stations.station_id"), name="fk_pos_sale_correction_shift_station"),
        CheckConstraint("kind IN ('void', 'return') AND cash_refund >= 0 AND mp_refund >= 0 "
                        "AND debt_reduction >= 0 AND amount = cash_refund + mp_refund + debt_reduction",
                        name="ck_pos_sale_correction_amounts"),
    )
    id = Column(Uuid, ForeignKey("pos_operations.id"), primary_key=True)
    sale_id = Column(Uuid, ForeignKey("pos_sales.id"), nullable=False, index=True)
    shift_id = Column(Uuid, nullable=False, index=True)
    station_id = Column(Uuid, nullable=False)
    kind = Column(String(8), nullable=False)
    amount = Column(Numeric(18, 2), nullable=False)
    cash_refund = Column(Numeric(18, 2), nullable=False)
    mp_refund = Column(Numeric(18, 2), nullable=False)
    debt_reduction = Column(Numeric(18, 2), nullable=False)
    fiscal_request_id = Column(String(36), ForeignKey("billing_requests.id"))
    snapshot = Column(JSONB, nullable=False)


class PosSaleCreditRefund(Base):
    __tablename__ = "pos_sale_credit_refunds"
    __table_args__ = (CheckConstraint("amount > 0 AND amount = trunc(amount)", name="ck_pos_sale_credit_refund_amount"),)
    correction_id = Column(Uuid, ForeignKey("pos_sale_corrections.id"), primary_key=True)
    credit_payment_id = Column(Uuid, ForeignKey("pos_credit_payments.id"), primary_key=True, index=True)
    amount = Column(Numeric(18, 2), nullable=False)


class PosCashCheckpoint(Base):
    __tablename__ = "pos_cash_checkpoints"
    __table_args__ = (
        ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                             "pos_cash_shift_stations.station_id"), name="fk_pos_cash_checkpoint_station"),
        CheckConstraint("last_sale_seq >= 0 AND pending_operations >= 0", name="ck_pos_cash_checkpoint_sequence"),
        Index("uq_pos_cash_checkpoint_current", "shift_id", "station_id", unique=True,
              postgresql_where=text("invalidated_at IS NULL")),
    )
    id = Column(Uuid, ForeignKey("pos_operations.id"), primary_key=True)
    shift_id = Column(Uuid, nullable=False, index=True)
    station_id = Column(Uuid, nullable=False)
    last_sale_seq = Column(Integer, nullable=False)
    pending_operations = Column(Integer, nullable=False)
    invalidated_at = Column(DateTime(timezone=True))


class PosCashClosure(Base):
    __tablename__ = "pos_cash_closures"
    shift_id = Column(Uuid, ForeignKey("pos_cash_shifts.id"), primary_key=True)
    __table_args__ = (
        CheckConstraint(
            "(operation_id IS NOT NULL AND admin_id IS NULL AND lost_station_id IS NULL "
            "AND last_known_seq IS NULL AND reason IS NULL) OR "
            "(operation_id IS NULL AND admin_id IS NOT NULL AND lost_station_id IS NOT NULL "
            "AND last_known_seq IS NOT NULL AND last_known_seq >= 0 AND reason IS NOT NULL AND trim(reason) <> '')",
            name="ck_pos_closure_source"),
    )
    operation_id = Column(Uuid, ForeignKey("pos_operations.id"), unique=True)
    expected_cash = Column(Numeric, nullable=False)
    admin_id = Column(Integer, ForeignKey("users.id"))
    lost_station_id = Column(Uuid, ForeignKey("pos_stations.id"))
    last_known_seq = Column(Integer)
    reason = Column(String(200))


class PosLateSale(Base):
    __tablename__ = "pos_late_sales"
    __table_args__ = (
        ForeignKeyConstraint(("shift_id", "station_id"), ("pos_cash_shift_stations.shift_id",
                             "pos_cash_shift_stations.station_id"), name="fk_pos_late_sale_station"),
        CheckConstraint("(resolved_at IS NULL AND resolved_by IS NULL AND resolution_note IS NULL) OR "
                        "(resolved_at IS NOT NULL AND resolved_by IS NOT NULL AND resolution_note IS NOT NULL)",
                        name="ck_pos_late_sale_resolution"),
    )
    id = Column(Uuid, primary_key=True)
    shift_id = Column(Uuid, nullable=False, index=True)
    station_id = Column(Uuid, nullable=False)
    operator_id = Column(Uuid, ForeignKey("pos_operators.id"), nullable=False)
    command_hash = Column(String(64), nullable=False)
    snapshot = Column(JSONB, nullable=False)
    received_at = Column(DateTime(timezone=True), nullable=False)
    resolved_at = Column(DateTime(timezone=True))
    resolved_by = Column(Integer, ForeignKey("users.id"))
    resolution_note = Column(String(200))
    after_close = Column(Boolean, nullable=False, server_default=text("true"))


class PosRecoveryImport(Base):
    """Auditoría de cada operación aplicada por la importación de recuperación (ARCA-71)."""
    __tablename__ = "pos_recovery_imports"
    operation_id = Column(Uuid, ForeignKey("pos_operations.id"), primary_key=True)
    kind = Column(String(16), nullable=False)
    cutoff = Column(DateTime(timezone=True), nullable=False)
    imported_by = Column(String(80), nullable=False)
    note = Column(String(200), nullable=False)
    imported_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
