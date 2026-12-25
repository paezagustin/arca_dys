"""Formatos de intercambio compartidos por ARCA y los clientes del POS."""

import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic.json_schema import models_json_schema


Id = Annotated[str, StringConstraints(
    pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)]
AccountId = Annotated[int, Field(gt=0, le=2_147_483_647)]
Sequence = Annotated[int, Field(ge=1, le=2_147_483_647)]
Counter = Annotated[int, Field(ge=0, le=2_147_483_647)]
Quantity = Annotated[int, Field(ge=1, le=999_999_999)]
Money = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,15})\.[0-9]{2}$")]
SignedMoney = Annotated[str, StringConstraints(
    pattern=r"^((0|-?[1-9][0-9]*)\.[0-9]{2}|-0\.(0[1-9]|[1-9][0-9]))$"
)]
WholePesos = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,15}\.00$")]
Balance = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]*)\.00$")]
Reference = Annotated[str, StringConstraints(min_length=1, max_length=160)]
Description = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Phone = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{9}$")]
CatalogPresentationId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
CatalogRevision = Annotated[str, StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
RestockQuantity = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,8})(\.[0-9]{1,3})?$")]
CENT = Decimal("0.01")
PESO = Decimal("1")


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Command(ContractModel):
    operation_id: Id
    station_id: Id
    operator_id: Id
    occurred_at: AwareDatetime


class WithShift(Command):
    shift_id: Id


class Line(ContractModel):
    description: Description
    amount: Money


class UnitLine(Line):
    kind: Literal["unit"]
    presentation_id: Reference
    units: Quantity
    reference_price: Money

    @model_validator(mode="after")
    def check_amount(self):
        if Decimal(self.amount) != Decimal(self.reference_price) * self.units:
            raise ValueError("line_amount_mismatch")
        return self


class WeightLine(Line):
    kind: Literal["weight"]
    presentation_id: Reference
    net_grams: Quantity
    price_basis_grams: Quantity
    reference_price: Money

    @model_validator(mode="after")
    def check_amount(self):
        amount = Decimal(self.reference_price) * self.net_grams / self.price_basis_grams
        # Mostral cobra las pesadas al peso entero; las ventas anteriores conservan el centavo.
        if Decimal(self.amount) not in {amount.quantize(CENT, rounding=ROUND_HALF_UP),
                                        amount.quantize(PESO, rounding=ROUND_HALF_UP)}:
            raise ValueError("line_amount_mismatch")
        return self


class OpenLine(Line):
    kind: Literal["open"]
    category: Description


class Cash(ContractModel):
    method: Literal["cash"]
    amount: Money
    tendered: Money
    change: Money

    @model_validator(mode="after")
    def check_change(self):
        if Decimal(self.tendered) - Decimal(self.change) != Decimal(self.amount):
            raise ValueError("cash_change_mismatch")
        return self


class Electronic(ContractModel):
    model_config = ConfigDict(json_schema_extra={
        "if": {"properties": {"method": {"const": "mercado_pago"}}},
        "then": {"required": ["confirmation_reference"], "properties": {
            "status": {"const": "confirmed"}, "confirmation_reference": {"pattern": r"\S"},
        }},
    })
    method: Literal["transfer", "debit", "credit_card", "mercado_pago"]
    status: Literal["confirmed", "declared"]
    amount: Money
    confirmation_reference: Annotated[str, StringConstraints(max_length=160)] = ""

    @property
    def declared_by_cashier(self):
        # Los puestos anteriores envían "confirmed". Conservar el comando
        # original para que puedan conciliar una respuesta perdida.
        return self.method in ("transfer", "debit", "credit_card")

    @model_validator(mode="after")
    def check_evidence(self):
        if not self.declared_by_cashier and (self.status != "confirmed" or not self.confirmation_reference.strip()):
            raise ValueError("electronic_unverified")
        return self


class OnAccount(ContractModel):
    method: Literal["on_account"]
    amount: WholePesos


