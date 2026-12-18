from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect, select, text

from app.core.database import SessionLocal
from app.main import app
from app.models.settings import User
from app.models.supplier_prices import ReceivedOrder, ReceivedOrderLine, SupplierPriceDownload, SupplierPricePart
from app.services.access import COOKIE, start_session
from app.services import dys_prices, received_orders, supplier_current, supplier_price_publication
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


def test_public_prices_and_replacement(client):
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
        assert "Costo por bulto" in page.text and "Revisar propuestas" not in page.text
        assert "Revisar propuestas" in admin
        assert "batch_id" not in page.text and url.split("/")[-1] not in page.text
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


@pytest.mark.parametrize("mode,rate,included", [
    ("none", "0", False), ("added", "10.5", False), ("included", "21", True),
])
def test_list_order_respects_vat_terms(client, mode, rate, included):
    supplier = add_supplier("Be Natural")
    product = seed_presentations(CatalogProduct("60", "Harina", sale_unit="kg"))["60"]
    path = price_row(client, supplier, b"001;Harina;1.000,00\n")
    assert approve(client, path, product, vat_mode=mode, vat_pct=rate).status_code == 303
    url = path.split("/filas/")[0] + "/pedido"
    lines = client.post(url, data={"pasted": "001"}).context["lines"]
    detail = client.post(url + "/guardar", json=dict(ORDER, lines=lines)).json()["url"]
    row, = client.get(detail).context["lines"]
    assert row.vat_pct == Decimal(rate) and row.vat_included is included
    assert received_orders.gross_cost(row) == (1105 if mode == "added" else 1000)
    # Guardar un precio desde una lista todavía no es una aprobación de la planilla.
    with SessionLocal() as db:
        assert supplier_current.latest_approved_costs(db, [product[0]]) == {}
        assert supplier_current.current_markups(db, [product[0]]) == {}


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
    with scratch_database.begin() as conn:
        conn.execute(text("INSERT INTO suppliers(name,name_key,active,contact,notes,version) "
                          "VALUES ('Demo','demo',true,'','',1)"))
        conn.execute(text("INSERT INTO users(username,password_hash,role) VALUES ('demo','demo','admin')"))
        conn.execute(text("INSERT INTO supplier_price_batches(id,supplier_id,uploaded_by,list_date,uploaded_at,"
                          "origin,filename,sha256,state,row_count,candidate_count) "
                          "VALUES (gen_random_uuid(),1,1,current_date,now(),'Demo','Demo','demo','validated',1,1)"))
        conn.execute(text("INSERT INTO supplier_orders_received(id,supplier_id,number,order_date,saved_at,batch_id,saved_by) "
                          "SELECT gen_random_uuid(),1,'123',current_date,now(),id,1 FROM supplier_price_batches"))
        conn.execute(text("INSERT INTO supplier_order_received_lines(order_id,position,code,name,quantity,sale_unit,sale_price) "
                          "SELECT id,1,'abc','Demo','1','kg',1500 FROM supplier_orders_received"))
    migrate(scratch_database)
    with scratch_database.begin() as conn:
        assert conn.scalar(text("SELECT sale_price FROM supplier_order_received_lines")) == 1500
        conn.execute(text("INSERT INTO supplier_orders_received(id,supplier_id,order_date,saved_at) "
                          "SELECT gen_random_uuid(), id, current_date,now() FROM suppliers"))
        conn.execute(text("INSERT INTO supplier_order_received_lines(order_id,position,code,name,quantity,sale_unit) "
                          "SELECT id,1,'','Demo','2','kg' FROM supplier_orders_received WHERE batch_id IS NULL"))
        conn.execute(text("INSERT INTO supplier_order_received_lines(order_id,position,parent_position,short_name,"
                          "code,name,quantity,sale_unit,proposed) SELECT id,2,1,'Corto','abc','Demo','1','unidad',300 "
                          "FROM supplier_orders_received WHERE batch_id IS NOT NULL"))
    migrate(scratch_database, "0045_order_prices", downgrade=True)
    with scratch_database.connect() as conn:
        assert conn.scalar(text("SELECT proposed FROM supplier_order_received_lines WHERE position=2")) == 300
    migrate(scratch_database)
    with scratch_database.connect() as conn:
        assert conn.execute(text("SELECT proposed,parent_position,short_name FROM supplier_order_received_lines "
                                 "WHERE position=2")).one() == (300, None, None)
    migrate(scratch_database, "0044_received_orders", downgrade=True)
    with scratch_database.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM supplier_orders_received")) == 1
        assert conn.scalar(text("SELECT sale_price FROM supplier_order_received_lines")) == 1500
    assert tables.issubset(inspect(scratch_database).get_table_names())
    migrate(scratch_database, "0043_expiries", downgrade=True)
    assert tables.isdisjoint(inspect(scratch_database).get_table_names())
    assert inspect(scratch_database).has_table("expiries")


