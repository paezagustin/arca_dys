"""MP sólo simulado, incluso para probar el contrato de búsqueda."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import config
from app.core.database import engine
from app.models.billing import BillingRequest
from app.models.invoice import Invoice
from app.models.mp_event import MPEvent, MPSearchState, PaymentChange
from app.models.payment import Payment
from app.services import mp_search
from app.services.mp import MPGateway
from app.services.mp_inbox import MPInbox
from tests.test_mp_inbox import resource

NOW = datetime(2026, 10, 15, 12, tzinfo=timezone.utc)


def page(rows, total, offset=0):
    return {"results": rows, "paging": {"total": total, "offset": offset, "limit": 50}}


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


@pytest.fixture
def search(monkeypatch):
    monkeypatch.setattr(mp_search, "inactive_reason", lambda: None)
    monkeypatch.setattr(config, "MP_COLLECTOR_ID", "SIM-OWNER")
    gateway = MPGateway()
    gateway._get = Mock()

    def run(at, *pages):
        monkeypatch.setattr(mp_search, "utcnow", lambda: at)
        gateway._get.side_effect = pages
        mp_search.run_once(gateway_factory=lambda: gateway)

    return run, gateway._get


def test_search_splits_by_time_and_resumes_first_failure_without_duplicate(search, client, monkeypatch):
    run, get = search
    monkeypatch.setattr("app.services.mp.PAGE_SIZE", 1)
    first = resource(identifier="101", updated="2026-10-09T12:00:00Z")
    second = resource(identifier="102")
    # Los totales de MP cambian entre pedidos; cada tramo se valida solo.
    with pytest.raises(TimeoutError):
        run(NOW, page([first], 2), page([first], 1), TimeoutError("SIM-PRIVATE"))
    with Session(engine) as db:
        state = db.get(MPSearchState, 1)
        assert state.cursor_at is None and state.result == "error" and state.new_count == 1
        assert count(db, MPEvent) == 1 and count(db, Payment) == 0
    html = client.get("/settings/mp").text
    assert "Incompleta" in html and "SIM-PRIVATE" not in html
    end = NOW + timedelta(minutes=10)
    run(end, page([first], 3), page([first], 1), page([second], 1))
    params = [c.kwargs["params"] for c in get.call_args_list]
    assert all(c.args == ("v1/payments/search",) for c in get.call_args_list)
    for p in params:
        assert p["range"] == p["sort"] == "date_last_updated"
        assert p["limit"] == 1 and p["offset"] == 0 and p["criteria"] == "asc"
    whole, left, right = params[3:]
    assert datetime.fromisoformat(whole["begin_date"]) == NOW - timedelta(days=7)
    assert left["begin_date"] == whole["begin_date"] and right["end_date"] == whole["end_date"]
    assert left["end_date"] == right["begin_date"]
    with Session(engine) as db:
        state = db.get(MPSearchState, 1)
        assert state.cursor_at == end and state.result == "ok"
        assert state.new_count == 1 and count(db, MPEvent) == 2
    html = client.get("/settings/mp").text
    assert "Completa" in html and "Nuevos 1" in html and "15/10/2026 09:10" in html
    assert "Búsqueda · Pago 102" in html
    with pytest.raises(ValueError):
        run(end + timedelta(minutes=10), page([], 1))
    with Session(engine) as db:
        assert db.get(MPSearchState, 1).cursor_at == end


def test_search_rereads_the_week_and_recovers_what_a_replica_omitted(search):
    run, get = search
    seen, omitted = resource(identifier="201"), resource(identifier="202")
    run(NOW, page([seen], 1))
    later = NOW + timedelta(days=6)
    run(later, page([seen], 1))
    run(later + timedelta(minutes=10), page([seen, omitted], 2))
    begin = datetime.fromisoformat(get.call_args.kwargs["params"]["begin_date"])
    assert begin == max(NOW - mp_search.OVERLAP, later - mp_search.OVERLAP)
    with Session(engine) as db:
        assert db.get(MPSearchState, 1).new_count == 1
        assert sorted(db.scalars(select(MPEvent.resource))) == ["201", "202"]


def test_search_only_enqueues_newer_versions_and_revalidates_detail(search):
    run, _ = search
    gateway = Mock()
    inbox = MPInbox(gateway_factory=lambda: gateway)
    payment = resource(identifier="103")
    run(NOW, page([payment], 1))
    gateway.fetch.return_value = [payment]
    assert inbox.process_one()
    # Otra entrega por webhook de la misma versión no duplica el movimiento.
    assert inbox.process_one(inbox.receive({"type": "payment", "data": {"id": "103"}}))
    run(NOW + timedelta(minutes=10), page([payment], 1))
    earlier = dict(payment, date_last_updated="2026-10-15T11:59:00Z")
    run(NOW + timedelta(minutes=11), page([earlier], 1))
    with Session(engine) as db:
        assert count(db, MPEvent) == 2 and count(db, PaymentChange) == 1
    changed = resource("refunded", "2026-10-15T12:10:00Z", "103")
    run(NOW + timedelta(minutes=20), page([changed], 1))
    with Session(engine) as db:
        assert db.get(MPSearchState, 1).updated_count == 1
        event = db.scalar(select(MPEvent.id).where(MPEvent.state == "pending"))
    assert inbox.process_one(event)
    with Session(engine) as db:
        assert db.get(MPEvent, event).state == "error"
        assert db.scalar(select(Payment.status)) == "approved"
    gateway.fetch.return_value = [changed]
    inbox.retry(event)
    assert inbox.process_one(event)
    with Session(engine) as db:
        assert count(db, Payment) == 1 and db.scalar(select(Payment.status)) == "refunded"
        assert count(db, PaymentChange) == 2 and count(db, MPEvent) == 3
        assert not db.scalar(select(Payment.registered_arca))
        assert count(db, BillingRequest) == count(db, Invoice) == 0


@pytest.mark.parametrize("change", [{"collector_id": "SIM-OTHER"}, {"live_mode": False}])
def test_foreign_or_test_results_are_skipped_without_blocking(search, change):
    run, _ = search
    run(NOW, page([resource(identifier="123") | change, resource(identifier="124")], 2))
    with Session(engine) as db:
        assert db.get(MPSearchState, 1).cursor_at is not None
        assert db.scalars(select(MPEvent.resource)).all() == ["124"]


@pytest.mark.parametrize("change", [{"id": "bad"}, {"date_last_updated": "sin fecha"}])
def test_invalid_search_results_do_not_move_cursor(search, change):
    run, _ = search
    with pytest.raises(ValueError):
        run(NOW, page([resource(identifier="123") | change], 1))
    with Session(engine) as db:
        assert db.get(MPSearchState, 1).cursor_at is None and count(db, MPEvent) == 0


def test_disabled_mock_or_unconfigured_never_builds_gateway(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(config, "MP_SEARCH_ENABLED", True)
    monkeypatch.setattr(config, "MP_COLLECTOR_ID", "SIM-OWNER")
    monkeypatch.setattr(config, "MP_ACCESS_TOKEN", "SIM-TOKEN")
    mp_search.run_once(gateway_factory=factory)
    monkeypatch.setattr(config, "INTEGRATIONS_MODE", "production")
    monkeypatch.setattr(config, "MP_SEARCH_ENABLED", False)
    mp_search.run_once(gateway_factory=factory)
    monkeypatch.setattr(config, "MP_SEARCH_ENABLED", True)
    monkeypatch.setattr(config, "MP_ACCESS_TOKEN", "")
    mp_search.run_once(gateway_factory=factory)
    factory.assert_not_called()
    with Session(engine) as db:
        assert count(db, MPSearchState) == 0
