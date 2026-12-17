from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from threading import Barrier
from uuid import uuid4

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.expiries import Expiry, ExpiryEvent
from app.models.restock import RestockProduct
from app.models.settings import User
from app.services import expiries, restock
from app.services.access import COOKIE, start_session
from tests.test_migrations import migrate, scratch_database  # noqa: F401

ROOT = "/vencimientos"
DAY = date(2026, 12, 31)


def product(name="Azúcar", presentation="1 kg", barcode="00123"):
    with SessionLocal() as db:
        row = RestockProduct(
            **restock.product_fields({"name": name, "presentation": presentation, "barcode": barcode})
        )
        db.add(row)
        db.commit()
        return row.id


def payload(identifier, **extra):
    return {"product_id": identifier, "request_key": str(uuid4()), "expires_on": DAY.isoformat(), **extra}


def post(client, data, path="", status=200):
    response = client.post(ROOT + path, data=data)
    assert response.status_code == status, response.text[:500]
    return response.json()


def test_calendar_and_filters(client, monkeypatch):
    monkeypatch.setattr(expiries, "utcnow", lambda: datetime(2027, 1, 1, 2, 59, tzinfo=UTC))
    assert expiries.today() == DAY
    identifier = product()
    for days in (31, 30, 16, 15, 8, 7, 0, -1, 0):
        post(client, payload(identifier, expires_on=(DAY + timedelta(days=days)).isoformat(), lot=str(uuid4())))
    post(client, payload(product("Harina")))
    report = client.get(ROOT, params={"producto": identifier}).json()
    assert report["counts"] == {"overdue": 1, "7": 3, "15": 2, "30": 2, "later": 1}
    assert [row["days"] for row in report["items"]] == [-1, 0, 0, 7, 8, 15, 16, 30, 31]
    assert report["items"][1]["id"] < report["items"][2]["id"]
    assert client.get(ROOT + "?franja=15").json()["items"] == report["items"][4:6]
    assert client.get(ROOT + "?franja=14").status_code == 422
    monkeypatch.setattr(expiries, "utcnow", lambda: datetime(2027, 1, 1, 3, tzinfo=UTC))
    assert expiries.today() == date(2027, 1, 1)


def test_alert_boundaries_and_filtered_link(client, monkeypatch):
    monkeypatch.setattr(expiries, "today", lambda: DAY)
    identifier = product()
    for days in (31, 30, 15, 8, 7, 0, -1):
        post(client, payload(identifier, expires_on=(DAY + timedelta(days=days)).isoformat()))
    closed = post(client, payload(identifier, lot="cerrado", location="otra"))["item"]
    post(client, {"version": 1, "reason": "sold"}, f"/{closed['id']}/cerrar")
    response = client.get(ROOT + "/avisos")
    assert "no-store" in response.headers["cache-control"]
    items = response.json()["items"]
    assert [(i["days"], i["stage"]) for i in items] == [
        (-1, "overdue"), (0, "7"), (7, "7"), (8, "30"), (15, "30"), (30, "30")
    ]
    assert [i["id"] for i in items] == [i["id"] for i in client.get(ROOT + "?franja=alerts").json()["items"]]
    assert "data-expiry-count" in client.get("/faltantes").text


def test_search_and_archived_history(client):
    product("A 00123", barcode="0001234")
    first, second = product(), product(presentation="2 kg")
    result = client.get(ROOT + "/productos?q=00123").json()
    assert [(p["id"], p["presentation"], p["barcode"]) for p in result[:2]] == [
        (first, "1 kg", "00123"),
        (second, "2 kg", "00123"),
    ]
    assert len(client.get(ROOT + "/productos?q=azucar").json()) == 2
    data = payload(first)
    item = post(client, data)["item"]
    with SessionLocal() as db:
        db.get(RestockProduct, first).active = False
        db.commit()
    assert post(client, data)["item"] == item
    post(client, dict(data, lot="distinto"), status=409)
    post(client, payload(first), status=404)
    assert client.get(ROOT).json()["items"][0]["product"]["id"] == first
    assert len(client.get(ROOT + "/productos?q=azucar").json()) == 1