ROCKLETS = dict(cost="134183,23", factor="10", sale_unit="kg")
MANUAL = dict(name="Rockléts", quantity="2", code="R1", **ROCKLETS)


def test_calculations():
    calc = received_orders.Calculation
    assert calc(**ROCKLETS).price() == 22800
    assert calc(cost="12715,64", factor=40, sale_unit="paquete x25").price() == 600
    assert calc(cost=1000, vat_included=True, sale_unit="unidad").price() == 1400
    for value in ("0", "-1", "1,0001", "1e3"):
        with pytest.raises(ValueError):
            calc(cost=123, factor=value, sale_unit="kg")
    factor = received_orders.suggested_factor
    assert factor("bulto x10kg", "kg", 1) == 10
    assert factor("bulto 20ux100 grs", "unidad", 1) == 20
    assert factor("x600grs (bulto x10paq)", "kg", 1) == 6
    assert factor("x600grs (bulto x10paq)", "unidad", 1) == 10


def manual_data(**changes):
    return dict(supplier_id=add_supplier(), order_date="2026-12-15", number="123", lines=[MANUAL]) | changes


def test_guest_manual_and_admin_only(client):
    data = manual_data()
    new = ROOT + "/nuevo"
    with TestClient(app) as guest:
        page = guest.get(new)
        assert page.status_code == 200
        assert guest.post(new, json=data).status_code == 403
        guest.headers["x-csrf-token"] = page.context["request"].state.csrf_token
        url = guest.post(new, json=data).json()["url"]
        assert guest.post(new, json=data).status_code == 409
        for extra in ({"product_id": 2}, {"sale_price": 500}, {"factor": "0.0001"}):
            assert guest.post(new, json=dict(data, lines=[MANUAL | extra])).status_code == 422
        row = guest.get(url).context["lines"][0]
        assert not row.sale_price and row.vat_pct == 21 and row.proposed == 22800
        version = str(row.version)
        review = url + "/aprobar"
        for route in (review, ROOT + "/fichas?q=abc", ROOT + "/fichas/1"):
            assert guest.get(route).status_code == 403
        assert guest.post(review, json={"lines": [{"position": 1, "version": version}]}).status_code == 403
        proposal = url + "/1/propuesta"
        values = dict(ROCKLETS, version=version, proposed=22222, factor="9.125", markup=30)
        assert guest.post(proposal, json=dict(values, product_id=1)).status_code == 422
        assert guest.post(proposal, json=values).status_code == 200
        assert guest.post(proposal, json=values).status_code == 409
        assert guest.post(url + "/1/duplicar", json={"version": version}).status_code == 409
        for params in ({"code": "R1"}, {"name": " ROCKLETS "}):
            memory = guest.get(ROOT + "/anterior", params=dict(params, supplier_id=data["supplier_id"])).json()
            assert memory == {"sale_unit": "kg", "markup": "30.0000", "factor": "9.125"}
        row = client.get(review).context["lines"][0]
        assert row.proposed == 22222 and row.sale_price is None
        decision = {"lines": [{"position": 1, "version": str(row.version)}]}
        assert client.post(review, json=decision).status_code == 200
        assert client.post(review, json=decision).status_code == 409
        page = guest.get(url)
        assert "Solo en ARCA" in page.text
        row = page.context["lines"][0]
        assert row.sale_price == 22222 and not row.proposed
        assert row.product_id is None
        with SessionLocal() as db:
            assert supplier_current.latest_approved_costs(db, [1]) == {}
            assert supplier_current.current_markups(db, [1]) == {}
        assert guest.post(url + "/1/duplicar", json={"version": str(row.version)}).status_code == 200
        copy = client.get(url).context["lines"][1]
        assert not copy.product_id and not copy.sale_price and copy.factor == row.factor


