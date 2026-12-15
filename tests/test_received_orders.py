from datetime import datetime, timezone
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app.core.database import SessionLocal
from app.main import app
from app.models.settings import User
from app.models.supplier_prices import ReceivedOrder, ReceivedOrderLine, SupplierPriceDownload, SupplierPricePart
from app.services.access import COOKIE, start_session
from app.services.dys_prices import MAX_PRICE
from app.services.restock_catalog import CatalogProduct
from tests.test_migrations import migrate, scratch_database  # noqa: F401
from tests.test_supplier_orders import sample
from tests.test_supplier_prices import (
    add_supplier, approve, markup_fields, price_row, seed_presentations, submit_markup,
)

ROOT = "/precios-pedidos"
LINE = dict(code="001", name="<b>Manga</b>", quantity="3", sale_unit="pack x10", sale_price=1400)
ORDER = dict(number="007", order_date="2026-12-01", lines=[LINE])


def test_read_only_and_replacement(client):
    url = sample(client)
    save = url + "/pedido/guardar"
    token = client.headers.pop("x-csrf-token")
    assert client.post(save, json=ORDER).status_code == 403
    client.headers["x-csrf-token"] = token
    first = client.post(save, json=dict(ORDER, lines=[LINE, dict(LINE, code="002", name="Otra")]))
    assert first.status_code == 200
    detail = first.json()["url"]
    assert "Otra" in client.get(detail).text
    replacement = dict(ORDER, lines=[dict(LINE, sale_price=1600)])
    assert client.post(save, json=replacement).json()["url"] == detail
    with SessionLocal() as db:
        assert db.scalars(select(ReceivedOrder)).one().number == "007"
        assert db.scalars(select(ReceivedOrderLine)).one().sale_price == 1600
    with TestClient(app) as guest:
        listing = guest.get(ROOT)
        assert listing.status_code == 200 and detail in listing.text and "Pedido 007" in listing.text
        page = guest.get(detail)
        assert page.status_code == 200
        assert "&lt;b&gt;Manga&lt;/b&gt;" in page.text and "<b>Manga" not in page.text
        assert "Otra" not in page.text and "$ 1.600" in page.text and "pack x10" in page.text
        admin = client.get(detail).text
        for html in (listing.text, page.text):
            assert 'href="/login">Administración ↗' in html
            assert "/listas-de-proveedores" not in html and "/settings" not in html
        for html in (client.get(ROOT).text, admin):
            assert "/listas-de-proveedores" in html and "/settings" in html and "/page/payments" in html
        for html in (listing.text, page.text, admin):
            assert "IVA" not in html
            for private in ("costo", "recargo", "precio de lista", "total del pedido", "batch_id",
                            url.split("/")[-1], "774,66"):
                assert private not in html.lower()
        for q in ("001", "manga"):
            assert "Manga" in guest.get(detail, params={"q": q}).text
        assert "Manga" not in guest.get(detail, params={"q": "%"}).text
        assert guest.post(save, json=ORDER, follow_redirects=False).status_code == 303
        assert guest.post(detail, json=ORDER).status_code == 405
        with SessionLocal() as db:
            user = User(username="turno", role="operator", password_hash="simulado")
            db.add(user)
            db.flush()
            token, csrf = start_session(db, user)
        guest.cookies.clear()
        guest.cookies.set(COOKIE, token)
        assert detail in guest.get(ROOT).text and "Manga" in guest.get(detail).text
        assert guest.post(save, headers={"x-csrf-token": csrf}, json=ORDER).status_code == 403


def test_validation_and_pending(client):
    url = sample(client) + "/pedido"
    preview = client.post(url, data={"pasted": "Código;Cantidad\n001;3\n002;4\n099;2"})
    assert preview.context["lines"] == [
        dict(code="001", name="Manga x10u", quantity="3", sale_unit="unidad", sale_price=200),
        dict(code="002", name="Azucar", quantity="4", sale_unit="presentación completa", sale_price=200),
    ]
    assert "Queda afuera 1 renglón" in preview.text
    save = url + "/guardar"
    for changes in ({"number": " "}, {"number": "a" * 41}, {"order_date": "2026-02-30"},
                    {"lines": []}, {"lines": [LINE] * 1001}):
        assert client.post(save, json={**ORDER, **changes}).status_code == 422
    for changes in [dict(sale_price=p) for p in (0, -1, 1.5, True, "1", MAX_PRICE + 1)] + [
        dict(name=" "), dict(sale_unit=""), dict(name="x\ny"), dict(sale_unit="a\tb"),
    ]:
        assert client.post(save, json=dict(ORDER, lines=[{**LINE, **changes}])).status_code == 422
    assert client.post(save, json=dict(ORDER, lines=[dict(LINE, code="099")])).status_code == 400
    assert client.post(save, json=dict(ORDER, lines=[LINE] * 1000)).status_code == 200