SaleLine = Annotated[UnitLine | WeightLine | OpenLine, Field(discriminator="kind")]
Payment = Annotated[Cash | Electronic | OnAccount, Field(discriminator="method")]
Collection = Annotated[Cash | Electronic, Field(discriminator="method")]


def validate_payments(payments, total):
    amounts = [Decimal(payment.amount) for payment in payments]
    if any(amount <= 0 for amount in amounts) or sum(amounts) != Decimal(total):
        raise ValueError("payment_total_mismatch")
    methods = [payment.method for payment in payments if not isinstance(payment, Electronic)]
    if len(methods) != len(set(methods)):
        raise ValueError("duplicate_payment")
    references = [(payment.method, payment.confirmation_reference) for payment in payments
                  if isinstance(payment, Electronic) and not payment.declared_by_cashier]
    if len(references) != len(set(references)):
        raise ValueError("duplicate_payment")


class SaleCommand(WithShift):
    offline_authorization_id: Id | None = Field(default=None, exclude_if=lambda value: value is None)
    offline: bool = Field(default=False, exclude_if=lambda value: not value)
    station_sale_seq: Sequence
    catalog_revision: Reference
    customer_id: AccountId | None = None
    currency: Literal["ARS"]
    total: Money
    lines: Annotated[list[SaleLine], Field(min_length=1, max_length=200)]
    payments: Annotated[list[Payment], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def check_distribution(self):
        if sum(Decimal(line.amount) for line in self.lines) != Decimal(self.total):
            raise ValueError("sale_total_mismatch")
        validate_payments(self.payments, self.total)
        has_credit = any(isinstance(p, OnAccount) for p in self.payments)
        if self.offline and (not has_credit or any(isinstance(p, Electronic) for p in self.payments)):
            raise ValueError("invalid_request")
        if self.customer_id is None and has_credit:
            raise ValueError("customer_required")
        return self


class OpenShiftCommand(Command):
    cash_register_id: Id
    opening_cash: Money


class CashMovementCommand(WithShift):
    kind: Literal["deposit", "withdrawal"]
    amount: Money
    reason: Description
    expense_id: AccountId | None = None

    @model_validator(mode="after")
    def check_movement(self):
        if (Decimal(self.amount) <= 0 or not self.reason.strip() or "\x00" in self.reason
                or (self.expense_id is not None and self.kind != "withdrawal")):
            raise ValueError("invalid_cash_movement")
        return self


class CreateSupplierCommand(Command):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150, pattern=r"^[^\x00-\x1f]+$")]


class SupplierPaymentCommand(WithShift):
    supplier_id: AccountId | Id | None = None
    amount: WholePesos
    expense_type: Literal["white", "black"]
    payment_method: Literal["cash", "transfer", "mercado_pago", "debit"]
    receipt_number: Annotated[str, StringConstraints(max_length=80, pattern=r"^[^\x00-\x1f]*$")] = ""
    description: Annotated[str, StringConstraints(max_length=200, pattern=r"^[^\x00-\x1f]*$")] = ""


class CorrectPaymentCommand(SupplierPaymentCommand):
    """Valores completos del pago corregido. shift_id es el turno del pago, abierto o cerrado."""
    payment_id: Id


class VoidPaymentCommand(WithShift):
    payment_id: Id


class SupplierItem(ContractModel):
    id: AccountId
    name: str
    alias: str | None


class SupplierList(ContractModel):
    version: CatalogRevision
    generated_at: AwareDatetime
    items: list[SupplierItem]


class SupplierPaymentItem(ContractModel):
    payment_id: Id
    shift_id: Id
    business_date: date
    supplier_id: AccountId | None
    active: bool
    name: str
    amount: Money
    payment_method: Literal["cash", "transfer", "mercado_pago", "debit"]
    expense_type: Literal["white", "black"]
    description: str
    receipt_number: str | None
    occurred_at: AwareDatetime


class SupplierPaymentState(ContractModel):
    shift_id: Id | None
    expected_cash: SignedMoney | None
    items: list[SupplierPaymentItem]


