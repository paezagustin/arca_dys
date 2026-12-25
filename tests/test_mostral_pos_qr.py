"""Integración QR, sólo con PostgreSQL descartable y simulación local."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
import requests
from sqlalchemy import inspect, select

from app.core import config
from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.models.billing import utcnow
from app.models.mostral_pos import MPQrOrder, PosSaleMPPayment
from app.models.mp_event import MPEvent
from app.models.payment import Payment
from app.services import mp
from app.services.mostral_pos_payments import lookup_mp_payment
from app.services.mostral_pos_qr import close_review
from app.services.mp_inbox import MPInbox
from test_migrations import migrate, scratch_database
from test_mostral_pos_access import identities, pos
from test_mostral_pos_cash import desks, open_desk, simultaneous
from test_mostral_pos_sales import SALES, sale, seller_desk

QR = PREFIX + "/payments/qr"


@pytest.fixture
def checkout(pos, identities, desks, monkeypatch):
    seller = seller_desk(pos, desks[0], identities[2])
    monkeypatch.setattr(config, "MP_QR_ENABLED", True)
    monkeypatch.setattr(config, "MP_QR_POS", {seller.station[0].hex: "SIMPOS1"})
    monkeypatch.setattr(config, "MP_QR_MOCK", "waiting")
    return seller, dict(request_id=str(uuid4()), shift_id=open_desk(pos, desks[0]), amount="400.03")


def due(command):
    with SessionLocal() as db:
        db.get(MPQrOrder, UUID(command["request_id"])).next_refresh = utcnow() - timedelta(seconds=1)
        db.commit()


def test_qr_access_and_disabled(pos, checkout, desks, identities, monkeypatch):
    seller, command = checkout
    path = QR + "/status"
    assert pos.get(path, headers=desks[0].headers).status_code == 403
    assert pos.get(path, headers=seller.headers).json() == {"enabled": True, "reason": None}
    other = seller_desk(pos, desks[1], identities[2])
    assert not pos.get(path, headers=other.headers).json()["enabled"]
    monkeypatch.setattr(config, "MP_QR_ENABLED", False)
    assert pos.get(path, headers=seller.headers).json()["reason"]
    response = pos.post(QR, headers=seller.headers, json=command)
    assert response.status_code == 503 and response.json()["code"] == "qr_unavailable"
    assert pos.get(QR + "/" + command["request_id"], headers=seller.headers).status_code == 404


def test_qr_replay_and_station_isolation(pos, checkout, desks, identities):
    seller, command = checkout
    other = seller_desk(pos, desks[1], identities[2])
    path = QR + "/" + command["request_id"]
    created = pos.post(QR, headers=seller.headers, json=command)
    assert created.status_code == 201 and created.json()["state"] == "waiting"
    assert pos.post(QR, headers=seller.headers, json=command).json() == created.json()
    for changed in [dict(amount="1.00"), dict(shift_id=str(uuid4()))]:
        result = pos.post(QR, headers=seller.headers, json=command | changed)
        assert result.status_code == 409 and result.json()["code"] == "idempotency_conflict"
    assert pos.get(path, headers=other.headers).status_code == 404
    assert pos.post(path + "/cancel", headers=other.headers).status_code == 404
    canceled = pos.post(path + "/cancel", headers=seller.headers).json()
    assert canceled["state"] == "canceled"
    assert pos.post(path + "/cancel", headers=seller.headers).json() == canceled


@pytest.mark.parametrize("same", [True, False])
def test_qr_simultaneous_create(pos, checkout, same, monkeypatch):
    seller, command = checkout
    copy = command if same else command | dict(request_id=str(uuid4()))
    gateway = mp.MockQrGateway()
    gateway.create = Mock(wraps=gateway.create)
    monkeypatch.setattr(mp, "get_qr_gateway", lambda: gateway)
    responses = simultaneous(lambda: pos.post(QR, headers=seller.headers, json=command),
                             lambda: pos.post(QR, headers=seller.headers, json=copy))
    assert sorted(r.status_code for r in responses) == ([200, 201] if same else [201, 409])
    if not same:
        busy = next(r.json() for r in responses if r.status_code == 409)
        assert busy["code"] == "qr_busy" and busy["message"]
    gateway.create.assert_called_once()
    with SessionLocal() as db:
        assert db.scalars(select(MPQrOrder)).one().state == "waiting"


def test_timeout_persists_before_creation_and_recovers(pos, checkout, monkeypatch):
    seller, command = checkout
    monkeypatch.setattr(config, "MP_QR_MOCK", "timeout")
    attempts = []
    create = mp.MockQrGateway.create

    def verify(self, order):
        with SessionLocal() as db:
            assert db.get(MPQrOrder, order.request_id, with_for_update={"nowait": True}).state == "creating"
        attempts.append(order.request_id)
        return create(self, order)

    monkeypatch.setattr(mp.MockQrGateway, "create", verify)
    assert pos.post(QR, headers=seller.headers, json=command).json()["state"] == "creating"
    due(command)
    assert pos.get(QR + "/" + command["request_id"], headers=seller.headers).json()["state"] == "waiting"
    assert attempts == [UUID(command["request_id"])] * 2


@pytest.mark.parametrize("mode", ["paid", "race"])
def test_approved_qr_through_sale_and_replay(pos, checkout, monkeypatch, mode):
    seller, command = checkout
    monkeypatch.setattr(config, "MP_QR_MOCK", mode)
    path = QR + "/" + command["request_id"]
    assert pos.post(QR, headers=seller.headers, json=command).json()["state"] == "waiting"
    due(command)
    result = (pos.post(path + "/cancel", headers=seller.headers) if mode == "race"
              else pos.get(path, headers=seller.headers)).json()
    assert result["state"] == "approved" and result["reference"].startswith("SIM-")
    payment = dict(method="mercado_pago", status="confirmed", confirmation_reference=result["reference"],
                   amount=command["amount"])
    ticket = sale(seller, command["shift_id"], payments=[payment])
    assert pos.post(SALES, headers=seller.headers, json=ticket).status_code == 201
    assert pos.get(path, headers=seller.headers).json() == result
    with SessionLocal() as db:
        assert db.scalars(select(MPEvent)).one().topic == "order"
        assert db.scalars(select(PosSaleMPPayment)).one().sale_id == UUID(ticket["operation_id"])
        assert lookup_mp_payment(db, result["reference"], Decimal(command["amount"])).state == "linked"
        db.scalars(select(Payment)).one().status = "refunded"
        db.commit()
    assert pos.get(path, headers=seller.headers).json()["state"] == "review"


def test_qr_verifying_until_payment_available(pos, checkout, monkeypatch):
    seller, command = checkout
    path = QR + "/" + command["request_id"]
    monkeypatch.setattr(config, "MP_QR_MOCK", "paid")
    pos.post(QR, headers=seller.headers, json=command)
    due(command)

    def unavailable(self, order, reference):
        with SessionLocal() as db:
            row = db.get(MPQrOrder, order.request_id, with_for_update={"nowait": True})
            assert row.state == "verifying" and row.reference == reference
        raise requests.Timeout

    with monkeypatch.context() as outage:
        outage.setattr(mp.MockQrGateway, "qr_payment", unavailable)
        result = pos.get(path, headers=seller.headers).json()
        assert result["state"] == "verifying" and result["reference"] is None
    due(command)
    assert pos.get(path, headers=seller.headers).json()["state"] == "approved"


def test_qr_failed(pos, checkout, monkeypatch):
    seller, command = checkout
    monkeypatch.setattr(mp.MockQrGateway, "create", Mock(side_effect=mp.QrRejected))
    assert pos.post(QR, headers=seller.headers, json=command).json()["state"] == "failed"
    assert pos.post(QR, headers=seller.headers, json=command).json()["state"] == "failed"
    mp.MockQrGateway.create.assert_called_once()


@pytest.mark.parametrize("changed", [dict(total_amount="400.04"), dict(user_id="OTHER"), dict(currency="USD")])
def test_qr_mismatch(pos, checkout, monkeypatch, changed):
    seller, command = checkout
    monkeypatch.setattr(mp.MockQrGateway, "consult", lambda self, row: self._result(row, "processed") | changed)
    pos.post(QR, headers=seller.headers, json=command)
    due(command)
    result = pos.get(QR + "/" + command["request_id"], headers=seller.headers).json()
    assert result["state"] == "review" and result["reference"].startswith("SIM-")
    with SessionLocal() as db:
        assert not db.scalar(select(Payment))


def test_qr_denied_before_any_doubt_releases_station(pos, checkout, monkeypatch):
    seller, command = checkout
    monkeypatch.setattr(mp.MockQrGateway, "create", Mock(side_effect=mp.QrDenied))
    assert pos.post(QR, headers=seller.headers, json=command).json()["state"] == "failed"


def test_qr_denied_after_uncertain_attempt_keeps_doubt(pos, checkout, monkeypatch):
    seller, command = checkout
    monkeypatch.setattr(mp.MockQrGateway, "create", Mock(side_effect=[requests.Timeout, mp.QrDenied]))
    assert pos.post(QR, headers=seller.headers, json=command).json()["state"] == "creating"
    due(command)
    assert pos.get(QR + "/" + command["request_id"], headers=seller.headers).json()["state"] == "creating"


def test_qr_denied_after_interrupted_first_attempt_keeps_doubt(pos, checkout, monkeypatch):
    seller, command = checkout
    monkeypatch.setattr(mp.MockQrGateway, "create", Mock(side_effect=[RuntimeError("proceso caído"), mp.QrDenied]))
    try:
        assert pos.post(QR, headers=seller.headers, json=command).status_code == 500
    except RuntimeError:
        pass  # Según el cliente de prueba, la caída llega como excepción.
    with SessionLocal() as db:
        row = db.get(MPQrOrder, UUID(command["request_id"]))
        assert row.state == "creating" and row.next_refresh is None
        row.refreshing_until = utcnow() - timedelta(seconds=1)
        db.commit()
    assert pos.get(QR + "/" + command["request_id"], headers=seller.headers).json()["state"] == "creating"


def test_qr_review_recovers_when_mp_becomes_coherent(pos, checkout, monkeypatch):
    seller, command = checkout
    path = QR + "/" + command["request_id"]
    pos.post(QR, headers=seller.headers, json=command)
    due(command)
    with monkeypatch.context() as wrong:
        wrong.setattr(mp.MockQrGateway, "consult", lambda self, row: self._result(row, "processed") | dict(currency="USD"))
        assert pos.get(path, headers=seller.headers).json()["state"] == "review"
    monkeypatch.setattr(config, "MP_QR_MOCK", "paid")
    assert pos.get(path, headers=seller.headers).json()["state"] == "review"  # Antes del minuto no consulta.
    due(command)
    assert pos.get(path, headers=seller.headers).json()["state"] == "approved"


def test_qr_manual_close(pos, checkout, monkeypatch):
    seller, command = checkout
    key, path = UUID(command["request_id"]), QR + "/" + command["request_id"]
    pos.post(QR, headers=seller.headers, json=command)
    with SessionLocal() as db, pytest.raises(ValueError, match="no necesita"):
        close_review(db, key, by="Ana", note="sin pago")
    due(command)
    monkeypatch.setattr(mp.MockQrGateway, "consult", lambda self, row: self._result(row, "created") | dict(currency="USD"))
    assert pos.get(path, headers=seller.headers).json()["state"] == "review"
    with SessionLocal() as db, pytest.raises(ValueError, match="diez minutos"):
        close_review(db, key, by="Ana", note="sin pago")
    with SessionLocal() as db:
        db.get(MPQrOrder, key).created_at = utcnow() - timedelta(minutes=11)
        db.commit()
    with SessionLocal() as db, pytest.raises(ValueError, match="quién"):
        close_review(db, key, by=" ", note="sin pago")
    with SessionLocal() as db:
        close_review(db, key, by="Ana", note="sin pago en MP")
    result = pos.get(path, headers=seller.headers).json()
    assert result["state"] == "failed" and result["message"] == "Cerrado por Ana: sin pago en MP"
    new = pos.post(QR, headers=seller.headers, json=command | dict(request_id=str(uuid4())))
    assert new.status_code == 201


def test_qr_poll_throttled_and_local_expiration_insufficient(pos, checkout, monkeypatch):
    seller, command = checkout
    path = QR + "/" + command["request_id"]
    gateway = mp.MockQrGateway()
    gateway.consult = Mock(side_effect=requests.Timeout)
    monkeypatch.setattr(mp, "get_qr_gateway", lambda: gateway)
    pos.post(QR, headers=seller.headers, json=command)
    with SessionLocal() as db:
        db.get(MPQrOrder, UUID(command["request_id"])).expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
    due(command)
    poll = lambda: pos.get(path, headers=seller.headers)
    assert all(r.json()["state"] == "waiting" for r in simultaneous(poll, poll))
    assert poll().json()["state"] == "waiting"
    gateway.consult.assert_called_once()


def test_qr_expired_order_releases_station(pos, checkout, monkeypatch):
    seller, command = checkout
    monkeypatch.setattr(config, "MP_QR_MOCK", "expired")
    pos.post(QR, headers=seller.headers, json=command)
    due(command)
    new = pos.post(QR, headers=seller.headers, json=command | dict(request_id=str(uuid4())))
    assert new.status_code == 201 and new.json()["state"] == "waiting"
    assert pos.get(QR + "/" + command["request_id"], headers=seller.headers).json()["state"] == "expired"


@pytest.mark.parametrize("status", ["expired", "canceled", "created"])
def test_qr_notification_without_payment(status, monkeypatch):
    monkeypatch.setattr(config, "MP_COLLECTOR_ID", "SIM")
    gateway = mp.MPGateway()
    order = dict(id="ORD1", status=status, type="qr", user_id="SIM", external_reference=str(uuid4()),
                 config={"qr": {"mode": "static"}})
    if status != "created":
        order["transactions"] = {"payments": [{"status": status}]}
    monkeypatch.setattr(gateway, "_get", lambda path: order)
    inbox = MPInbox(gateway_factory=lambda: gateway)
    key = inbox.receive({"type": "order", "data": {"id": "ORD1"}})
    assert inbox.process_one(key)
    with SessionLocal() as db:
        assert db.get(MPEvent, key).state == "ignored"


def test_qr_migration_round_trip(scratch_database):
    before, after = "0058_pos_recovery_imports", "0060_mp_qr_orders"
    migrate(scratch_database, before)
    migrate(scratch_database, after)
    indexes = inspect(scratch_database).get_indexes("mp_qr_orders")
    partial = {i["name"] for i in indexes if i["unique"] and i["dialect_options"].get("postgresql_where")}
    assert partial == {"uq_mp_qr_station", "uq_mp_qr_pos"}
    migrate(scratch_database, before, downgrade=True)
    assert not inspect(scratch_database).has_table("mp_qr_orders")
    migrate(scratch_database, after)
