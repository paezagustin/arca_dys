"""Casos de uso fiscales sin HTTP/HTML, serializados y recuperables con PostgreSQL."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4
from zoneinfo import ZoneInfo
import logging
from sqlalchemy import select, text, case
from sqlalchemy.orm import Session
from app.core import config
from app.core.database import engine as default_engine
from app.models.billing import BillingRequest, BillingReservation, utcnow
from app.models.invoice import Invoice
from app.models.mostral_pos import PosSale, PosSaleCorrection, PosSaleMPPayment
from app.models.payment import Payment
from app.models.payment_invoice import PaymentInvoice
from app.services.arca.billing import validate_amount
from app.services.fiscal_gateway import gateway_for, voucher_payload, authorization, FiscalRejected
from app.services.settings import fiscal_configuration
from app.services.mp_identity import linked_to_pos_sale, operational_payment

logger = logging.getLogger(__name__)
UNCERTAIN_STATES = ["sending", "uncertain", "check_queued", "retry_queued"]
QUEUED_STATES = ["queued", "check_queued", "retry_queued"]


class BillingConflict(ValueError):
    pass


@dataclass(frozen=True)
class BillingResult:
    request_id: str
    state: str
    invoice_id: int | None
    message: str | None


def result(row):
    return BillingResult(row.id, row.state, row.invoice_id, row.error)


def defer_recovery(row):
    row.recovery_attempts += 1
    seconds = min(3600, 60 * 2 ** min(row.recovery_attempts - 1, 6))
    row.next_attempt_at = utcnow() + timedelta(seconds=seconds)


def blocks_point():
    # Una preparación recuperada espera confirmación en su lugar de la cola.
    return BillingRequest.state.in_(UNCERTAIN_STATES) | (
        (BillingRequest.state == "prepared") & (BillingRequest.recovery_attempts > 0))


def sale_has_corrections(db, sale_id):
    return sale_id is not None and db.scalar(select(PosSaleCorrection.id)
                                              .where(PosSaleCorrection.sale_id == sale_id).limit(1)) is not None


def request_has_corrected_sale(db, row):
    if sale_has_corrections(db, row.pos_sale_id):
        return True
    return bool(row.payment_ids) and db.scalar(
        select(PosSaleCorrection.id).join(PosSaleMPPayment, PosSaleMPPayment.sale_id == PosSaleCorrection.sale_id)
        .where(PosSaleMPPayment.payment_id.in_(row.payment_ids)).limit(1)) is not None


class BillingService:
    def __init__(self, engine=default_engine, gateway_factory=gateway_for):
        self.engine = engine
        self.gateway_factory = gateway_factory

    @contextmanager
    def _locked(self, point, wait=True):
        # Bloqueo de SESIÓN: sobrevive a los commits que preceden al envío.
        # No se libera al pool una conexión con el bloqueo todavía adquirido.
        with self.engine.connect() as connection:
            if wait:
                connection.execute(text("SELECT pg_advisory_lock(72421, :key)"), {"key": point * 100 + 11})
            elif not connection.scalar(text("SELECT pg_try_advisory_lock(72421, :key)"), {"key": point * 100 + 11}):
                connection.rollback()
                yield None
                return
            connection.commit()
            try:
                with Session(bind=connection, expire_on_commit=False) as db:
                    yield db
            finally:
                connection.rollback()
                connection.execute(text("SELECT pg_advisory_unlock(72421, :key)"), {"key": point * 100 + 11})
                connection.commit()

    def issue(self, payment_ids=(), *, manual_amount=None, idempotency_key=None, expected_total=None, settings_version=None,
              enqueue=False, pos_sale_id=None):
        ids = sorted(set(payment_ids))
        if pos_sale_id is not None and (ids or manual_amount is not None):
            raise ValueError("La factura de Mostral toma los importes de la venta registrada")
        if pos_sale_id is None and manual_amount is None and not ids:
            raise ValueError("Seleccioná al menos un pago")
        if manual_amount is not None and ids:
            raise ValueError("Una factura independiente no puede incluir pagos MP")
        if manual_amount is not None and not idempotency_key:
            raise ValueError("La factura independiente requiere un identificador de operación")
        if pos_sale_id is not None:
            key = f"pos:sale:{pos_sale_id}"
        elif ids:
            key = "payments:" + sha256(",".join(map(str, ids)).encode()).hexdigest()
        else:
            key = "manual:" + str(idempotency_key or uuid4())
        if len(key) > 100:
            raise ValueError("Identificador de operación inválido")
        with Session(self.engine) as read:
            snapshot, version = fiscal_configuration(read)
        point = snapshot["point"]
        with self._locked(point) as db:
            sale = None
            if pos_sale_id is not None:
                sale = db.get(PosSale, pos_sale_id, with_for_update={"key_share": True})
                if sale is None:
                    raise ValueError("Venta no encontrada")
            prior = db.scalar(select(BillingRequest).where(BillingRequest.idempotency_key == key))
            if prior:
                if manual_amount is not None and prior.total != Decimal(str(manual_amount)):
                    raise BillingConflict("La operación ya existe con otro importe")
                return result(prior)
            if sale_has_corrections(db, pos_sale_id):
                raise BillingConflict("La venta tiene una corrección registrada. Revisá el importe fiscal en Facturación.")
            db.execute(text("SELECT pg_advisory_xact_lock_shared(72422,1)"))
            snapshot, version = fiscal_configuration(db)
            if snapshot["point"] != point:
                raise BillingConflict("El punto de venta cambió. Actualizá y volvé a confirmar.")
            if settings_version is not None and version != settings_version:
                raise BillingConflict("La configuración cambió. Volvé a revisar y confirmar la factura.")
            unresolved = db.scalar(select(BillingRequest.id).where(BillingRequest.point == point,
                BillingRequest.voucher_type == 11, blocks_point()))
            if unresolved:
                if sale is not None:
                    raise BillingConflict("Hay una emisión por verificar en ese punto de venta. Consultá Facturación.")
                raise BillingConflict("Hay una emisión por verificar. Resolvela antes de emitir otra: " + unresolved)
            if sale is not None:
                ids = sorted(db.scalars(select(PosSaleMPPayment.payment_id).where(PosSaleMPPayment.sale_id == sale.id)))
                expected_mp = {p["confirmation_reference"]: Decimal(p["amount"]) for p in sale.snapshot["payments"]
                               if p["method"] == "mercado_pago"}
            payments = self._lock_payments(db, ids)
            if len(payments) != len(ids) or any(p.status != "approved" or p.registered_arca is not False or p.date_approved is None or p.mont is None or p.mont <= 0 for p in payments):
                raise BillingConflict("Algún pago ya fue facturado o dejó de estar disponible. Actualizá el listado.")
            if ids and (db.scalar(select(BillingReservation.payment_id).where(BillingReservation.payment_id.in_(ids))) is not None
                        or db.scalar(select(PaymentInvoice.id).where(PaymentInvoice.payment_id.in_(ids))) is not None):
                raise BillingConflict("Algún pago ya está vinculado a una factura o a un intento previo")
            if sale is not None:
                if {p.id_payment_mp: p.mont for p in payments} != expected_mp:
                    raise BillingConflict("Hay cobros de Mercado Pago de la venta que requieren conciliación.")
                total = sale.total
            elif ids:
                # Releer el vínculo tras adquirir los bloqueos, por si se confirmó una venta en paralelo.
                if db.scalar(select(Payment.id).where(Payment.id.in_(ids), linked_to_pos_sale()).limit(1)) is not None:
                    raise BillingConflict("Algún cobro está vinculado a una venta de Mostral. Facturá desde la venta.")
                total = sum((p.mont for p in payments), Decimal("0"))
            else:
                total = Decimal(str(manual_amount))
            validate_amount(total, Decimal(snapshot["minimum"]), Decimal(snapshot["maximum"]))
            if expected_total is not None and total != expected_total:
                raise BillingConflict("Los importes cambiaron. Volvé a revisar la selección.")
            today = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
            row = BillingRequest(id=str(uuid4()), idempotency_key=key, state="queued" if enqueue else "prepared", total=total,
                invoice_date=today, point=point, voucher_type=11, payment_ids=ids,
                payment_snapshot=[{"id": p.id, "external_id": p.id_payment_mp, "amount": str(p.mont)}
                                  for p in sorted(payments, key=lambda p: p.id)],
                fiscal_snapshot=snapshot, pos_sale_id=pos_sale_id)
            db.add(row)
            db.flush()
            for payment in payments:
                db.add(BillingReservation(payment_id=payment.id, request_id=row.id))
            db.commit()  # La identidad, el importe y las reservas existen ANTES del proveedor.
            return result(row) if enqueue else self._send(db, row)

    def _lock_payments(self, db, ids):
        if not ids:
            return []
        return list(db.scalars(select(Payment).where(Payment.id.in_(ids), operational_payment())
                               .order_by(Payment.id_payment_mp.collate("C")).with_for_update()))

    def _send(self, db, row, gateway=None):
        if request_has_corrected_sale(db, row):
            row.state, row.error = "rejected", "La venta tiene una corrección registrada. Revisá el importe fiscal."
            db.commit()
            return result(row)
        payments = self._lock_payments(db, row.payment_ids)
        amounts = {item["id"]: Decimal(item["amount"]) for item in row.payment_snapshot} if row.pos_sale_id else None
        if (len(payments) != len(row.payment_ids)
                or any(p.status != "approved" or p.registered_arca is not False or p.mont is None for p in payments)
                or (amounts is not None and {p.id: p.mont for p in payments} != amounts)
                or (amounts is None and row.payment_ids and sum((p.mont for p in payments), Decimal(0)) != row.total)):
            row.state = "uncertain" if row.payload is not None else "rejected"
            if row.state == "uncertain":
                defer_recovery(row)
            row.error = "Algún pago cambió o ya fue facturado. La solicitud se conserva para revisar; no se envió otro comprobante."
            db.commit()
            return result(row)
        db.commit()
        try:
            gateway = gateway or self._gateway(row)
            if row.payload is None:
                row.voucher_number = gateway.last_number(row.point, row.voucher_type) + 1
                row.payload = voucher_payload(row.total, row.invoice_date, row.point, row.voucher_number)
                row.fiscal_snapshot = dict(row.fiscal_snapshot, number=row.voucher_number)
            row.state, row.error = "sending", None
            row.next_attempt_at = None
            db.commit()  # Incluye el número exacto: un reinicio obliga a consultar ESTE comprobante.
        except Exception:
            db.rollback()
            row = db.get(BillingRequest, row.id)
            if row.invoice_id is not None:
                return result(row)
            if row.payload is not None:
                row.state, row.error = "uncertain", "No se pudo confirmar el envío. Se consultará el comprobante."
                defer_recovery(row)
            elif row.state == "retry_queued":
                row.error = "No se pudo preparar el emisor. Se volverá a verificar sin emitir."
                defer_recovery(row)
            else:
                row.state = "prepared"
                row.error = "No se pudo iniciar la emisión. No se envió un comprobante; podés reintentar esta solicitud."
            db.commit()
            return result(row)
        try:
            response = gateway.emit(row.payload)
            authorization(response, row.payload)
            return self._finalize(db, row, response)
        except FiscalRejected:
            db.rollback()
            row = db.get(BillingRequest, row.id)
            row.state, row.error = "rejected", "El proveedor rechazó la factura. Revisá la solicitud antes de reintentar."
            if "response" in locals():
                row.response = response
            db.commit()
            return result(row)
        except Exception:
            # No es seguro inferir que no se emitió. No incluir respuestas/tokens en logs.
            db.rollback()
            row = db.get(BillingRequest, row.id)
            if row.invoice_id is not None:
                # Puede perderse el ACK de COMMIT aunque PostgreSQL lo confirmara.
                return result(row)
            row.state, row.error = "uncertain", "La emisión necesita verificación. No vuelvas a facturar estos pagos desde otro intento."
            defer_recovery(row)
            db.commit()
            logger.warning("Emisión por verificar | request_id=%s", row.id)
            return result(row)

    def _finalize(self, db, row, response):
        if row.invoice_id is not None:
            row.state, row.error = "authorized", None
            db.commit()
            return result(row)
        cae, due = authorization(response, row.payload)
        number = f"{row.point:05d}-{row.voucher_number:08d}"
        if row.fiscal_snapshot.get("simulation"):
            number = "SIM-" + number
        invoice = Invoice(invoice_number=number, total_amount=row.total, invoice_date=row.invoice_date,
            cae=cae, cae_due_date=due, raw_afip_response=response, fiscal_snapshot=row.fiscal_snapshot,
            status="completed")
        db.add(invoice)
        db.flush()
        invoice.pdf_url = f"/ARCA/invoice/{invoice.id}/pdf"
        for payment_id in row.payment_ids:
            payment = db.get(Payment, payment_id)
            payment.registered_arca = True
            db.add(PaymentInvoice(payment_id=payment_id, invoice_id=invoice.id))
        row.invoice_id, row.response, row.state, row.error = invoice.id, response, "authorized", None
        row.next_attempt_at = None
        db.commit()  # Factura + todos los vínculos + todas las marcas + resultado, juntos.
        return result(row)

    def recover(self, request_id, *, retry=False, queued_state=None):
        with Session(self.engine) as read:
            found = read.get(BillingRequest, request_id)
            if found is None:
                raise ValueError("Solicitud no encontrada")
            point = found.point
        with self._locked(point, wait=queued_state is None) as db:
            if db is None:
                return None
            row = db.get(BillingRequest, request_id, with_for_update=True)
            if queued_state is not None and (row.state != queued_state or
                    (row.next_attempt_at is not None and row.next_attempt_at > utcnow())):
                return None
            if row.invoice_id is not None:
                if row.state != "authorized":
                    row.state, row.error = "authorized", None
                    db.commit()
                return result(row)
            try:
                gateway = self._gateway(row)
                if row.payload is None and row.voucher_number is not None:
                    raise ValueError("Hay un número reservado sin datos para compararlo")
                if row.payload is None and queued_state == "retry_queued" and row.recovery_attempts:
                    # Tras una falla de preparación sólo probar disponibilidad.
                    # No reservar número ni emitir por el mero paso del tiempo.
                    gateway.last_number(row.point, row.voucher_type)
                    row.state, row.next_attempt_at = "prepared", None
                    row.error = "El emisor volvió a estar disponible. Revisá y reintentá esta misma solicitud."
                    db.commit()
                    return result(row)
                if row.payload is not None:
                    response = gateway.lookup(row.payload)
                    if response is not None:
                        return self._finalize(db, row, response)
                if not retry:
                    row.state = "uncertain" if row.payload is not None or row.state == "uncertain" else "prepared"
                    if row.state == "uncertain":
                        defer_recovery(row)
                    else:
                        row.next_attempt_at = None
                    row.error = "No se confirmó una autorización. Podés consultar otra vez o reintentar la MISMA solicitud."
                    db.commit()
                    return result(row)
                other = db.scalar(select(BillingRequest.id).where(BillingRequest.point == row.point,
                    BillingRequest.voucher_type == row.voucher_type, BillingRequest.id != row.id,
                    blocks_point()))
                if other:
                    raise BillingConflict("Hay otra emisión por verificar")
                # Reenvío explícito con el MISMO número/payload, jamás otro número.
                return self._send(db, row, gateway)
            except Exception:
                db.rollback()
                row = db.get(BillingRequest, request_id)
                if row.invoice_id is not None:
                    return result(row)
                if row.payload is not None or row.voucher_number is not None:
                    row.state = "uncertain"
                row.error = "No se pudo verificar el comprobante; la solicitud se conserva sin reemitir."
                if row.state in UNCERTAIN_STATES:
                    defer_recovery(row)
                db.commit()
                return result(row)

    def _gateway(self, row):
        if config.INTEGRATIONS_MODE == "production" and row.fiscal_snapshot.get("cuit") != config.ARCA_CUIT:
            raise ValueError("El emisor del intento no coincide con los certificados configurados")
        return self.gateway_factory(self.engine)

    def schedule(self, request_id, *, retry=False):
        with Session(self.engine, expire_on_commit=False) as db:
            row = db.scalar(select(BillingRequest).where(BillingRequest.id == request_id).with_for_update())
            if row is None:
                raise ValueError("Solicitud no encontrada")
            if row.state in {"authorized", "sending", *QUEUED_STATES}:
                return result(row)
            if not retry and row.state == "prepared" and row.recovery_attempts and row.payload is None:
                # No hay comprobante que consultar. Mantener el turno hasta que
                # la persona confirme expresamente el reintento.
                return result(row)
            if retry and request_has_corrected_sale(db, row):
                row.error = "La venta tiene una corrección registrada. Revisá el importe fiscal."
                db.commit()
                return result(row)
            row.state = "retry_queued" if retry else "check_queued"
            row.recovery_attempts, row.next_attempt_at = 0, None
            row.error = None
            db.commit()
            return result(row)

    def process_one_queued(self):
        # Detectar un proceso interrumpido sin confundirlo con una emisión activa.
        # Solo una consulta se agenda automáticamente; jamás una nueva emisión.
        with Session(self.engine) as read:
            interrupted = list(read.execute(select(BillingRequest.id, BillingRequest.point).where(BillingRequest.state == "sending")))
        for request_id, point in interrupted:
            with self._locked(point, wait=False) as db:
                if db is not None:
                    row = db.get(BillingRequest, request_id)
                    if row.state == "sending":
                        row.state = "check_queued"
                        row.next_attempt_at = None
                        db.commit()
        with Session(self.engine) as read:
            # Elegir primero la cabecera de cada punto y recién después mirar
            # la espera. Una pausa no habilita a adelantar otra factura.
            priority = case((BillingRequest.state == "check_queued", 0),
                            (BillingRequest.state == "uncertain", 1),
                            (BillingRequest.state == "retry_queued", 2), else_=3)
            heads = (select(BillingRequest.id, BillingRequest.point, BillingRequest.state,
                            BillingRequest.next_attempt_at, BillingRequest.created_at)
                     .where(BillingRequest.state.in_([*QUEUED_STATES, "uncertain"]))
                     .distinct(BillingRequest.point)
                     .order_by(BillingRequest.point, priority, BillingRequest.created_at, BillingRequest.id)
                     .subquery())
            candidates = list(read.execute(select(heads.c.id, heads.c.point, heads.c.state)
                .where(heads.c.next_attempt_at.is_(None) | (heads.c.next_attempt_at <= utcnow()))
                .order_by(heads.c.created_at, heads.c.id)))
        for request_id, point, state in candidates:
            if state != "queued":
                if self.recover(request_id, retry=state == "retry_queued", queued_state=state) is not None:
                    return True
                continue
            with self._locked(point, wait=False) as db:
                if db is None:
                    continue
                row = db.get(BillingRequest, request_id)
                if row.state != "queued":
                    continue
                blocked = db.scalar(select(BillingRequest.id).where(BillingRequest.point == point,
                    blocks_point(), BillingRequest.id != request_id))
                if not blocked:
                    self._send(db, row)
                    return True
        return False


def get_billing_service():
    return BillingService()