@pytest.mark.parametrize("status", ["applied", "conflict"])
def test_order_publication(client, monkeypatch, status):
    class Fake:
        price = 300

        def product(self, product_id):
            return dys_prices.PriceState(product_id, self.price, "a"*64, True)

        def reconcile(self, batch_id, operations):
            op, = operations
            assert op["expected_price_ars"] == 300 and op["expected_revision"] == "a"*64
            assert op["new_price_ars"] == 22800
            return {"results": [{"operation_id": op["operation_id"], "status": status}]}

    fake = Fake()
    monkeypatch.setattr(dys_prices, "configured_client", lambda: fake)
    product = CatalogProduct("60", "Rocklets", sale_unit="unidad")
    monkeypatch.setattr(app.state, "restock_product_fetch", lambda key: product)
    key = seed_presentations(product)["60"][0]
    data = manual_data(lines=[MANUAL, MANUAL])
    url = client.post(ROOT + "/nuevo", json=data).json()["url"]
    assert client.get(ROOT + "/fichas?q=rock").json()[0]["id"] == key
    live = client.get(ROOT + f"/fichas/{key}").json()
    review = url + "/aprobar"
    lines = [dict(position=r.position, version=str(r.version), product_id=key, expected=live["expected"],
                  unit=live["unit"], revision=live["revision"]) for r in client.get(review).context["lines"]]
    assert client.post(review, json={"lines": lines}).status_code == 409
    payload = {"lines": lines[:1]}
    fake.price += 1
    assert client.post(review, json=payload).status_code == 409
    fake.price -= 1
    with monkeypatch.context() as patch:
        patch.setattr(app.state, "restock_product_fetch", lambda key: None)
        assert client.post(review, json=payload).status_code == 400
    assert client.post(review, json=payload).status_code == 200
    assert "Publicando" in client.get(url).text
    original = client.get(url).context["lines"][0]
    assert client.post(url + "/1/duplicar", json={"version": str(original.version)}).is_success
    with SessionLocal.begin() as db:
        child = db.get(ReceivedOrderLine, (original.order_id, 3))
        assert child.sale_price is None
        child.operation_id = original.operation_id
        version = str(child.version)
    assert client.post(url + "/3/quitar", json={"version": version}).status_code == 409
    assert supplier_price_publication.process_one() and supplier_price_publication.process_one()
    assert not supplier_price_publication.process_one()
    assert ("Publicado" if status == "applied" else "Rechazado · Conflicto") in client.get(url).text
    next_url = client.post(ROOT + "/nuevo", json=dict(data, number="", lines=[MANUAL])).json()["url"]
    assert client.get(next_url).context["lines"][0].product_id == key


