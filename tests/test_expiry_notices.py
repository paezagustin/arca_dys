import base64
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.expiries import PushSubscription as Device
from app.models.settings import User
from app.services import expiries, expiry_push as push
from app.services.access import COOKIE, start_session
from test_expiries import DAY, ROOT, payload, post, product

PAGE = ROOT + "/notificaciones"
URL = PAGE + "/dispositivos"
# Punto generador público de P-256. No hay material VAPID en los tests.
POINT = bytes.fromhex("046b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296"
                      "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5")
DATA = dict(endpoint="https://fcm.googleapis.com/test", label="Chrome en Android",
            p256dh=base64.urlsafe_b64encode(POINT).decode().rstrip("="), auth="A" * 22)


def test_groups_close_and_disabled(client, monkeypatch):
    monkeypatch.delenv("PUSH_VAPID_PRIVATE_KEY_FILE", raising=False)
    monkeypatch.setattr(expiries, "today", lambda: DAY)
    identifier = product()
    for n in (-3, 0, 1, 7, 8, 30, 31):
        post(client, payload(identifier, expires_on=(DAY + timedelta(days=n)).isoformat()))
    html = client.get(PAGE).text
    assert "Los avisos al celular todavía no están activados en el servidor." in html
    assert html.count("Ver control") == 6
    assert "Armar oferta" not in html
    assert html.index("Vencidos") < html.index("Vencen hoy") < html.index("próximos 7") < html.index("próximos 30")
    assert "Venció hace 3 días" in html
    first = client.get(ROOT + "/avisos").json()["items"][0]
    post(client, {"version": 1, "reason": "sold"}, f"/{first['id']}/cerrar")
    assert "Venció hace 3 días" not in client.get(PAGE).text
    assert client.post(URL, data=DATA).status_code == 503


@pytest.mark.parametrize("target", [PAGE, "//evil.invalid", PAGE + "?url=x"])
def test_login_destination(client, target):
    client.cookies.clear()
    response = client.get(PAGE, follow_redirects=False)
    assert response.status_code == 303
    login = client.get(response.headers["location"])
    assert f'name="next" value="{PAGE}"' in login.text
    nonce = re.search(r'name="login_csrf" value="([^"]+)"', login.text)[1]
    response = client.post("/login", data=dict(login_csrf=nonce, username="admin",
                           password="pruebas-locales", next=target), follow_redirects=False)
    assert response.headers["location"] == (PAGE if target == PAGE else "/page/invoice")


@pytest.fixture
def device(client, monkeypatch):
    monkeypatch.setattr(push, "private_key", lambda: object())
    monkeypatch.setattr(push, "public_key", lambda: "mock")
    response = client.post(URL, data=DATA)
    assert response.status_code == 200
    return response.json()["id"]


def test_subscription_validation_and_owner(client, device, monkeypatch):
    for host in ("fcm.googleapis.com.evil.com", "fcm.googleapis.com:8080", "a@fcm.googleapis.com",
                 "localhost", "evilpush.apple.com", "evil.invalid\\@fcm.googleapis.com"):
        assert client.post(URL, data=dict(DATA, endpoint=f"https://{host}/a")).status_code == 422
    assert client.post(URL, data=dict(DATA, auth="!")).status_code == 422
    with SessionLocal() as db:
        user = User(username="turno", role="operator", password_hash="simulado")
        db.add(user)
        db.flush()
        token, csrf = start_session(db, user)
    client.cookies.clear()
    client.cookies.set(COOKIE, token)
    assert client.get(PAGE).status_code == 200
    assert client.post(URL, data=DATA).status_code == 403
    client.headers["x-csrf-token"] = csrf
    monkeypatch.setattr(push, "send", lambda *_: 201)
    for action in ("dias", "probar", "quitar"):
        assert client.post(f"{URL}/{device}/{action}", data={"days": 7}).status_code == 404
    assert client.post(URL, data=DATA).json()["id"] == device
    assert client.post(f"{URL}/{device}/dias", data={"days": 7}).status_code == 200
    assert client.post(f"{URL}/{device}/probar").status_code == 200
    assert "desde 7 días" in client.get(PAGE).text