def test_access_and_csrf(client):
    html = {"Accept": "text/html"}
    assert 'aria-current="page">Vencimientos' in client.get(ROOT, headers=html).text
    client.cookies.clear()
    client.headers.pop("x-csrf-token")
    assert 'href="/vencimientos"' not in client.get("/faltantes").text
    for path in ("", "/productos?q=x", "/avisos"):
        assert client.get(ROOT + path, follow_redirects=False).status_code == 303
    for path in ("", "/1/editar", "/1/cerrar"):
        assert client.post(ROOT + path, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        user = User(username="turno", role="operator", password_hash="simulado")
        db.add(user)
        db.flush()
        user_id = user.id
        token, csrf = start_session(db, user)
    client.cookies.clear()
    client.cookies.set(COOKIE, token)
    assert client.get(ROOT + "/avisos").json() == {"user": user_id, "items": []}
    assert "expiry-alerts.js" in client.get("/faltantes").text
    assert client.get("/settings").status_code == 403
    assert 'href="/vencimientos"' in client.get("/faltantes").text
    assert client.get(ROOT + "/productos?q=x").status_code == 200
    data = payload(product(), created_by=999)
    post(client, data, status=403)
    item = post(client, dict(data, csrf_token=csrf))["item"]
    assert item["created_by"] == user_id
    for action in ("editar", "cerrar"):
        post(client, {"version": 1, "reason": "sold", "csrf_token": "incorrecto"}, f"/{item['id']}/{action}", 403)
    result = post(client, {"version": 1, "reason": "removed", "csrf_token": csrf}, f"/{item['id']}/cerrar")
    assert result["item"]["closed_by"] == user_id


def test_validation_matches_and_confirmation(client):
    identifier = product()
    for invalid in (
        {"quantity": "0", "unit": "kg"},
        {"quantity": "-2"},
        {"quantity": "1"},
        {"unit": "kg"},
        {"expires_on": "2026-02-29"},
        {"request_key": "abc"},
    ):
        post(client, payload(identifier, **invalid), status=422)
    first = post(client, payload(identifier, lot=" A  12 ", location="Depósito"))["item"]
    data = payload(identifier, lot="a 12", location="deposito", expires_on="2027-02-01")
    warning = post(client, data, status=409)
    assert warning["duplicates"] == [first]
    post(client, dict(data, confirm=warning["confirm"]))
    post(client, payload(identifier, location="Depósito"), status=409)
    post(client, payload(identifier, location="Salón"))
    post(client, payload(identifier, location="Depósito", lot="B"))


def test_edit_close_and_audit(client):
    item = post(client, payload(product()))["item"]
    path = f"/{item['id']}"
    changes = {
        "version": 1,
        "lot": "B",
        "notes": "Frente",
        "quantity": "2,5",
        "unit": "kg",
        "expires_on": "2027-01-02",
    }
    edited = post(client, changes, path + "/editar")["item"]
    assert edited["quantity"] == "2.5" and edited["version"] == 2
    post(client, changes, path + "/editar", 409)
    post(client, {"version": 2, "reason": "otro"}, path + "/cerrar", 422)
    post(client, {"version": 1, "reason": "sold"}, path + "/cerrar", 409)
    closed = post(client, {"version": 2, "reason": "discarded"}, path + "/cerrar")["item"]
    post(client, {"version": 3, "notes": "Cambio"}, path + "/editar", 409)
    assert closed["closed_at"] and closed["closed_by"] == item["created_by"]
    assert sum(client.get(ROOT).json()["counts"].values()) == 0
    assert client.get(ROOT + "?estado=closed").json()["items"][0]["status"] == "discarded"
    with SessionLocal() as db:
        events = list(db.scalars(select(ExpiryEvent).order_by(ExpiryEvent.id)))
        assert [e.action for e in events] == ["create", "edit", "close"]
        assert [e.before for e in events] == [None, item, edited]
        assert [e.after for e in events] == [item, edited, closed]
        assert all(e.actor_id == item["created_by"] and e.created_at for e in events)


def test_simultaneous_create_and_close(client):
    data = payload(product())
    barrier = Barrier(2)

    def send(path, values):
        barrier.wait(timeout=10)
        return client.post(ROOT + path, data=values)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(send, ["", ""], [data, data]))
        assert all(r.status_code == 200 for r in replies)
        assert replies[0].json()["item"] == replies[1].json()["item"]
        path = f"/{replies[0].json()['item']['id']}/cerrar"
        replies = list(pool.map(send, [path, path], [{"version": 1, "reason": r} for r in ("sold", "removed")]))
        assert sorted(r.status_code for r in replies) == [200, 409]
    with SessionLocal() as db:
        assert db.scalars(select(Expiry)).one().version == 2
        assert list(db.scalars(select(ExpiryEvent.action).order_by(ExpiryEvent.id))) == ["create", "close"]


def test_migrate_from_previous_and_back(scratch_database):  # noqa: F811
    previous = "0042_supplier_drafts"
    migrate(scratch_database, previous)
    with Session(scratch_database) as db:
        db.add(RestockProduct(**restock.product_fields({"name": "Harina"})))
        db.commit()
    migrate(scratch_database, "0043_expiries")
    schema = inspect(scratch_database)
    assert schema.has_table("expiry_events")
    assert "ix_expiry_open" in {i["name"] for i in schema.get_indexes("expiries")}
    migrate(scratch_database, previous, downgrade=True)
    assert not {"expiries", "expiry_events"}.intersection(inspect(scratch_database).get_table_names())
    with scratch_database.connect() as db:
        assert db.scalar(text("SELECT name FROM restock_products")) == "Harina"
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == previous


def test_notice_form_limits_and_reset(client, monkeypatch):
    monkeypatch.setattr(expiries, "today", lambda: DAY)
    identifier = product()
    for bad in ("-1", "0", "366", "1.1", "abc"):
        post(client, payload(identifier, notice_days=bad), status=422)
    data = payload(identifier, expires_on="2027-02-01", notice_days=365)
    row = post(client, data)["item"]
    assert post(client, data)["item"] == row
    assert row["notice_days"] == 365
    edited = post(client, dict(version=1, notice_days=""), f"/{row['id']}/editar")["item"]
    assert edited["notice_days"] is None and not client.get(ROOT + "?franja=alerts").json()["items"]
    html = client.get(ROOT, headers={"accept": "text/html"}).text
    assert 'name="notice_days"' in html and "Avisar con anticipación (días)" in html


def test_migrate_notice_days(scratch_database):  # noqa: F811
    migrate(scratch_database, "0048_push_subscriptions")
    migrate(scratch_database, "0049_expiry_notice_days")
    schema = inspect(scratch_database)
    assert next(c["nullable"] for c in schema.get_columns("expiries") if c["name"] == "notice_days")
    assert "ck_expiry_notice_days" in {c["name"] for c in schema.get_check_constraints("expiries")}
    migrate(scratch_database, "0048_push_subscriptions", downgrade=True)
    assert "notice_days" not in {c["name"] for c in inspect(scratch_database).get_columns("expiries")}