def test_approved_child_counts_until_another_proposal_overwrites_terms(client, monkeypatch):
    class Fake:
        def product(self, product_id):
            return dys_prices.PriceState(product_id, 300, "a" * 64, True)

    monkeypatch.setattr(dys_prices, "configured_client", Fake)
    product = CatalogProduct("60", "Rocklets", sale_unit="unidad")
    monkeypatch.setattr(app.state, "restock_product_fetch", lambda key: product)
    key = seed_presentations(product)["60"][0]
    url = client.post(ROOT + "/nuevo", json=manual_data()).json()["url"]
    parent = client.get(url).context["lines"][0]
    assert client.post(url + "/1/duplicar", json={"version": str(parent.version)}).is_success
    child = client.get(url).context["lines"][1]
    terms = dict(cost=100, factor=3, vat_included=True, markup=55, sale_unit="unidad")
    assert client.post(url + "/2/propuesta", json=dict(terms, version=str(child.version))).is_success
    row = client.get(url).context["lines"][1]
    review = dict(position=2, version=str(row.version), product_id=key, expected=300,
                  revision="a" * 64, unit="unidad")
    assert client.post(url + "/aprobar", json={"lines": [review]}).is_success
    with SessionLocal() as db:
        current = supplier_current.latest_approved_costs(db, [key])[key]
        assert current.ref == f"{parent.order_id}/2" and current.sale_unit == "unidad"
        assert current.effective_cost == Decimal("33." + "3" * 40)
        assert supplier_current.current_markups(db, [key])[key] == (55, current.ref)
    row = client.get(url).context["lines"][1]
    assert client.post(url + "/2/propuesta", json=dict(terms, markup=80, version=str(row.version))).is_success
    with SessionLocal() as db:
        assert supplier_current.latest_approved_costs(db, [key]) == {}
        assert supplier_current.current_markups(db, [key]) == {}


def test_confirm_pending(client):
    save = sample(client) + "/pedido/guardar"
    detail = client.post(save, json=ORDER).json()["url"]
    row = client.get(detail).context["lines"][0]
    assert str(row.cost) == "774.66" and row.factor == 10 and row.vat_pct == 21
    assert client.post(detail + "/1/duplicar", json={"version": str(row.version)}).is_success
    row = client.get(detail).context["lines"][0]
    assert client.post(detail + "/1/propuesta", json=dict(ROCKLETS, version=str(row.version))).is_success
    token = client.post(save, json=ORDER).json()["confirm"]
    row = client.get(detail).context["lines"][0]
    assert row.proposed == 22800 and row.sale_price == 1400
    assert row.sale_unit == "kg" and "por pack x10" in client.get(detail).text
    assert client.post(save, json=dict(ORDER, replace_token=token)).json()["url"] == detail
    assert len(client.get(detail).context["lines"]) == 1


def test_short_names():
    short = received_orders.suggest_short_name
    assert short("Caja multiuso sin visor 25 x 25 x 10 cm") == "Caja s/visor 25x25x10"
    assert short("Vaso descartable traslúcido x10u. RAF 1234") == "Vaso desc. trasl."
    assert short("Chocolate Colonial")
    assert short("Celofán x 50 hojas") == "Celofán"
    names = ["Caja con visor 1019/44 x10u. FF (CH19)", "Caja con visor x10u. FF CH23",
             "Caja con visor x10u. FF CH23", "Caja con visor especial para cumpleaños color verde"]
    rows = [ReceivedOrderLine(name=name, code=str(i), position=i) for i, name in enumerate(names, 1)]
    received_orders.label_lines(rows)
    assert len({r.label for r in rows}) == len(rows)
    assert all(r.suggestion and len(r.suggestion) <= 32 for r in rows)
    # La maqueta privada sólo está disponible en el árbol de trabajo local.
    mockup = Path(".maqueta/planilla.html")
    if mockup.exists():
        examples, _ = json.JSONDecoder().raw_decode(mockup.read_text(encoding="utf8").split("const DATA=")[1])
        labels = [short(example[3]) for example in examples]
        assert len(set(labels)) == len(examples) == 26
        assert all(label and len(label) <= 32 for label in labels)


