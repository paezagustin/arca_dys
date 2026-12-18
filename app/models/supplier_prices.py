from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, ForeignKeyConstraint,
    Index, Integer, JSON, LargeBinary,
    Numeric, String, Text, UniqueConstraint, Uuid, text,
)

from sqlalchemy.orm import relationship

from app.core.database import Base
from app.models.billing import utcnow


class SupplierPriceSettings(Base):
    __tablename__ = "supplier_price_settings"
    __table_args__ = (
        CheckConstraint("update_mode IN ('automatica','subida_manual','solo_pedidos')",
                        name="ck_supplier_settings_mode"),
        CheckConstraint("(vat_mode = 'none' AND vat_pct = 0) OR "
                        "(vat_mode IN ('added','included') AND vat_pct > 0 AND vat_pct <= 100)",
                        name="ck_supplier_settings_vat"),
        CheckConstraint("markup_pct >= 0", name="ck_supplier_settings_markup"),
    )
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), primary_key=True)
    update_mode = Column(String(20), nullable=False)
    schedule = Column(String(80), nullable=False, server_default="")
    vat_mode = Column(String(10), nullable=False)
    vat_pct = Column(Numeric(7, 4), nullable=False)
    markup_pct = Column(Numeric(7, 4))
    notes = Column(Text, nullable=False, server_default="")
    version = Column(Integer, nullable=False, default=1, server_default="1")
    updated_by = Column(Integer, ForeignKey("users.id"))
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class SupplierPriceBatch(Base):
    __tablename__ = "supplier_price_batches"
    __table_args__ = (
        UniqueConstraint("supplier_id", "sha256", name="uq_supplier_price_batch_hash"),
        CheckConstraint("state IN ('validated', 'with_issues', 'rejected')", name="ck_supplier_price_batch_state"),
        CheckConstraint("encoding IN ('utf-8', 'cp1252')", name="ck_supplier_price_batch_encoding"),
    )

    id = Column(Uuid, primary_key=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    list_date = Column(Date, nullable=False)
    uploaded_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    origin = Column(String(150), nullable=False)
    filename = Column(String(200), nullable=False)
    sha256 = Column(String(64), nullable=False)
    encoding = Column(String(10))
    state = Column(String(12), nullable=False)
    row_count = Column(Integer, nullable=False)
    candidate_count = Column(Integer, nullable=False)
    error = Column(String(240))


class SupplierPriceOriginal(Base):
    __tablename__ = "supplier_price_originals"

    batch_id = Column(Uuid, ForeignKey("supplier_price_batches.id"), primary_key=True)
    content = Column(LargeBinary, nullable=False)


class SupplierPriceRow(Base):
    __tablename__ = "supplier_price_rows"
    __table_args__ = (
        CheckConstraint("state IN ('candidate', 'invalid', 'duplicate', 'conflict')", name="ck_supplier_price_row_state"),
        CheckConstraint("list_cost > 0", name="ck_supplier_price_row_cost"),
        CheckConstraint("state <> 'candidate' OR (code IS NOT NULL AND description IS NOT NULL AND list_cost IS NOT NULL)",
                        name="ck_supplier_price_row_candidate"),
    )

    batch_id = Column(Uuid, ForeignKey("supplier_price_batches.id"), primary_key=True)
    line_number = Column(Integer, primary_key=True)
    code = Column(String(120))
    description = Column(String(500))
    raw_price = Column(String(60))
    list_cost = Column(Numeric(18, 2))
    state = Column(String(10), nullable=False)
    error = Column(String(360))


class SupplierPriceWorkbook(Base):
    __tablename__ = "supplier_price_workbooks"

    sha256 = Column(String(64), primary_key=True)
    content = Column(LargeBinary, nullable=False)


class SupplierPricePart(Base):
    __tablename__ = "supplier_price_parts"

    download_id = Column(BigInteger, ForeignKey("supplier_price_downloads.id"), primary_key=True)
    number = Column(Integer, primary_key=True)
    partial = Column(Boolean, nullable=False)
    batch_id = Column(Uuid, ForeignKey("supplier_price_batches.id"), nullable=False)


class SupplierPriceDownload(Base):
    __tablename__ = "supplier_price_downloads"
    __table_args__ = (
        CheckConstraint(
            "state IN ('imported', 'unchanged', 'authentication_required', 'format_changed', "
            "'download_error', 'configuration_error')", name="ck_supplier_price_download_state",
        ),
        Index("ix_supplier_price_download_supplier", "supplier_id", "id"),
    )

    id = Column(BigInteger, primary_key=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    batch_id = Column(Uuid, ForeignKey("supplier_price_batches.id"))
    xls_sha256 = Column(String(64), ForeignKey("supplier_price_workbooks.sha256"))
    xls_filename = Column(String(200))
    list_date = Column(Date)
    parts = relationship(SupplierPricePart, order_by=SupplierPricePart.number)
    attempted_at = Column(DateTime(timezone=True), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=False)
    state = Column(String(24), nullable=False)
    message = Column(String(150), nullable=False)


class SupplierCostRevision(Base):
    __tablename__ = "supplier_cost_revisions"
    __table_args__ = (
        UniqueConstraint("supplier_id", "code", "valid_from", name="uq_supplier_cost_revision_date"),
        ForeignKeyConstraint(
            ("batch_id", "line_number"), ("supplier_price_rows.batch_id", "supplier_price_rows.line_number"),
            name="fk_supplier_cost_revision_row",
        ),
        CheckConstraint("conversion > 0", name="ck_supplier_cost_conversion"),
        CheckConstraint("discount_pct >= 0 AND discount_pct < 100 AND freight >= 0", name="ck_supplier_cost_adjustments"),
        CheckConstraint(
            "(vat_mode = 'none' AND vat_pct = 0 AND vat_recoverable = false) OR "
            "(vat_mode IN ('added', 'included') AND vat_pct > 0 AND vat_pct <= 100)",
            name="ck_supplier_cost_vat",
        ),
    )

    id = Column(Integer, primary_key=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    code = Column(String(120), nullable=False)
    valid_from = Column(Date, nullable=False)
    product_id = Column(Integer, ForeignKey("restock_products.id"), nullable=False)
    sale_unit = Column(String(20), nullable=False)
    conversion = Column(Numeric(15, 6), nullable=False)
    discount_pct = Column(Numeric(7, 4), nullable=False)
    vat_mode = Column(String(10), nullable=False)
    vat_pct = Column(Numeric(7, 4), nullable=False)
    vat_recoverable = Column(Boolean, nullable=False)
    freight = Column(Numeric(18, 2), nullable=False)
    batch_id = Column(Uuid, nullable=False)
    line_number = Column(Integer, nullable=False)
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class SupplierMarkupRevision(Base):
    __tablename__ = "supplier_markup_revisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ("batch_id", "line_number"), ("supplier_price_rows.batch_id", "supplier_price_rows.line_number"),
            name="fk_supplier_markup_revision_row",
        ),
        CheckConstraint("markup_pct >= 0 AND previous_pct >= 0 AND markup_pct <> previous_pct",
                        name="ck_supplier_markup_change"),
        Index("ix_supplier_markup_product_date", "product_id", "valid_from", "id"),
    )

    id = Column(BigInteger, primary_key=True)
    product_id = Column(Integer, ForeignKey("restock_products.id"), nullable=False)
    cost_revision_id = Column(Integer, ForeignKey("supplier_cost_revisions.id"), nullable=False)
    batch_id = Column(Uuid, nullable=False)
    line_number = Column(Integer, nullable=False)
    markup_pct = Column(Numeric(7, 4), nullable=False)
    previous_pct = Column(Numeric(7, 4), nullable=False)
    valid_from = Column(Date, nullable=False)
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class SupplierPriceDecision(Base):
    __tablename__ = "supplier_price_decisions"
    __table_args__ = (
        UniqueConstraint("batch_id", "line_number", name="uq_supplier_price_decision_row"),
        ForeignKeyConstraint(
            ("batch_id", "line_number"), ("supplier_price_rows.batch_id", "supplier_price_rows.line_number"),
            name="fk_supplier_price_decision_row",
        ),
        CheckConstraint(
            "(state = 'approved' AND product_id IS NOT NULL AND cost_revision_id IS NOT NULL "
            "AND effective_cost > 0 AND effective_cost IS NOT NULL AND expected_price IS NOT NULL "
            "AND expected_price >= 0 AND approved_price > 0 AND approved_price IS NOT NULL AND reason IS NULL) "
            "OR (state = 'discarded' AND effective_cost IS NULL AND expected_price IS NULL "
            "AND approved_price IS NULL AND reason IS NOT NULL AND length(trim(reason)) > 0)",
            name="ck_supplier_price_decision_state",
        ),
        Index("ix_supplier_price_decision_product_date", "product_id", "list_date"),
    )

    id = Column(Uuid, primary_key=True)
    batch_id = Column(Uuid, nullable=False)
    line_number = Column(Integer, nullable=False)
    state = Column(String(10), nullable=False)
    list_date = Column(Date, nullable=False)
    product_id = Column(Integer, ForeignKey("restock_products.id"))
    cost_revision_id = Column(Integer, ForeignKey("supplier_cost_revisions.id"))
    effective_cost = Column(Numeric)
    expected_price = Column(Numeric(12, 0))
    approved_price = Column(Numeric(12, 0))
    reason = Column(String(300))
    snapshot = Column(JSON, nullable=False)
    decided_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    decided_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class SupplierPricePublication(Base):
    __tablename__ = "supplier_price_publications"
    __table_args__ = (
        Index("ix_supplier_price_publication_queue", "retry_at", "id", postgresql_where=text("finished_at IS NULL")),
    )

    id = Column(Uuid, primary_key=True)
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    sent_at = Column(DateTime(timezone=True))
    attempts = Column(Integer, nullable=False, default=0)
    retry_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at = Column(DateTime(timezone=True))
    last_error = Column(String(200))
    receipt = Column(JSON(none_as_null=True))


class SupplierPriceOperation(Base):
    __tablename__ = "supplier_price_operations"
    __table_args__ = (
        Index("ix_supplier_price_operation_decision", "decision_id", "id"),
        UniqueConstraint("publication_id", "product_external_id", name="uq_supplier_price_operation_product"),
        CheckConstraint("product_external_id > 0 AND expected_price BETWEEN 0 AND 999999999999 "
                        "AND new_price BETWEEN 1 AND 999999999999", name="ck_supplier_price_operation_values"),
    )

    id = Column(BigInteger, primary_key=True)
    operation_id = Column(Uuid, nullable=False, unique=True)
    decision_id = Column(Uuid, ForeignKey("supplier_price_decisions.id"))
    publication_id = Column(Uuid, ForeignKey("supplier_price_publications.id"), nullable=False)
    product_external_id = Column(BigInteger, nullable=False)
    expected_price = Column(BigInteger, nullable=False)
    expected_revision = Column(String(64), nullable=False)
    new_price = Column(BigInteger, nullable=False)

class SupplierIgnoredCode(Base):
    __tablename__ = "supplier_ignored_codes"
    __table_args__ = (
        ForeignKeyConstraint(
            ("batch_id", "line_number"), ("supplier_price_rows.batch_id", "supplier_price_rows.line_number"),
            name="fk_ignored_code_row",
        ),
    )

    supplier_id = Column(Integer, ForeignKey("suppliers.id"), primary_key=True)
    code = Column(String(120), primary_key=True)
    ignored = Column(Boolean, nullable=False)
    batch_id = Column(Uuid, nullable=False)
    line_number = Column(Integer, nullable=False)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class SupplierDraft(Base):
    __tablename__ = "supplier_drafts"
    __table_args__ = (
        ForeignKeyConstraint(["batch_id", "line_number"],
                             ["supplier_price_rows.batch_id", "supplier_price_rows.line_number"]),
        UniqueConstraint("batch_id", "line_number", name="uq_supplier_draft_row"),
        CheckConstraint("state IN ('pending','created','existing','conflict')", name="ck_supplier_draft_state"),
    )

    id = Column(Uuid, primary_key=True)
    batch_id = Column(Uuid, nullable=False)
    line_number = Column(Integer, nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    payload = Column(JSON, nullable=False)
    factor = Column(Numeric(15, 6), nullable=False)
    state = Column(String(10), nullable=False, default="pending")
    dys_id = Column(BigInteger)


class ReceivedOrder(Base):
    __tablename__ = "supplier_orders_received"
    __table_args__ = (UniqueConstraint("supplier_id", "number"),)

    id = Column(Uuid, primary_key=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    number = Column(String(40))
    order_date = Column(Date, nullable=False)
    batch_id = Column(Uuid, ForeignKey("supplier_price_batches.id"))
    saved_by = Column(Integer, ForeignKey("users.id"))
    saved_at = Column(DateTime(timezone=True), nullable=False)


class ReceivedOrderLine(Base):
    __tablename__ = "supplier_order_received_lines"
    __table_args__ = (
        CheckConstraint("sale_price > 0", name="ck_received_sale_price"),
        CheckConstraint("parent_position < position", name="ck_received_parent"),
        ForeignKeyConstraint(["order_id", "parent_position"],
                             ["supplier_order_received_lines.order_id", "supplier_order_received_lines.position"],
                             name="fk_received_parent"),
    )

    parent_position = Column(Integer)
    short_name = Column(String(40))

    order_id = Column(Uuid, ForeignKey("supplier_orders_received.id"), primary_key=True)
    position = Column(Integer, primary_key=True)
    code = Column(String(120), nullable=False)
    name = Column(String(500), nullable=False)
    quantity = Column(String(200), nullable=False)
    sale_unit = Column(String(60), nullable=False)
    sale_price = Column(BigInteger)
    # Unidad del precio vigente: una propuesta puede cambiar sale_unit.
    price_unit = Column(String(60))
    cost = Column(Numeric(18, 2))
    vat_included = Column(Boolean, nullable=False, server_default="false")
    vat_pct = Column(Numeric(7, 4), nullable=False, server_default="21")
    factor = Column(Numeric(12, 3), nullable=False, server_default="1")
    markup = Column(Numeric(7, 4), nullable=False, server_default="40")
    proposed = Column(BigInteger)
    version = Column(Uuid, nullable=False, server_default=text("gen_random_uuid()"))
    operation_id = Column(Uuid, ForeignKey("supplier_price_operations.operation_id"))
    name_key = Column(Text)
    changed_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    product_id = Column(Integer, ForeignKey("restock_products.id"))
