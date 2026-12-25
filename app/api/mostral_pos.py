import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.invoice import invoice_pdf_response
from app.core.database import get_db
from app.core.mostral_pos import PREFIX
from app.models.billing import utcnow
from app.models.mostral_pos import PosStation
from app.services import mostral_pos_backups as backups
from app.services import mostral_pos_qr as qr
from app.models.invoice import Invoice
from app.services import expiries, mostral_pos_expenses as expenses
from app.services.billing import BillingConflict, BillingService, get_billing_service
from app.services.mostral_pos_access import (
    AccessDenied, Permission, Principal, authenticate_session, authenticate_station, end_session, start_session,
)
from app.services.mostral_pos_cash import (
    PosCashError, close_shift, confirm_operation, open_shift, read_receipt, read_shift, record_checkpoint,
    record_movement, require_cash_read, session_drawer,
)
from app.services.mostral_pos_catalog import read_catalog_status, record_catalog_status
from app.services.mostral_pos_corrections import correction_history, correction_options, record_correction
from app.services.mostral_pos_credits import collect_credit, read_account, read_movements, register_customer, search_accounts
from app.services.mostral_pos_billing import invoice_request, invoice_status
from app.services.mostral_pos_payments import lookup_mp_payment, sale_mp_payments
from app.services.mostral_pos_report import read_report
from app.services.mostral_pos_restock import notice_state, register_notice
from app.services.mostral_pos_sales import prepare_sale, read_sale, record_sale
from contracts.mostral_pos.v1.models import (
    CreateSupplierCommand, SupplierList, SupplierPaymentCommand, CorrectPaymentCommand, SupplierPaymentHistory, SupplierPaymentState, VoidPaymentCommand,
    AccountId, CashMovementCommand, CashShift, CashShiftReport, CatalogStatusReceipt, CatalogStatusReport,
    CatalogPresentationId, CheckpointCommand, CloseShiftCommand, CreateCustomerCommand, ExpiryList, ExpirySummary,
    CorrectionOptions, CreditAccount, CreditAccounts, CreditMovements, CreditPaymentCommand, Id, Money,
    MPPaymentStatus, OnAccount, OpenShiftCommand, Receipt, Reference, SaleCommand, SaleCorrectionCommand,
    QrCommand, QrOrder, QrStatus,
    SaleCorrections, SaleInvoice, SalePayments, SaleRecord, RestockNotice, RestockNoticeCommand,
)

router = APIRouter(prefix=PREFIX)
logger = logging.getLogger(__name__)
COMMAND_ERRORS = {
    "electronic_unverified": "Ingresá el número de operación de Mercado Pago.",
    "invalid_cash_movement": "Revisá el importe y el motivo del movimiento.",
    "line_amount_mismatch": "Un importe no coincide con el precio y la cantidad de la línea.",
    "sale_total_mismatch": "El total no coincide con la suma de las líneas.",
    "payment_total_mismatch": "Los componentes del cobro deben ser positivos y sumar el total.",
    "cash_change_mismatch": "El efectivo entregado menos el vuelto debe coincidir con el importe en efectivo.",
    "duplicate_payment": "Hay un componente de cobro repetido.",
    "customer_required": "La parte fiada requiere una cuenta.",
    "duplicate_station": "Cada puesto debe aparecer una sola vez en el cierre.",
    "invalid_correction": "Revisá el motivo y los componentes de la corrección.",
}


def error_response(status, code, message):
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse({"code": code, "message": message}, status_code=status, headers=headers)


async def access_error(_request, error: AccessDenied):
    # Only server-derived IDs and fixed reasons. No body, URL, headers or credentials.
    logger.warning("Mostral POS denegado | motivo=%s | puesto=%s | operador=%s | permiso=%s",
                   error.reason, error.station_id, error.operator_id, error.permission)
    if error.status == 403:
        return error_response(403, "forbidden", "La operación no está autorizada.")
    return error_response(401, "authentication_required", "Se requieren credenciales válidas de puesto y operador.")


async def cash_error(_request, error: PosCashError):
    return error_response(error.status, error.code, str(error))


def _single_header(request, name):
    values = request.headers.getlist(name)
    return values[0] if len(values) == 1 else None


