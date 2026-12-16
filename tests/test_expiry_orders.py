from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import inspect, select

from app.core.database import SessionLocal
from app.models.business import Supplier
from app.models.expiries import Expiry, ExpiryEntry, ExpiryEvent
from app.models.settings import User
from app.models.supplier_prices import ReceivedOrder, ReceivedOrderLine
from app.services.access import COOKIE, start_session
from tests.test_expiries import DAY, product
from tests.test_migrations import migrate, scratch_database  # noqa: F401


def seed():
    products = [product("Galletitas"), product("Café"), None]
    order_id = uuid4()
    with SessionLocal() as db:
        supplier = Supplier(name="El Trigal", name_key="el trigal")
        db.add(supplier)
        db.flush()
        db.add(ReceivedOrder(id=order_id, number="092", supplier_id=supplier.id, order_date=DAY,
                             saved_at=datetime.now(UTC)))
        db.flush()
        for i, identifier in enumerate(products, 1):
            db.add(ReceivedOrderLine(order_id=order_id, position=i, name=f"Artículo {i}", quantity="3",
                                     product_id=identifier, sale_unit="paquete", code=str(i), proposed=500))
        db.commit()
        versions = [str(db.get(ReceivedOrderLine, (order_id, i)).version) for i in range(1, 4)]
    return order_id, f"/vencimientos/pedido/{order_id}", versions


def test_partial_receipt_and_replay(client):
    key, path, versions = seed()
    assert path in client.get(f"/precios-pedidos/{key}").text
    page = client.get(path)
    assert "Sin vincular" in page.text and f"/precios-pedidos/{key}/aprobar" in page.text
    data = dict(version=versions[0], action="date", request_key=str(uuid4()), product_id=999,
                expires_on="2027-01-02", lot="L101", quantity="2,5")
    first = client.post(path + "/1", data=data).json()["item"]
    assert first["unit"] == "paquete" and first["quantity"] == "2.5"
    assert client.post(path + "/1", data=data).json()["item"] == first
    assert client.post(path + "/1", data=dict(data, lot="X")).status_code == 409
    assert client.post(path + "/2", data=dict(data, version=versions[1])).status_code == 409
    assert client.post(path + "/3", data=dict(data, version=versions[2])).status_code == 422
    partial = client.get(path).text
    assert "L101" in partial and "Pendiente" in partial
    other = dict(data, request_key=str(uuid4()), lot="", quantity="", expires_on="2027-02-03")
    assert client.post(path + "/1", data=other).status_code == 200
    assert "Fechas: 2" in client.get(path).text
    with SessionLocal() as db:
        assert len(db.scalars(select(Expiry)).all()) == len(db.scalars(select(ExpiryEntry)).all()) == 2
        assert [event.actor_id for event in db.scalars(select(ExpiryEvent))] == [first["created_by"]] * 2
        assert first["product_id"] == db.get(ReceivedOrderLine, (key, 1)).product_id
        db.get(ReceivedOrder, key).saved_at += timedelta(seconds=1)
        db.get(ReceivedOrderLine, (key, 1)).version = uuid4()
        db.commit()
    assert "L101" not in client.get(path).text
    assert client.post(path + "/1", data=data).status_code == 409


def test_concurrent_receipt_and_duplicate_confirmation(client):
    _, path, versions = seed()
    data = dict(version=versions[0], action="date", request_key=str(uuid4()), expires_on="2027-01-02")
    barrier = Barrier(2)

    def send():
        barrier.wait(timeout=10)
        return client.post(path + "/1", data=data)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = [pool.submit(send) for _ in range(2)]
        first, second = [future.result() for future in responses]
    assert first.status_code == second.status_code == 200
    assert first.json()["item"] == second.json()["item"]
    with SessionLocal() as db:
        assert db.scalars(select(ExpiryEntry)).one().expiry_id == db.scalars(select(ExpiryEvent)).one().expiry_id
    other = dict(data, request_key=str(uuid4()))
    warning = client.post(path + "/1", data=other)
    assert warning.status_code == 409
    assert client.post(path + "/1", data=dict(other, confirm=warning.json()["confirm"])).status_code == 200
    assert client.post(path + "/1", data=dict(other, action="missing", request_key=str(uuid4()))).status_code == 409


def test_receipt_access_and_skips(client):
    key, path, versions = seed()
    client.cookies.clear()
    assert path not in client.get(f"/precios-pedidos/{key}").text
    assert client.get(path, follow_redirects=False).status_code == 303
    assert client.post(path + "/1", follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        actor = User(username="turno", role="operator", password_hash="simulado")
        db.add(actor)
        db.flush()
        identifier = actor.id
        token, csrf = start_session(db, actor)
    client.cookies.clear()
    client.cookies.set(COOKIE, token)
    assert client.get(path).status_code == 200
    assert client.get(f"/precios-pedidos/{key}/aprobar").status_code == 403
    assert client.post(path + "/1").status_code == 403
    client.headers["x-csrf-token"] = csrf
    for i, action in enumerate(["missing", "exempt"], 1):
        data = dict(version=versions[i-1], request_key=str(uuid4()), action=action)
        for _ in range(2):
            assert client.post(f"{path}/{i}", data=data).status_code == 200
    html = client.get(path).text
    assert ">No llegó</span>" in html and ">No vence</span>" in html
    with SessionLocal() as db:
        assert db.scalar(select(Expiry)) is None
        assert list(db.scalars(select(ExpiryEntry.actor_id))) == [identifier, identifier]
    data = dict(version=versions[0], request_key=str(uuid4()), action="date", expires_on="2027-01-02")
    assert client.post(path + "/1", data=data).json()["item"]["created_by"] == identifier


def test_receipt_migration(scratch_database):  # noqa: F811
    migrate(scratch_database, "0046_order_sheet")
    migrate(scratch_database, "0048_push_subscriptions")
    assert inspect(scratch_database).has_table("push_subscriptions")
    assert inspect(scratch_database).has_table("expiry_entries")
    migrate(scratch_database, "0046_order_sheet", downgrade=True)
    assert not inspect(scratch_database).has_table("push_subscriptions")
    assert not inspect(scratch_database).has_table("expiry_entries")
    assert inspect(scratch_database).has_table("expiries")
