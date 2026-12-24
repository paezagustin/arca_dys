"""Recuperación por consulta. Los emisores de prueba nunca salen del entorno aislado."""
from datetime import timedelta
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.database import engine
from app.main import app
from app.models.billing import BillingRequest, utcnow
from app.services import billing
from app.services.billing import BillingService, BillingConflict
from app.services.fiscal_gateway import MockFiscalGateway
from app.services.listings import business_today
from app.services.worker import MAX_STALL, Workers
from tests.test_billing import stored
from test_migrations import migrate, scratch_database


def test_migration_preserves_pending_request(scratch_database):
    before, after = "0054_credit_daily_sale", "0057_background_recovery"
    migrate(scratch_database, before)
    with scratch_database.begin() as db:
        db.execute(text("""INSERT INTO billing_requests
            (id,idempotency_key,state,total,invoice_date,point,voucher_type,voucher_number,payment_ids,
             payment_snapshot,fiscal_snapshot,created_at,updated_at)
            VALUES ('SIM-55','SIM-55','uncertain',5000,'2026-10-01',1,11,42,
                    '[]','[]','{}',now(),now())"""))
    migrate(scratch_database, after)
    with Session(scratch_database) as db:
        row = db.get(BillingRequest, "SIM-55")
        assert row.next_attempt_at is None and row.recovery_attempts == 0
    migrate(scratch_database, before, downgrade=True)
    with scratch_database.connect() as db:
        assert db.execute(text("SELECT state, voucher_number FROM billing_requests")).one() == ("uncertain", 42)
    migrate(scratch_database, after)


def test_automatic_lookup_recovers_lost_ack_once_after_restart(client, monkeypatch):
    client.post("/dev/examples")
    now = utcnow()
    monkeypatch.setattr(billing, "utcnow", lambda: now)

    class Lost(MockFiscalGateway):
        def emit(self, payload):
            super().emit(payload)
            raise TimeoutError()

    request = BillingService(gateway_factory=Lost).issue([1])
    assert request.state == "uncertain" and stored() == (0, 0, 1)
    gateway = Mock(wraps=MockFiscalGateway(engine))
    service = BillingService(gateway_factory=lambda _: gateway)
    assert not service.process_one_queued()
    now += timedelta(minutes=1)
    assert service.process_one_queued()
    assert stored() == (1, 1, 1)
    with Session(engine) as db:
        row = db.get(BillingRequest, request.request_id)
        assert row.state == "authorized" and row.next_attempt_at is None
        gateway.lookup.assert_called_once_with(row.payload)
    assert not service.process_one_queued()
    gateway.emit.assert_not_called()
    gateway.last_number.assert_not_called()


def test_absent_different_and_unavailable_are_never_reissued(client, monkeypatch):
    now = utcnow()
    monkeypatch.setattr(billing, "utcnow", lambda: now)
    gateway = Mock()
    gateway.last_number.return_value = 41
    gateway.emit.side_effect = TimeoutError()
    service = BillingService(gateway_factory=lambda _: gateway)
    first = service.issue(manual_amount=5000, idempotency_key="SIM-1", enqueue=True)
    for i in range(11):
        service.issue(manual_amount=5000, idempotency_key=f"SIM-WAIT-{i}", enqueue=True)
    assert service.process_one_queued()
    payload = gateway.emit.call_args.args[0]
    gateway.reset_mock()
    gateway.lookup.side_effect = [None, ValueError("No coincide"), TimeoutError(), None]
    with pytest.raises(BillingConflict):
        service.issue(manual_amount=5000, idempotency_key="SIM-BLOCK")
    for minutes in (1, 2, 4):
        assert not service.process_one_queued()
        now += timedelta(minutes=minutes)
        assert service.process_one_queued()
        with Session(engine) as db:
            row = db.get(BillingRequest, first.request_id)
            assert row.state == "uncertain" and row.voucher_number == 42
            assert row.payload == payload and row.next_attempt_at == now + timedelta(minutes=minutes * 2)
    assert service.schedule(first.request_id).state == "check_queued"
    assert service.process_one_queued()
    assert gateway.lookup.call_count == 4
    assert all(c.args == (payload,) for c in gateway.lookup.call_args_list)
    gateway.emit.assert_not_called()
    gateway.last_number.assert_not_called()
    assert stored() == (0, 0, 0)


