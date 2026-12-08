from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy import func, select

from app.api import invoice
from app.core.database import SessionLocal, engine
from app.core.mostral_pos import PREFIX
from app.models.billing import BillingRequest, SimulatedVoucher, utcnow
from app.models.invoice import Invoice
from app.models.mostral_pos import PosSale, PosSaleMPPayment
from app.models.mp_event import MPEvent
from app.models.payment import Payment
from app.models.payment_invoice import PaymentInvoice
from app.services.billing import BillingConflict, BillingService
from app.services.fiscal_gateway import FiscalRejected, MockFiscalGateway
from app.services.listings import parse_filters, payment_statement
from app.services.mostral_pos_access import Permission, provision_operator
from app.services.mp_inbox import MPInbox
from test_mostral_pos_access import PASSWORD, identities, pos
from test_mostral_pos_cash import desks, open_desk, simultaneous
from test_mostral_pos_sales import SALES, expected_cash, sale, seller_desk


LOOKUP = PREFIX + "/payments/mercado-pago"


@pytest.fixture
def counter(pos, desks, identities):
    front, back, _ = desks
    shift = open_desk(pos, front)
    with SessionLocal() as db:
        operator = provision_operator(db, username="facturador", password=PASSWORD,
                                      permissions=[Permission.SELL, Permission.BILL_SALE])
    operators = identities[2] | {"facturador": operator}
    return seller_desk(pos, front, operators, "facturador"), seller_desk(pos, back, operators), shift, operators


class SimulatedMP:
    def __init__(self):
        self.now = utcnow()
        self.payments = {}
        self.inbox = MPInbox(engine, lambda: self)

    def fetch(self, topic, resource):
        assert topic == "payment"
        return [self.payments[resource]]

    def event(self, reference, status, amount="1200.00", currency="ARS"):
        self.now += timedelta(seconds=1)
        self.payments[reference] = {
            "id": reference, "status": status, "transaction_amount": amount, "currency_id": currency,
            "date_approved": self.now.isoformat() if status == "approved" else None,
            "date_last_updated": self.now.isoformat(),
        }
        return {"type": "payment", "data": {"id": reference}, "id": uuid4().hex}

    def deliver(self, event):
        event_id = self.inbox.receive(event)
        processed = self.inbox.process_one(event_id)
        return event_id, processed


def mixed_sale(seller, shift, reference="9001", seq=1):
    return sale(seller, shift, station_sale_seq=seq, total="1500.05",
                lines=[{"kind": "open", "category": "Repostería", "description": "Venta ficticia", "amount": "1500.05"}],
                payments=[{"method": "cash", "amount": "300.05", "tendered": "300.05", "change": "0.00"},
                          {"method": "mercado_pago", "amount": "1200.00", "confirmation_reference": reference,
                           "status": "confirmed"}])


def counts(db, *models):
    return tuple(db.scalar(select(func.count()).select_from(model)) for model in models)