def _station_token(request):
    return _single_header(request, "x-mostral-station-token")


def _operator_token(request):
    authorization = _single_header(request, "authorization") or ""
    scheme, _, value = authorization.partition(" ")
    return value if scheme.lower() == "bearer" else None


def _authenticate(request, db, *, for_logout=False):
    station = authenticate_station(db, _station_token(request))
    return authenticate_session(db, station, _operator_token(request), for_logout=for_logout)


def authenticated_pos(request: Request, db: Session = Depends(get_db)) -> Principal:
    return _authenticate(request, db)


def require_permission(permission: Permission):
    def dependency(principal: Principal = Depends(authenticated_pos)) -> Principal:
        principal.require(permission)
        return principal

    return dependency


def json_command(model):
    async def parse(request: Request):
        # The shared contract validates wire JSON, including RFC 3339 timestamps.
        try:
            return model.model_validate_json(await request.body())
        except ValidationError as exc:
            for error in exc.errors(include_input=False):
                code = str(error.get("ctx", {}).get("error"))
                if code in COMMAND_ERRORS:
                    raise PosCashError(422, code, COMMAND_ERRORS[code]) from None
                location = error["loc"]
                if location[:1] == ("payments",) and location[-1] == "status":
                    raise PosCashError(422, "electronic_unverified", "El cobro electrónico no está confirmado.") from None
            raise PosCashError(422, "invalid_request", "Revisá los datos de la solicitud.") from None

    return parse


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Annotated[str, Field(min_length=1, max_length=80)]
    password: Annotated[SecretStr, Field(min_length=1, max_length=1024)]


class OfflineCash(BaseModel):
    supports_sale_origin: bool = True
    authorization_id: UUID
    valid_from: datetime
    valid_until: datetime


class ActiveCashShift(BaseModel):
    shift_id: UUID
    opened_at: datetime
    business_date: date


class SessionInfo(BaseModel):
    server_time: datetime
    station_expires_at: datetime
    last_sale_seq: int | None
    station_id: UUID
    operator_id: UUID
    expires_at: datetime
    permissions: list[Permission]
    offline_cash: OfflineCash | None
    cash_register_id: UUID | None
    active_cash_shift: ActiveCashShift | None


class LoginResult(SessionInfo):
    operator_token: str


def _session_info(db, principal):
    offline = None
    if principal.offline_cash_until is not None:
        offline = OfflineCash(authorization_id=principal.session_id, valid_from=principal.issued_at,
                              valid_until=principal.offline_cash_until)
    cash_register_id, shift = session_drawer(db, principal)
    active_shift = ActiveCashShift(shift_id=shift.id, opened_at=shift.opened_at,
                                   business_date=shift.business_date) if shift is not None else None
    return SessionInfo(server_time=utcnow(), station_expires_at=db.get(PosStation, principal.station_id).expires_at,
                       last_sale_seq=backups.last_sequence(db, principal.station_id, shift.id) if shift else None,
                       station_id=principal.station_id, operator_id=principal.operator_id,
                       expires_at=principal.expires_at, permissions=sorted(principal.permissions), offline_cash=offline,
                       cash_register_id=cash_register_id, active_cash_shift=active_shift)


@router.get("/backups")
def backup_station(request: Request, db: Session = Depends(get_db)):
    station = authenticate_station(db, _station_token(request))
    return {"station_id": station.id, "station_expires_at": station.expires_at, "server_time": utcnow()}


@router.post("/backups")
async def upload_backup(request: Request, db: Session = Depends(get_db)):
    token = _station_token(request)

    def verify():
        authenticate_station(db, token)
        db.rollback()  # No mantener el bloqueo durante la transferencia.

    await run_in_threadpool(verify)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > backups.MAX_SIZE:
            raise HTTPException(413, "La copia supera los 32 MiB.")
        data.extend(chunk)

    def save():
        station = authenticate_station(db, token, for_login=True)
        try:
            return backups.store_backup(db, station.id, bytes(data))
        except SQLAlchemyError:
            # Una excepción con parámetros SQL no debe exponer fragmentos de la copia.
            db.rollback()
            raise HTTPException(503, "No se pudo guardar la copia del puesto.") from None

    return await run_in_threadpool(save)