def test_units_per_sale():
    from types import SimpleNamespace as Row
    count = received_orders.units_per_sale
    for name, unit, expected in (
        ("Bandeja nº3 1/2kg (18x26cm) x10u. RAF 6203", "pack", 10), ("Caja (22x13.8x5) 1019/44 x10u. FF", "pack", 10),
        ("Disco 26cm x10 RAF 5600", "pack", 10), ("Celofán 70cmx90cm nº5 x 50 hojas", "paquete", 50),
        ("Caja 25 x 25 x 10 cm", "pack", 1), ("Demo x500 gr", "paquete", 1), ("Demo", "pack x15", 15), ("Demo x10u", "unidad", 1),
    ):
        assert count(Row(name=name, sale_unit=unit)) == expected, name


def test_guest_forms(client):
    data = manual_data(lines=[dict(MANUAL, sale_unit="pack x10", factor=2), dict(MANUAL, name="Otro")])
    with TestClient(app) as guest:
        guest.headers["x-csrf-token"] = guest.get(ROOT).context["request"].state.csrf_token
        url = guest.post(ROOT + "/nuevo", json=data).json()["url"]

        def post(row, action):
            return guest.post(f"{url}/{row.position}/{action}", json={"version": str(row.version)})

        first, second = guest.get(url).context["lines"]
        assert post(first, "quitar").status_code == 409
        assert post(first, "duplicar").is_success
        assert post(first, "duplicar").status_code == 409
        child = guest.get(url).context["lines"][1]
        assert child.sale_unit == "unidad" and child.factor == 20
        assert post(child, "duplicar").is_success
        rows = guest.get(url).context["lines"]
        assert [(r.position, r.parent_position) for r in rows] == [(1, None), (3, 1), (4, 1), (2, None)]
        assert post(rows[1], "quitar").is_success
        assert guest.post(url + "/4/propuesta", json=dict(ROCKLETS, version=str(rows[2].version))).is_success
        row = guest.get(url).context["lines"][1]
        assert client.post(url + "/aprobar", json={"lines": [dict(position=4, version=str(row.version))]}).is_success
        assert post(guest.get(url).context["lines"][1], "quitar").status_code == 409


def test_guest_batch_atomic(client):
    with TestClient(app) as guest:
        guest.headers["x-csrf-token"] = guest.get(ROOT).context["request"].state.csrf_token
        data = manual_data(lines=[MANUAL, dict(MANUAL, name="Azúcar")])
        url = guest.post(ROOT + "/nuevo", json=data).json()["url"]
        rows = guest.get(url).context["lines"]
        lines = [dict(ROCKLETS, position=r.position, version=str(r.version), factor="20") for r in rows]
        lines[0].update(short_name="<b>Test</b>", proposed=1234)
        batch = url + "/propuestas"
        for invalid in (dict(lines[1], factor=0), dict(lines[1], short_name="x"*41), dict(lines[1], product_id=1)):
            assert guest.post(batch, json={"lines": [lines[0], invalid]}).status_code == 422
        assert guest.post(batch, json={"lines": lines*501}).status_code == 422
        assert guest.post(batch, json={"lines": [lines[0]]*2}).status_code == 409
        assert guest.post(batch, json={"lines": [lines[1]]}).is_success
        conflict = guest.post(batch, json={"lines": lines})
        assert conflict.status_code == 409 and "Azúcar" in conflict.text
        first, second = guest.get(url).context["lines"]
        assert first.version == rows[0].version and first.short_name is None
        lines[1]["version"] = str(second.version)
        assert guest.post(batch, json={"lines": lines}).is_success
        page = guest.get(url)
        first, second = page.context["lines"]
        assert first.name == MANUAL["name"] and first.short_name == "<b>Test</b>"
        assert "&lt;b&gt;Test&lt;/b&gt;" in page.text
        assert (first.proposed, second.proposed) == (1234, 11400)