class SupplierPaymentHistory(ContractModel):
    items: list[SupplierPaymentItem]
    next_cursor: AccountId | None


class StationCheckpoint(ContractModel):
    station_id: Id
    last_sale_seq: Counter


class CheckpointCommand(WithShift):
    last_sale_seq: Counter
    pending_operations: Counter


class CatalogStatusReport(ContractModel):
    report_seq: Sequence
    observed_at: AwareDatetime
    catalog_revision: CatalogRevision | None
    applied_at: AwareDatetime | None
    pending_sales: Counter
    pending_labels: Counter

    @model_validator(mode="after")
    def check_application_time(self):
        if (self.catalog_revision is None) != (self.applied_at is None):
            raise ValueError("catalog_revision_and_applied_at_required_together")
        if self.applied_at is not None and self.applied_at > self.observed_at:
            raise ValueError("catalog_application_after_observation")
        return self


class CatalogStatusReceipt(ContractModel):
    report_seq: Sequence
    received_at: AwareDatetime


class CloseShiftCommand(WithShift):
    counted_cash: Money
    stations: Annotated[list[StationCheckpoint], Field(min_length=1)]

    @model_validator(mode="after")
    def check_stations(self):
        if len({station.station_id for station in self.stations}) != len(self.stations):
            raise ValueError("duplicate_station")
        return self


class CreateCustomerCommand(Command):
    offline: bool = Field(default=False, exclude_if=lambda value: not value)
    name: Annotated[str, StringConstraints(min_length=1, max_length=150)]
    alias: Annotated[str, StringConstraints(max_length=80)] = ""
    phone: Phone | None = None