def test_sale_uses_canonical_mp_evidence_and_keeps_the_payment_unique(pos, counter):
    seller, second, shift, _ = counter
    mp = SimulatedMP()
    command = mixed_sale(seller, shift)

    def lookup(reference="9001", amount="1200.00"):
        return pos.get(LOOKUP, headers=seller.headers, params={"reference": reference, "amount": amount}).json()["state"]

    assert lookup() == "unknown"
    for reference, status, currency, expected in [
        ("9001", "pending", "ARS", "pending"), ("9002", "rejected", "ARS", "rejected"),
        ("9003", "approved", "USD", "mismatch"),
    ]:
        mp.deliver(mp.event(reference, status, currency=currency))
        assert lookup(reference) == expected
        body = mixed_sale(seller, shift, reference)
        response = pos.post(SALES, headers=seller.headers, json=body)
        assert response.status_code == 422 and response.json()["code"] == "electronic_unverified"

    accepted = mp.event("9001", "approved")
    event_id, changed = mp.deliver(accepted)
    assert changed and mp.deliver(accepted) == (event_id, False)
    assert lookup(amount="999.00") == "mismatch"
    assert lookup() == "approved"
    other_command = mixed_sale(second, shift)
    results = simultaneous(lambda: pos.post(SALES, headers=seller.headers, json=command),
                           lambda: pos.post(SALES, headers=second.headers, json=other_command))
    assert sorted(result.status_code for result in results) == [201, 409]
    winner, original = (seller, command) if results[0].status_code == 201 else (second, other_command)
    assert pos.post(SALES, headers=winner.headers, json=original).status_code == 200
    path = f"{SALES}/{original['operation_id']}"
    assert pos.get(path + "/payments", headers=winner.headers).json()["items"] == [
        {"reference": "9001", "amount": "1200.00", "state": "approved"}]
    assert lookup() == "linked"
    assert expected_cash(pos, seller, shift) == "1300.05"
    assert pos.get(path + "/invoice", headers=winner.headers).json()["state"] == "not_requested"
    with SessionLocal() as db:
        assert counts(db, Payment, MPEvent, PosSale, PosSaleMPPayment, BillingRequest, SimulatedVoucher) == (3, 4, 1, 1, 0, 0)
        eligible = db.scalars(payment_statement(parse_filters(default_today=False), eligible=True))
        assert "9001" not in {row.id_payment_mp for row in eligible}


def test_uncertain_invoice_recovers_original_voucher_and_pdf_after_reconnect(pos, counter, monkeypatch):
    seller, other, shift, operators = counter
    mp = SimulatedMP()
    mp.deliver(mp.event("9001", "approved"))
    command = mixed_sale(seller, shift)
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 201
    path = f"{SALES}/{command['operation_id']}/invoice"
    assert pos.post(path + "/recover", headers=seller.headers).status_code == 404
    assert pos.get(path, headers=other.headers).status_code == 404
    assert pos.post(path, headers=other.headers).status_code == 403
    first, second = simultaneous(*(lambda: pos.post(path, headers=seller.headers) for _ in range(2)))
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert first.json()["state"] == "queued" and first.json()["total"] == "1500.05"
    assert pos.get(path + "/pdf", headers=seller.headers).status_code == 409
    calls = []

    class LostReply(MockFiscalGateway):
        def emit(self, payload):
            calls.append("emit")
            super().emit(payload)
            raise TimeoutError("Se perdió el ACK después del CAE simulado")

        def lookup(self, payload):
            calls.append("lookup")
            return super().lookup(payload)

    worker = BillingService(engine, LostReply)
    assert worker.process_one_queued()
    renewed = seller_desk(pos, seller, operators, "facturador")
    status = pos.get(path, headers=renewed.headers).json()
    assert status["state"] == "uncertain" and status["request_id"] == first.json()["request_id"]
    assert pos.post(path, headers=renewed.headers).json() == status
    assert pos.post(path + "/recover", headers=renewed.headers).json()["state"] == "check_queued"
    assert worker.process_one_queued()
    authorized = pos.get(path, headers=renewed.headers).json()
    assert authorized["state"] == "authorized" and authorized["request_id"] == status["request_id"]
    assert authorized["pdf_path"] == path + "/pdf"

    def unavailable(_invoice):
        raise OSError("falla ficticia del generador")

    with monkeypatch.context() as failure:
        failure.setattr(invoice, "generar_pdf_factura", unavailable)
        missing = pos.get(authorized["pdf_path"], headers=renewed.headers)
    assert missing.status_code == 503 and missing.json()["code"] == "temporarily_unavailable"
    pdf = pos.get(authorized["pdf_path"], headers=renewed.headers)
    assert pdf.status_code == 200 and pdf.headers["Content-Type"] == "application/pdf"
    assert "SIN VALIDEZ FISCAL" in PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
    assert pos.get(authorized["pdf_path"], headers=other.headers).status_code == 404
    assert pos.post(path + "/retry", headers=renewed.headers).json() == authorized
    assert not worker.process_one_queued() and calls == ["emit", "lookup"]
    with SessionLocal() as db:
        assert counts(db, Payment, PosSale, BillingRequest, SimulatedVoucher, Invoice, PaymentInvoice) == (1, 1, 1, 1, 1, 1)
        request = db.get(BillingRequest, status["request_id"])
        assert request.pos_sale_id == UUID(command["operation_id"])
        assert db.get(Invoice, request.invoice_id).total_amount == Decimal("1500.05")
        assert db.get(Payment, request.payment_ids[0]).registered_arca is True