@pytest.mark.parametrize("retry", [True, False])
def test_missing_issuer_waits_without_overtaking_or_automatic_send(client, monkeypatch, retry):
    now = utcnow()
    monkeypatch.setattr(billing, "utcnow", lambda: now)
    gateway = Mock()
    factory = Mock(side_effect=[ValueError(), ValueError(), gateway])
    service = BillingService(gateway_factory=factory)
    first = service.issue(manual_amount=5000, idempotency_key="SIM-RETRY", enqueue=True)
    later = service.issue(manual_amount=6000, idempotency_key="SIM-LATER", enqueue=True)
    with Session(engine) as db:
        db.get(BillingRequest, first.request_id).state = "prepared"
        db.commit()
    service.schedule(first.request_id, retry=retry)
    for minutes in (1, 2):
        assert service.process_one_queued()
        assert not service.process_one_queued()
        with Session(engine) as db:
            row = db.get(BillingRequest, first.request_id)
            assert row.next_attempt_at == now + timedelta(minutes=minutes)
            assert row.payload is None and row.voucher_number is None
            assert db.get(BillingRequest, later.request_id).state == "queued"
        now += timedelta(minutes=minutes)
    assert service.process_one_queued()
    assert service.schedule(first.request_id).state == "prepared"
    assert not service.process_one_queued()
    with Session(engine) as db:
        row = db.get(BillingRequest, first.request_id)
        assert row.state == "prepared" and row.voucher_number is None and row.next_attempt_at is None
    gateway.emit.assert_not_called()
    assert stored() == (0, 0, 0)
    assert service.schedule(first.request_id, retry=True).state == "retry_queued"
    assert BillingService().process_one_queued()
    with Session(engine) as db:
        assert db.get(BillingRequest, first.request_id).state == "authorized"
        assert db.get(BillingRequest, later.request_id).state == "queued"
    assert stored() == (1, 0, 1)


def test_other_point_can_be_consulted_despite_long_blocked_queue(client):
    service = BillingService()
    requests = [service.issue(manual_amount=5000, idempotency_key=f"SIM-{i}", enqueue=True)
                for i in range(13)]
    with Session(engine) as db:
        first = db.get(BillingRequest, requests[0].request_id)
        first.state, first.next_attempt_at = "uncertain", utcnow() + timedelta(hours=1)
        last = db.get(BillingRequest, requests[-1].request_id)
        last.point += 1
        last.state = "check_queued"
        db.commit()
    gateway = Mock()
    assert BillingService(gateway_factory=lambda _: gateway).process_one_queued()
    with Session(engine) as db:
        assert db.get(BillingRequest, requests[-1].request_id).state == "prepared"
        assert db.get(BillingRequest, requests[1].request_id).state == "queued"
    gateway.emit.assert_not_called()


def test_queue_age_visible_outside_today_filter_without_changing_invoice_date(client, monkeypatch):
    request = BillingService().issue(manual_amount=5000, idempotency_key="SIM-DATE", enqueue=True)
    day = business_today()
    for days in (2, 3, 5):
        monkeypatch.setattr("app.api.page.business_today", lambda: day + timedelta(days=days))
        for path in ("/page/invoice?fecha_desde=2099-01-01&fecha_hasta=2099-01-02", "/page/billing-requests"):
            response = client.get(path)
            assert response.status_code == 200
            assert ("solicitud pendiente de hace" in response.text) == (days >= 3)
            if days >= 3:
                assert f"de hace {days} días" in response.text
                assert f"/ARCA/requests/{request.request_id}" in response.text
    with Session(engine) as db:
        assert db.get(BillingRequest, request.request_id).invoice_date == day


def test_monitor_and_isolation_without_login_or_docker_health_change(monkeypatch):
    entered, release, progressed, advance = Event(), Event(), Event(), Event()
    ticks = [0]
    calls = []

    def blocked():
        entered.set()
        release.wait(10)

    def fiscal():
        calls.append("start")
        if advance.wait(5):
            ticks[0] = MAX_STALL + 1
        calls.append("end")
        return True

    def run_fiscal():
        if not calls:
            return fiscal()
        progressed.set()
        return False

    with TestClient(app) as browser:
        workers = Workers({"mp": (blocked, 0), "billing": (run_fiscal, 0)}, clock=lambda: ticks[0])
        monkeypatch.setattr(app.state, "workers", workers)
        workers.start()
        try:
            assert entered.wait(2)
            assert browser.get("/health/workers", follow_redirects=False).status_code == 200
            advance.set()
            assert progressed.wait(3)
            response = browser.get("/health/workers", follow_redirects=False)
            assert response.status_code == 503 and "set-cookie" not in response.headers
            report = response.json()
            assert report["status"] == "stalled"
            assert report["tasks"]["mp"] == {"ok": False, "last_progress": None}
            assert report["tasks"]["billing"]["ok"]
            assert report["tasks"]["billing"]["last_progress"].endswith("-03:00")
            assert browser.get("/health").status_code == 200
        finally:
            advance.set()
            release.set()
            workers.close()
            app.state.workers = None
        assert calls == ["start", "end"]
        assert not any(thread.is_alive() for thread in workers.threads.values())