class CreditPaymentCommand(WithShift):
    offline: bool = Field(default=False, exclude_if=lambda value: not value)
    customer_id: AccountId
    amount: WholePesos
    payments: Annotated[list[Collection], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def check_distribution(self):
        validate_payments(self.payments, self.amount)
        if self.offline and any(p.method != "cash" for p in self.payments):
            raise ValueError("invalid_request")
        return self


class RestockNoticeCommand(Command):
    presentation_id: CatalogPresentationId
    quantity: RestockQuantity | None = None
    notes: Annotated[str, StringConstraints(max_length=1000)] = ""


OperationType = Literal["sale", "open_shift", "cash_movement", "close_shift", "create_customer", "credit_payment",
                        "cash_checkpoint", "sale_correction", "restock_notice", "create_supplier",
                        "supplier_payment", "correct_payment", "void_payment"]


class Receipt(ContractModel):
    operation_id: Id
    operation_type: OperationType
    resource_id: Id | AccountId
    received_at: AwareDatetime


class RestockNotice(ContractModel):
    receipt: Receipt
    presentation_id: CatalogPresentationId
    status: Literal["pending", "ordered", "received", "cancelled"]
    quantity: RestockQuantity | None
    has_supplier: bool
    product_available: bool
    order_id: AccountId | None


class SaleRecord(ContractModel):
    sale: SaleCommand
    received_at: AwareDatetime
    business_date: date
    credit_movement_id: AccountId | None


class MPPaymentStatus(ContractModel):
    reference: Reference
    amount: Money
    state: Literal["unknown", "mismatch", "linked", "approved", "pending", "authorized", "in_process",
                   "in_mediation", "rejected", "cancelled", "refunded", "charged_back", "partially_refunded"]


class SalePayments(ContractModel):
    items: list[MPPaymentStatus]


class SaleInvoice(ContractModel):
    sale_id: Id
    total: Money
    state: Literal["not_requested", "queued", "sending", "uncertain", "check_queued", "retry_queued",
                   "prepared", "rejected", "authorized"]
    request_id: Id | None
    pdf_path: str | None
    message: str | None


class CorrectionLine(ContractModel):
    line_no: Annotated[int, Field(ge=1, le=200)]
    quantity: Quantity


class CorrectionAllocation(ContractModel):
    payment_no: Annotated[int, Field(ge=1, le=20)]
    amount: Money
    credit_payment_id: Id | None = None


class SaleCorrectionCommand(WithShift):
    sale_id: Id
    kind: Literal["void", "return"]
    reason: Description
    lines: Annotated[list[CorrectionLine], Field(min_length=1, max_length=200)]
    allocations: Annotated[list[CorrectionAllocation], Field(max_length=40)]

    @model_validator(mode="after")
    def check_correction(self):
        if not self.reason.strip() or "\x00" in self.reason or self.sale_id == self.operation_id:
            raise ValueError("invalid_correction")
        if len({line.line_no for line in self.lines}) != len(self.lines):
            raise ValueError("invalid_correction")
        if (len({(part.payment_no, part.credit_payment_id) for part in self.allocations}) != len(self.allocations)
                or any(Decimal(part.amount) <= 0 for part in self.allocations)):
            raise ValueError("invalid_correction")
        return self


class CorrectedLine(CorrectionLine):
    amount: Money


class SaleCorrection(ContractModel):
    correction: SaleCorrectionCommand
    received_at: AwareDatetime
    lines: list[CorrectedLine]
    total: Money
    cash_refund: Money
    mp_refund: Money
    debt_reduction: Money
    credit_movement_id: AccountId | None
    fiscal_request_id: Id | None
    fiscal_invoice_id: AccountId | None
    related_invoice_ids: list[AccountId]
    fiscal_review_required: bool


class CorrectionOptions(ContractModel):
    sale: SaleCommand
    remaining_lines: list[CorrectionLine]
    remaining_payments: list[CorrectionAllocation]
    can_void: bool


class SaleCorrections(ContractModel):
    items: list[SaleCorrection]
    next_cursor: Id | None


class CashShift(ContractModel):
    shift_id: Id
    cash_register_id: Id
    opened_at: AwareDatetime
    business_date: date
    status: Literal["open", "closed"]
    opening_cash: Money
    expected_cash: SignedMoney
    counted_cash: Money | None
    difference: SignedMoney | None


class CashTotals(ContractModel):
    sales_net: SignedMoney
    voids: SignedMoney
    returns: SignedMoney
    cash_refunds: SignedMoney
    mp_refunds: SignedMoney
    debt_reductions: SignedMoney
    cash_sales: SignedMoney
    electronic_sales: SignedMoney
    new_debt: SignedMoney
    debt_collections: SignedMoney
    cash_collections: SignedMoney
    electronic_collections: SignedMoney
    deposits: SignedMoney
    withdrawals: SignedMoney
    supplier_withdrawals: SignedMoney
    late_sales: SignedMoney
    late_cash: SignedMoney


class CashStationReport(ContractModel):
    station_id: Id
    name: str
    last_sale_seq: Counter
    sequence_has_gaps: bool
    confirmed_sale_seq: Counter | None
    pending_operations: Counter | None
    totals: CashTotals


class CashOperatorReport(ContractModel):
    operator_id: Id
    username: str
    totals: CashTotals


class MethodTotals(ContractModel):
    gross: SignedMoney
    tickets: Counter
    sales: dict[str, SignedMoney]
    collections: dict[str, SignedMoney]


class ShiftEvent(ContractModel):
    time: str
    station: str
    kind: Literal["deposit", "withdrawal", "supplier_payment", "void", "return"]
    amount: SignedMoney
    reason: str
    supplier: str | None
    method: str | None
    sale_id: Id | None = None


class ClosingDetail(ContractModel):
    total: MethodTotals
    stations: dict[Id, MethodTotals]
    movements: list[ShiftEvent]
    corrections: list[ShiftEvent]
    cash_at_close: SignedMoney


class CashShiftReport(ContractModel):
    closing: ClosingDetail | None = Field(default=None, exclude_if=lambda value: value is None)
    shift: CashShift
    closed_at: AwareDatetime | None
    closed_by: str | None
    totals: CashTotals
    stations: list[CashStationReport]
    operators: list[CashOperatorReport]
    pending_late_sales: int


class CreditAccount(ContractModel):
    creation_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    customer_id: AccountId
    name: Description
    alias: str
    phone: Phone | None
    balance: Balance
    version: Sequence


class CreditMovement(ContractModel):
    movement_id: AccountId
    account_seq: Sequence
    kind: Literal["opening", "purchase", "payment", "reversal"]
    delta: SignedMoney
    business_date: date
    operation_id: Id | None
    sale_id: Id | None


class CreditAccounts(ContractModel):
    items: list[CreditAccount]
    next_cursor: Reference | None


class CreditMovements(ContractModel):
    items: list[CreditMovement]
    next_cursor: Reference | None


class ExpiryItem(ContractModel):
    name: str
    presentation: str
    expires_on: date
    days: Annotated[int, Field(le=15)]
    lot: str


class ExpiryList(ContractModel):
    days_limit: Literal[15]
    total: Annotated[int, Field(ge=0)]
    items: Annotated[list[ExpiryItem], Field(max_length=100)]


class ExpirySummary(ContractModel):
    presentation_id: CatalogPresentationId
    count: Annotated[int, Field(ge=0)]
    expires_on: date | None
    days: int | None


class QrCommand(ContractModel):
    request_id: Id
    shift_id: Id
    amount: Money

    @model_validator(mode="after")
    def positive_amount(self):
        if Decimal(self.amount) <= 0:
            raise ValueError("invalid_request")
        return self


class QrStatus(ContractModel):
    enabled: bool
    reason: str | None


class QrOrder(ContractModel):
    request_id: Id
    amount: Money
    state: Literal["creating", "waiting", "verifying", "approved", "canceled", "expired", "failed", "review"]
    reference: Reference | None
    expires_at: AwareDatetime | None
    message: str | None


class Error(ContractModel):
    code: Literal[
        "invalid_request", "line_amount_mismatch", "sale_total_mismatch", "payment_total_mismatch",
        "cash_change_mismatch", "duplicate_payment", "customer_required", "invalid_cash_movement",
        "duplicate_station", "authentication_required", "forbidden", "not_found",
        "operation_id_conflict", "operation_in_progress", "shift_conflict", "reconciliation_required",
        "customer_conflict", "insufficient_balance", "electronic_unverified", "temporarily_unavailable",
        "billing_conflict", "billing_amount_invalid", "invalid_correction", "product_unavailable", "report_seq_conflict",
        "qr_busy", "qr_unavailable", "idempotency_conflict",
    ]
    message: Description


REQUESTS = {
    "qr": QrCommand,
    "create_supplier": CreateSupplierCommand,
    "supplier_payment": SupplierPaymentCommand,
    "correct_payment": CorrectPaymentCommand,
    "void_payment": VoidPaymentCommand,
    "sale": SaleCommand,
    "open_shift": OpenShiftCommand,
    "cash_movement": CashMovementCommand,
    "close_shift": CloseShiftCommand,
    "cash_checkpoint": CheckpointCommand,
    "catalog_status": CatalogStatusReport,
    "create_customer": CreateCustomerCommand,
    "credit_payment": CreditPaymentCommand,
    "sale_correction": SaleCorrectionCommand,
    "restock_notice": RestockNoticeCommand,
}


def contract_schema():
    public_models = (*REQUESTS.values(), Receipt, RestockNotice, SaleRecord, MPPaymentStatus, SalePayments, SaleInvoice,
                     QrOrder, QrStatus, SaleCorrection, SaleCorrections, CorrectionOptions,
                     CashShift, CashShiftReport, SupplierList, SupplierPaymentState, SupplierPaymentHistory, CatalogStatusReceipt, CreditAccount,
                     CreditAccounts, CreditMovements, ExpiryList, ExpirySummary, Error)
    _, schema = models_json_schema(
        [(model, "validation") for model in public_models],
        title="ARCA DyS · Mostral POS v1",
    )
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}


if __name__ == "__main__":
    print(json.dumps(contract_schema(), indent=2, ensure_ascii=True))