@pytest.mark.parametrize("web_first", [False, True])
def test_mp_billing_paths_cannot_issue_twice(pos, counter, web_first):
    seller, _, shift, _ = counter
    mp = SimulatedMP()
    mp.deliver(mp.event("9001", "approved"))
    with SessionLocal() as db:
        payment_id = db.scalar(select(Payment.id))
    service = BillingService()
    if web_first:
        service.issue([payment_id])
    command = mixed_sale(seller, shift)
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 201
    response = pos.post(f"{SALES}/{command['operation_id']}/invoice", headers=seller.headers)
    if web_first:
        assert response.status_code == 409 and response.json()["code"] == "billing_conflict"
    else:
        assert response.status_code == 200
        with pytest.raises(BillingConflict):
            service.issue([payment_id])
        assert service.process_one_queued()
    with SessionLocal() as db:
        assert counts(db, Payment, PosSale, BillingRequest, SimulatedVoucher, Invoice) == (1, 1, 1, 1, 1)


def test_late_mp_reversal_updates_payment_without_emitting_or_changing_sale(pos, counter):
    seller, _, shift, _ = counter
    mp = SimulatedMP()
    mp.deliver(mp.event("9001", "approved"))
    command = mixed_sale(seller, shift)
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 201
    path = f"{SALES}/{command['operation_id']}"
    assert pos.post(path + "/invoice", headers=seller.headers).json()["state"] == "queued"
    mp.deliver(mp.event("9001", "refunded"))
    assert BillingService().process_one_queued()
    assert pos.get(path + "/invoice", headers=seller.headers).json()["state"] == "rejected"
    assert pos.get(path + "/payments", headers=seller.headers).json()["items"][0]["state"] == "refunded"
    assert pos.get(path, headers=seller.headers).json()["sale"]["payments"] == command["payments"]
    with SessionLocal() as db:
        assert counts(db, PosSale, Payment, SimulatedVoucher, Invoice) == (1, 1, 0, 0)


def test_cash_invoice_retries_only_the_same_payload_after_confirmed_absence(pos, counter):
    seller, _, shift, _ = counter
    command = mixed_sale(seller, shift) | {
        "payments": [{"method": "cash", "amount": "1500.05", "tendered": "1500.05", "change": "0.00"}],
    }
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 201
    path = f"{SALES}/{command['operation_id']}/invoice"
    request_id = pos.post(path, headers=seller.headers).json()["request_id"]
    calls = []

    class RejectedOnce(MockFiscalGateway):
        def emit(self, payload):
            calls.append(("emit", payload))
            if len(calls) == 1:
                raise FiscalRejected("Rechazo ficticio previo a la autorización")
            return super().emit(payload)

        def lookup(self, payload):
            calls.append(("lookup", payload))
            return super().lookup(payload)

    worker = BillingService(engine, RejectedOnce)
    assert worker.process_one_queued()
    assert pos.get(path, headers=seller.headers).json()["state"] == "rejected"
    retry = pos.post(path + "/retry", headers=seller.headers).json()
    assert retry["state"] == "retry_queued" and retry["request_id"] == request_id
    assert worker.process_one_queued()
    assert pos.get(path, headers=seller.headers).json()["state"] == "authorized"
    assert [action for action, _ in calls] == ["emit", "lookup", "emit"]
    assert calls[0][1] == calls[1][1] == calls[2][1]
    with SessionLocal() as db:
        assert counts(db, BillingRequest, SimulatedVoucher, Invoice, PaymentInvoice) == (1, 1, 1, 0)