def test_listing_order_and_pagination(client):
    save = sample(client) + "/pedido/guardar"
    for number in range(1, 27):
        payload = dict(ORDER, number=str(number), order_date=f"2026-12-{number:02}")
        assert client.post(save, json=payload).status_code == 200
    page = client.get(ROOT).context["orders"]
    assert page.total == 26 and page.pages == 2
    assert page.items[0].number == "26" and page.items[0].products == 1
    assert client.get(ROOT + "?page=2").context["orders"].items[0].number == "1"


def test_linked_price(client):
    supplier = add_supplier()
    product = seed_presentations(CatalogProduct("60", "Harina", sale_unit="kg"))["60"]
    path = price_row(client, supplier, b"001;Harina;1.000,00\n")
    assert approve(client, path, product, conversion="2").status_code == 303
    assert submit_markup(client, path, markup_fields(client, path), "remember", "60").status_code == 303
    url = path.split("/filas/")[0] + "/pedido"
    lines = client.post(url, data={"pasted": "001"}).context["lines"]
    assert lines == [dict(code="001", name="Harina", quantity="", sale_unit="kg", sale_price=800)]
    assert client.post(url + "/guardar", json=dict(ORDER, lines=lines)).status_code == 200
    with SessionLocal() as db:
        assert db.scalars(select(ReceivedOrderLine)).one().product_id == product[0]


def test_split_order(client):
    supplier = add_supplier()
    product = seed_presentations(CatalogProduct("60", "Harina", sale_unit="kg"))["60"]
    first = price_row(client, supplier, b"002;Azucar;100,00\n").split("/filas/")[0]
    path = price_row(client, supplier, b"001;Harina;1.000,00\n")
    second = path.split("/filas/")[0]
    assert approve(client, path, product, conversion="2").status_code == 303
    price_row(client, supplier, b"099;Otra;100,00\n")
    with SessionLocal() as db:
        now = datetime.now(timezone.utc)
        db.add(SupplierPriceDownload(
            supplier_id=supplier, attempted_at=now, finished_at=now, state="imported", message="Prueba",
            parts=[SupplierPricePart(number=i, batch_id=UUID(url.split("/")[-1]), partial=True)
                   for i, url in enumerate((first, second), 1)],
        ))
        db.commit()
    for current, other in ((first, second), (second, first)):
        response = client.post(current + "/pedido", data={"pasted": "001\n099\n002"})
        lines = response.context["lines"]
        assert [line["code"] for line in lines] == ["001", "002"]
        assert "Queda afuera 1 renglón" in response.text
        assert f'href="{other}/pedido">Está en la otra parte de la lista' in response.text
        save = current + "/pedido/guardar"
        assert client.post(save, json=dict(ORDER, lines=lines + [dict(LINE, code="099")])).status_code == 400
        assert client.post(save, json=dict(ORDER, lines=lines)).status_code == 200
        with SessionLocal() as db:
            saved = db.scalars(select(ReceivedOrderLine).order_by(ReceivedOrderLine.position)).all()
            assert [(row.code, row.product_id) for row in saved] == [("001", product[0]), ("002", None)]


def test_upgrade_downgrade(scratch_database):  # noqa: F811
    tables = {"supplier_orders_received", "supplier_order_received_lines"}
    migrate(scratch_database, "0043_expiries")
    migrate(scratch_database, "0044_received_orders")
    assert tables.issubset(inspect(scratch_database).get_table_names())
    migrate(scratch_database, "0043_expiries", downgrade=True)
    assert tables.isdisjoint(inspect(scratch_database).get_table_names())
    assert inspect(scratch_database).has_table("expiries")