def test_worker_daily_stages_and_gone(client, device, monkeypatch):
    now = datetime(2026, 12, 31, 11, tzinfo=UTC)
    monkeypatch.setattr(push, "utcnow", lambda: now)
    monkeypatch.setattr(expiries, "utcnow", lambda: now)
    post(client, payload(product(), expires_on=(DAY + timedelta(days=9)).isoformat()))
    messages = []

    def sender(info, message, key):
        with SessionLocal() as db:
            row = db.scalar(select(Device).with_for_update(nowait=True))
            messages.append((row.last_sent_on, message["title"]))
        return 410 if len(messages) == 4 else 201

    push.process(sender)
    assert not messages
    now += timedelta(hours=1)
    push.process(sender)
    assert messages == [(DAY, "1 producto por vencer")]
    post(client, payload(product("Otro"), expires_on=(DAY + timedelta(days=29)).isoformat()))
    push.process(sender)
    assert len(messages) == 1
    now += timedelta(hours=12)
    push.process(sender)
    assert len(messages) == 1
    now += timedelta(hours=12)
    push.process(sender)
    assert messages[-1] == (DAY + timedelta(days=1), "1 producto por vencer")
    now += timedelta(days=1)
    push.process(sender)
    assert len(messages) == 3
    now += timedelta(days=1)
    push.process(sender)
    assert len(messages) == 3
    now += timedelta(days=6)
    push.process(sender)
    assert len(messages) == 4
    with SessionLocal() as db:
        assert db.get(Device, device) is None


def test_limits_and_failures(client, device, monkeypatch):
    for i in range(9):
        assert client.post(URL, data=dict(DATA, endpoint=DATA["endpoint"] + str(i))).status_code == 200
    assert client.post(URL, data=dict(DATA, endpoint=DATA["endpoint"] + "extra")).status_code == 409
    assert client.post(URL, data=DATA).json()["id"] == device
    path = f"{URL}/{device}/probar"
    monkeypatch.setattr(push, "send", lambda *_: 410)
    assert client.post(path).status_code == 502
    with SessionLocal() as db:
        assert db.get(Device, device).failures == 1
    monkeypatch.setattr(push, "send", lambda *_: 201)
    assert client.post(path).status_code == 200
    with SessionLocal.begin() as db:
        row = db.get(Device, device)
        assert row.failures == 0
        row.failures = 9
    monkeypatch.setattr(push, "send", lambda *_: 503)
    assert client.post(path).status_code == 502
    assert client.post(path).status_code == 404


def test_offer_link(client, monkeypatch):
    from app.services.restock_catalog import CatalogProduct
    from test_mostral_pos_restock import seed

    monkeypatch.setattr(expiries, "today", lambda: DAY)
    monkeypatch.setenv("DYS_ADMIN_URL", "https://example.invalid/admin/")
    identifier = seed(CatalogProduct("42", "Harina"))["42"]
    for n in (-1, 0, 1, 15, 16):
        post(client, payload(identifier, expires_on=(DAY + timedelta(days=n)).isoformat()))
    html = client.get(PAGE).text
    assert html.count('href="https://example.invalid/admin/catalog/product/42/change/"') == 2


def test_custom_window_and_early_push_once(client, device, monkeypatch):
    now = datetime(2026, 12, 31, 12, tzinfo=UTC)
    monkeypatch.setattr(push, "utcnow", lambda: now)
    monkeypatch.setattr(expiries, "utcnow", lambda: now)
    product_id = product()
    for days, notice in ((61, 60), (10, 3)):
        post(client, payload(product_id, expires_on=(DAY + timedelta(days=days)).isoformat(), notice_days=notice))
    messages = []

    def sender(info, message, key):
        messages.append(message)
        return 201

    push.process(sender)
    assert not messages and not client.get(ROOT + "?franja=alerts").json()["items"]
    now += timedelta(days=1)
    report = client.get(ROOT + "?franja=alerts").json()
    assert [r["days"] for r in report["items"]] == [60]
    assert report["counts"]["later"] == report["counts"]["15"] == 1
    assert "Avisos anticipados" in client.get(PAGE).text
    push.process(sender)
    assert messages[0]["title"] == "Aviso anticipado"
    now += timedelta(days=1)
    push.process(sender)
    assert len(messages) == 1
    post(client, {"version": 1, "notice_days": 30}, "/1/editar")
    post(client, {"version": 1, "notice_days": 15}, "/2/editar")
    push.process(sender)
    assert len(messages) == 2
    post(client, {"version": 2, "reason": "sold"}, "/2/cerrar")
    post(client, {"version": 2, "notice_days": 90}, "/1/editar")
    now += timedelta(days=1)
    push.process(sender)
    assert len(messages) == 2
    now += timedelta(days=28)
    push.process(sender)
    assert len(messages) == 3 and "30 días" in messages[-1]["body"]
    now += timedelta(days=1)
    push.process(sender)
    assert len(messages) == 3