@router.post("/session", status_code=201)
def login(form: Login, request: Request, db: Session = Depends(get_db)) -> LoginResult:
    station = authenticate_station(db, _station_token(request), for_login=True)
    token, principal = start_session(db, station, form.username, form.password.get_secret_value())
    return LoginResult(**_session_info(db, principal).model_dump(), operator_token=token)


@router.get("/session")
def session_info(principal: Principal = Depends(authenticated_pos), db: Session = Depends(get_db)) -> SessionInfo:
    return _session_info(db, principal)


@router.delete("/session", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    end_session(db, _authenticate(request, db, for_logout=True))
    return Response(status_code=204)


@router.get("/catalog/status")
def get_catalog_status(principal: Principal = Depends(require_permission(Permission.SELL)),
                       db: Session = Depends(get_db)) -> CatalogStatusReceipt | None:
    return read_catalog_status(db, principal.station_id)


@router.put("/catalog/status")
def put_catalog_status(principal: Principal = Depends(require_permission(Permission.SELL)),
                       report: CatalogStatusReport = Depends(json_command(CatalogStatusReport)),
                       db: Session = Depends(get_db)) -> CatalogStatusReceipt:
    return record_catalog_status(db, principal.station_id, report)


@router.post("/cash-shifts", status_code=201)
def create_shift(response: Response, principal: Principal = Depends(require_permission(Permission.OPEN_CASH)),
                 command: OpenShiftCommand = Depends(json_command(OpenShiftCommand)),
                 db: Session = Depends(get_db)) -> Receipt:
    result, replay = confirm_operation(db, principal, command, "open_shift", open_shift)
    if replay:
        response.status_code = 200
    return result


@router.get("/cash-shifts/{shift_id}")
def get_cash_shift(shift_id: Id, principal: Principal = Depends(authenticated_pos),
                   db: Session = Depends(get_db)) -> CashShift:
    return read_shift(db, principal, shift_id)


@router.get("/cash-shifts/{shift_id}/report")
def get_cash_shift_report(shift_id: Id, detail: bool = False,
                          principal: Principal = Depends(require_permission(Permission.CLOSE_CASH)),
                          db: Session = Depends(get_db)) -> CashShiftReport:
    return read_report(db, shift_id, station_id=principal.station_id, detail=detail)


@router.post("/cash-shifts/{shift_id}/movements", status_code=201)
def add_shift_movement(shift_id: Id, response: Response,
                       principal: Principal = Depends(require_permission(Permission.MOVE_CASH)),
                       command: CashMovementCommand = Depends(json_command(CashMovementCommand)),
                       db: Session = Depends(get_db)) -> Receipt:
    if shift_id != command.shift_id:
        raise PosCashError(422, "invalid_request", "El turno del cuerpo debe coincidir con el de la ruta.")
    result, replay = confirm_operation(db, principal, command, "cash_movement", record_movement)
    if replay:
        response.status_code = 200
    return result


@router.get("/operations/{operation_id}")
def get_operation_receipt(operation_id: Id, principal: Principal = Depends(authenticated_pos),
                          db: Session = Depends(get_db)) -> Receipt:
    return read_receipt(db, principal, operation_id)


@router.post("/cash-shifts/{shift_id}/checkpoints", status_code=201)
def add_shift_checkpoint(shift_id: Id, response: Response, principal: Principal = Depends(authenticated_pos),
                         command: CheckpointCommand = Depends(json_command(CheckpointCommand)),
                         db: Session = Depends(get_db)) -> Receipt:
    require_cash_read(principal)
    if shift_id != command.shift_id:
        raise PosCashError(422, "invalid_request", "El turno del cuerpo debe coincidir con el de la ruta.")
    result, replay = confirm_operation(db, principal, command, "cash_checkpoint", record_checkpoint)
    if replay:
        response.status_code = 200
    return result


@router.post("/cash-shifts/{shift_id}/close", status_code=201)
def finish_cash_shift(shift_id: Id, response: Response,
                      principal: Principal = Depends(require_permission(Permission.CLOSE_CASH)),
                      command: CloseShiftCommand = Depends(json_command(CloseShiftCommand)),
                      db: Session = Depends(get_db)) -> Receipt:
    if shift_id != command.shift_id:
        raise PosCashError(422, "invalid_request", "El turno del cuerpo debe coincidir con el de la ruta.")
    result, replay = confirm_operation(db, principal, command, "close_shift", close_shift)
    if replay:
        response.status_code = 200
    return result


@router.post("/sales", status_code=201)
def create_sale(response: Response, principal: Principal = Depends(require_permission(Permission.SELL)),
                command: SaleCommand = Depends(json_command(SaleCommand)), db: Session = Depends(get_db)) -> Receipt:
    if any(isinstance(payment, OnAccount) for payment in command.payments):
        principal.require(Permission.SELL_ON_ACCOUNT)
    result, replay = confirm_operation(db, principal, command, "sale", record_sale, prepare=prepare_sale)
    if replay:
        response.status_code = 200
    return result


@router.get("/sales/{sale_id}")
def get_sale(sale_id: Id, principal: Principal = Depends(require_permission(Permission.SELL)),
             db: Session = Depends(get_db)) -> SaleRecord:
    return read_sale(db, principal, sale_id)


@router.get("/payments/qr/status")
def qr_status(principal: Principal = Depends(require_permission(Permission.SELL)),
              db: Session = Depends(get_db)) -> QrStatus:
    return qr.status(db, principal)


@router.post("/payments/qr", status_code=201)
def create_qr(response: Response, principal: Principal = Depends(require_permission(Permission.SELL)),
              command: QrCommand = Depends(json_command(QrCommand)), db: Session = Depends(get_db)) -> QrOrder:
    result, replay = qr.create(db, principal, command)
    if replay:
        response.status_code = 200
    return result


@router.get("/payments/qr/{request_id}")
def get_qr(request_id: Id, principal: Principal = Depends(require_permission(Permission.SELL)),
           db: Session = Depends(get_db)) -> QrOrder:
    return qr.read(db, principal, request_id)


@router.post("/payments/qr/{request_id}/cancel")
def cancel_qr(request_id: Id, principal: Principal = Depends(require_permission(Permission.SELL)),
              db: Session = Depends(get_db)) -> QrOrder:
    return qr.read(db, principal, request_id, cancel=True)


@router.get("/payments/mercado-pago", dependencies=[Depends(require_permission(Permission.SELL))])
def get_mp_payment(reference: Reference, amount: Money, db: Session = Depends(get_db)) -> MPPaymentStatus:
    return lookup_mp_payment(db, reference, Decimal(amount))


@router.get("/sales/{sale_id}/corrections/options")
def get_correction_options(sale_id: Id, principal: Principal = Depends(authenticated_pos),
                           db: Session = Depends(get_db)) -> CorrectionOptions:
    return correction_options(db, principal, sale_id)


@router.get("/sales/{sale_id}/corrections")
def get_corrections(sale_id: Id, cursor: Id | None = None, principal: Principal = Depends(authenticated_pos),
                    db: Session = Depends(get_db)) -> SaleCorrections:
    return correction_history(db, principal, sale_id, cursor)


@router.post("/sales/{sale_id}/corrections", status_code=201)
def create_correction(sale_id: Id, response: Response, principal: Principal = Depends(require_permission(Permission.VOID_SALE)),
                      command: SaleCorrectionCommand = Depends(json_command(SaleCorrectionCommand)),
                      db: Session = Depends(get_db)) -> Receipt:
    if sale_id != command.sale_id:
        raise PosCashError(422, "invalid_request", "La venta del cuerpo debe coincidir con la de la ruta.")
    receipt, replay = confirm_operation(db, principal, command, "sale_correction", record_correction)
    if replay:
        response.status_code = 200
    return receipt


@router.get("/sales/{sale_id}/payments")
def get_sale_payments(sale_id: Id, principal: Principal = Depends(require_permission(Permission.SELL)),
                      db: Session = Depends(get_db)) -> SalePayments:
    record = read_sale(db, principal, sale_id)
    return SalePayments(items=sale_mp_payments(db, sale_id, record.sale.payments))


@router.get("/sales/{sale_id}/invoice")
def get_sale_invoice(sale_id: Id, principal: Principal = Depends(require_permission(Permission.SELL)),
                     db: Session = Depends(get_db)) -> SaleInvoice:
    record = read_sale(db, principal, sale_id)
    return invoice_status(sale_id, record.sale.total, invoice_request(db, sale_id))


@router.post("/sales/{sale_id}/invoice")
def request_sale_invoice(sale_id: Id, principal: Principal = Depends(require_permission(Permission.SELL)),
                         db: Session = Depends(get_db), service: BillingService = Depends(get_billing_service)) -> SaleInvoice:
    principal.require(Permission.BILL_SALE)
    record = read_sale(db, principal, sale_id)
    previous = invoice_request(db, sale_id)
    if previous is not None:
        return invoice_status(sale_id, record.sale.total, previous)
    db.commit()
    try:
        service.issue(pos_sale_id=UUID(sale_id), enqueue=True)
    except BillingConflict as error:
        raise PosCashError(409, "billing_conflict", str(error)) from None
    except ValueError as error:
        raise PosCashError(422, "billing_amount_invalid", str(error)) from None
    return invoice_status(sale_id, record.sale.total, invoice_request(db, sale_id))


@router.post("/sales/{sale_id}/invoice/{action}")
def recover_sale_invoice(sale_id: Id, action: Literal["recover", "retry"],
                         principal: Principal = Depends(require_permission(Permission.SELL)),
                         db: Session = Depends(get_db), service: BillingService = Depends(get_billing_service)) -> SaleInvoice:
    principal.require(Permission.BILL_SALE)
    record = read_sale(db, principal, sale_id)
    request_id = invoice_request(db, sale_id, required=True).id
    db.commit()
    service.schedule(request_id, retry=action == "retry")
    return invoice_status(sale_id, record.sale.total, invoice_request(db, sale_id))


@router.get("/sales/{sale_id}/invoice/pdf")
def get_sale_invoice_pdf(sale_id: Id, principal: Principal = Depends(require_permission(Permission.SELL)),
                         db: Session = Depends(get_db)) -> Response:
    read_sale(db, principal, sale_id)
    request = invoice_request(db, sale_id, required=True)
    if request.invoice_id is None or request.state != "authorized":
        raise PosCashError(409, "billing_conflict", "El comprobante todavía no está disponible.")
    try:
        return invoice_pdf_response(db, db.get(Invoice, request.invoice_id))
    except HTTPException as error:
        raise PosCashError(error.status_code, "temporarily_unavailable", error.detail) from None


@router.post("/restock/needs", status_code=201)
def create_restock_notice(request: Request, response: Response,
                          principal: Principal = Depends(require_permission(Permission.REPORT_SHORTAGE)),
                          command: RestockNoticeCommand = Depends(json_command(RestockNoticeCommand)),
                          db: Session = Depends(get_db)) -> RestockNotice:
    fetch = getattr(request.app.state, "restock_product_fetch", None)

    def apply(db, _principal, command, _operation_id, _received_at):
        return register_notice(db, command, fetch)

    receipt, replay = confirm_operation(db, principal, command, "restock_notice", apply)
    if replay:
        response.status_code = 200
    return notice_state(db, receipt)


@router.get("/restock/needs/{operation_id}")
def get_restock_notice(operation_id: Id, principal: Principal = Depends(require_permission(Permission.REPORT_SHORTAGE)),
                       db: Session = Depends(get_db)) -> RestockNotice:
    receipt = read_receipt(db, principal, operation_id)
    if receipt.operation_type != "restock_notice":
        raise PosCashError(404, "not_found", "No encontramos ese aviso.")
    return notice_state(db, receipt)


@router.get("/expiries", dependencies=[Depends(require_permission(Permission.READ_EXPIRIES))])
def get_expiry_list(db: Session = Depends(get_db)) -> ExpiryList:
    return ExpiryList(**expiries.pos_alerts(db))


@router.get("/expiries/{presentation_id}", dependencies=[Depends(require_permission(Permission.READ_EXPIRIES))])
def get_expiries(presentation_id: CatalogPresentationId, db: Session = Depends(get_db)) -> ExpirySummary:
    return ExpirySummary(**expiries.pos_summary(db, presentation_id))


@router.get("/credit-customers", dependencies=[Depends(require_permission(Permission.READ_CREDIT))])
def get_credit_customers(q: str = Query("", max_length=150), cursor: str | None = Query(None, max_length=160),
                         db: Session = Depends(get_db)) -> CreditAccounts:
    return search_accounts(db, q, cursor)


@router.get("/credit-customers/{customer_id}", dependencies=[Depends(require_permission(Permission.READ_CREDIT))])
def get_credit_customer(customer_id: AccountId, db: Session = Depends(get_db)) -> CreditAccount:
    return read_account(db, customer_id)


@router.get("/credit-customers/{customer_id}/movements", dependencies=[Depends(require_permission(Permission.READ_CREDIT))])
def get_credit_movements(customer_id: AccountId, cursor: str | None = Query(None, max_length=160),
                         db: Session = Depends(get_db)) -> CreditMovements:
    return read_movements(db, customer_id, cursor)


@router.post("/credit-customers", status_code=201)
def create_credit_customer(response: Response,
                           principal: Principal = Depends(require_permission(Permission.CREATE_CREDIT_CUSTOMER)),
                           command: CreateCustomerCommand = Depends(json_command(CreateCustomerCommand)),
                           db: Session = Depends(get_db)) -> Receipt:
    result, replay = confirm_operation(db, principal, command, "create_customer", register_customer)
    if replay:
        response.status_code = 200
    return result


@router.post("/credit-customers/{customer_id}/payments", status_code=201)
def add_credit_payment(customer_id: AccountId, response: Response,
                       principal: Principal = Depends(require_permission(Permission.COLLECT_CREDIT)),
                       command: CreditPaymentCommand = Depends(json_command(CreditPaymentCommand)),
                       db: Session = Depends(get_db)) -> Receipt:
    if customer_id != command.customer_id:
        raise PosCashError(422, "invalid_request", "La cuenta del cuerpo debe coincidir con la de la ruta.")
    result, replay = confirm_operation(db, principal, command, "credit_payment", collect_credit)
    if replay:
        response.status_code = 200
    return result


@router.get("/suppliers")
def list_suppliers(principal: Principal = Depends(authenticated_pos), db: Session = Depends(get_db)) -> SupplierList:
    return expenses.suppliers(db)


@router.get("/supplier-payments")
def supplier_payments(principal: Principal = Depends(authenticated_pos),
                      db: Session = Depends(get_db)) -> SupplierPaymentState:
    return expenses.payment_state(db, principal)


@router.post("/suppliers", status_code=201)
def create_supplier(response: Response, principal: Principal = Depends(authenticated_pos),
        command: CreateSupplierCommand = Depends(json_command(CreateSupplierCommand)), db: Session = Depends(get_db)) -> Receipt:
    result, replay = confirm_operation(db, principal, command, "create_supplier", expenses.create_supplier)
    if replay:
        response.status_code = 200
    return result


@router.post("/supplier-payments", status_code=201)
def supplier_payment(response: Response, principal: Principal = Depends(authenticated_pos),
        command: SupplierPaymentCommand = Depends(json_command(SupplierPaymentCommand)), db: Session = Depends(get_db)) -> Receipt:
    result, replay = confirm_operation(db, principal, command, "supplier_payment", expenses.pay)
    if replay:
        response.status_code = 200
    return result


@router.get("/supplier-payments/history")
def supplier_payment_history(principal: Principal = Depends(authenticated_pos), db: Session = Depends(get_db),
                             before: int | None = Query(None, ge=1, le=2_147_483_647)) -> SupplierPaymentHistory:
    return expenses.payment_history(db, before)


@router.post("/supplier-payments/correct", status_code=201)
def correct_payment(response: Response, principal: Principal = Depends(authenticated_pos),
        command: CorrectPaymentCommand = Depends(json_command(CorrectPaymentCommand)), db: Session = Depends(get_db)) -> Receipt:
    result, replay = confirm_operation(db, principal, command, "correct_payment", expenses.correct_payment)
    if replay:
        response.status_code = 200
    return result


@router.post("/supplier-payments/void", status_code=201)
def void_payment(response: Response, principal: Principal = Depends(authenticated_pos),
        command: VoidPaymentCommand = Depends(json_command(VoidPaymentCommand)), db: Session = Depends(get_db)) -> Receipt:
    result, replay = confirm_operation(db, principal, command, "void_payment", expenses.void_payment)
    if replay:
        response.status_code = 200
    return result
