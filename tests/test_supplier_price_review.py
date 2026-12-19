from sqlalchemy import text
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from html import unescape
import json
import re
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.main import app
from app.models.business import Supplier
from app.models.settings import User
from app.models.billing import utcnow
from app.models.supplier_prices import (
    SupplierMarkupRevision, SupplierPriceBatch, SupplierPriceDecision, SupplierPriceOperation,
    SupplierPriceOriginal, SupplierPricePublication,
)
from app.services import dys_prices, supplier_current, supplier_price_publication as publication
from app.services.access import COOKIE, start_session
from app.services.restock_catalog import CatalogProduct
from app.services.supplier_prices import record_price_list
from tests.test_migrations import migrate, scratch_database
from tests.test_supplier_prices import add_supplier, approve, price_row, seed_presentations


class PriceCatalog:
    def __init__(self):
        self.edits = {}

    def product(self, product_id):
        return self.edits.get(product_id, dys_prices.PriceState(product_id, 0 if product_id == 7 else 1400, "a" * 64, True))


@pytest.fixture(autouse=True)
def price_catalog(monkeypatch):
    catalog = PriceCatalog()
    monkeypatch.setattr(dys_prices, "configured_client", lambda: catalog)
    return catalog


def batches(client):
    supplier = add_supplier()
    products = seed_presentations(*(
        CatalogProduct(str(index), name, sale_unit="unidad") for index, name in enumerate(
            ("Guirnalda", "Bolsa", "Caja", "Ausente"), 1,
        )
    ))
    first = price_row(client, supplier, (
        b"0000123;Guirnalda;1.000,00\n000BAJ;Bolsa;1.000,00\n"
        b"000B12;Caja;12.000,00\n000AUS;Ausente;100,00\n"
    ))
    for line, product in enumerate(products.values(), 2):
        assert approve(client, first.rsplit("/", 1)[0] + f"/{line}", product,
                       conversion="12" if line == 4 else "1").status_code == 303
    second = price_row(client, supplier, (
        b"0000123;Guirnalda;2.400,00\n000BAJ;Bolsa;900,00\n000B12;Caja;12.000,00\n"
        b"000SIN;Sin asociar;875,00\n000ERR;Costo mal escrito;error\n"
    ), date(2027, 2, 8))
    return tuple(path.split("/filas")[0] + "/precios" for path in (first, second))


def selection(page):
    return {int(line): f"{line}:{version}" for line, version in
            re.findall(r'name="filas" value="(\d+):([a-f0-9]{64})"', page.text)}


def preview(client, path, selections, **fields):
    return client.post(path + "/previsualizar", data={"filas": list(selections), **fields})


def payload(page):
    assert page.status_code == 200, page.text
    return unescape(re.search(r'name="payload" value="([^"]+)"', page.text)[1])


def reviewer(username, role):
    with SessionLocal() as db:
        user = User(username=username, role=role, password_hash="prueba")
        db.add(user)
        db.flush()
        token, csrf = start_session(db, user)
        return TestClient(app, cookies={COOKIE: token}, headers={"x-csrf-token": csrf})


def approved_order(client, monkeypatch, supplier, product, key, day, *, number="007", unit="unidad"):
    monkeypatch.setattr(app.state, "restock_product_fetch", lambda external_id: product)
    line = dict(code="001", name="Bolsa", quantity="1", cost="1000", factor="10", vat_pct=21, markup="55", sale_unit=unit)
    data = dict(supplier_id=supplier, number=number, order_date=day, lines=[line])
    url = client.post("/precios-pedidos/nuevo", json=data).json()["url"]
    row = client.get(url).context["lines"][0]
    review = dict(position=1, version=str(row.version), product_id=key, expected=1400,
                  revision="a" * 64, unit=product.sale_unit)
    assert client.post(url + "/aprobar", json={"lines": [review]}).status_code == 200
    return row.order_id


@pytest.mark.parametrize("amount,changed", [("1.210,00", False), ("1.210,04", False), ("1.210,05", True)])
def test_order_cost_and_markup_in_next_list(client, monkeypatch, amount, changed):
    supplier = add_supplier()
    product = CatalogProduct("60", "Bolsa", sale_unit="unidad")
    link = seed_presentations(product)["60"]
    first = price_row(client, supplier, b"001;Bolsa;800,00\n")
    assert approve(client, first, link, conversion="10").status_code == 303
    first_url = first.split("/filas")[0] + "/precios"
    fields = {"action-2": "approved", "markup-2": "60", "remember-2": "1", "price-2": "200"}
    first_data = payload(preview(client, first_url, [selection(client.get(first_url))[2]], **fields))
    assert client.post(first_url + "/confirmar", data={"payload": first_data}, follow_redirects=False).status_code == 303
    path = price_row(client, supplier, f"001;Bolsa;{amount}\n".encode(), date(2027, 2, 3))
    url = path.split("/filas")[0] + "/precios"
    old = client.get(url).context["items"][0]
    order_id = approved_order(client, monkeypatch, supplier, product, link[0], "2027-02-02")
    page = client.get(url)
    item, = page.context["items"]
    assert item.previous == 121 and item.previous_source == ("pedido", f"{order_id}/1")
    assert "aprobado en pedido N° 007 del 02/02" in page.text
    assert item.markup_pct == 55 and item.markup_id == old.markup_id and item.markup_id is not None
    assert not item.blocker and old.version != item.version
    assert selection(client.get(url + "?estado=cambios")) == (selection(page) if changed else {})
    with SessionLocal() as db:
        past = supplier_current.latest_approved_costs(db, [link[0]], as_of=date(2027, 2, 1))[link[0]]
        assert (past.source, past.effective_cost) == ("lista", 80)
        assert supplier_current.current_markups(db, [link[0]], as_of=date(2027, 2, 1))[link[0]][0] == 60
        assert supplier_current.current_markups(db, [link[0]])[link[0]] == (55, f"{order_id}/1")

    data = dict(supplier_id=supplier, order_date="2027-02-04", lines=[
        dict(name="Bolsa", code="001", quantity="1", cost=1000),
        dict(name="Bolsa", code="001", quantity="1", cost=1000, markup=0),
    ])
    manual = client.post("/precios-pedidos/nuevo", json=data).json()["url"]
    assert [line.markup for line in client.get(manual).context["lines"]] == [55, 0]
    save = path.split("/filas")[0] + "/pedido/guardar"
    lines = [dict(code="001", name="Bolsa", sale_unit="unidad", sale_price=200)]
    saved = client.post(save, json=dict(number="008", order_date="2027-02-04", lines=lines)).json()["url"]
    assert client.get(saved).context["lines"][0].markup == 55


@pytest.mark.parametrize("markup", [40, 60])
def test_same_day_order_does_not_block_and_list_can_supersede_it(client, monkeypatch, markup):
    supplier = add_supplier()
    product = CatalogProduct("60", "Bolsa", sale_unit="unidad")
    link = seed_presentations(product)["60"]
    path = price_row(client, supplier, b"001;Bolsa;150,00\n")
    assert approve(client, path, link).status_code == 303
    url = path.split("/filas")[0] + "/precios"
    approved_order(client, monkeypatch, supplier, product, link[0], "2027-02-01", number="")
    page = client.get(url)
    item, = page.context["items"]
    assert not item.blocker and item.previous == 121 and item.markup_id is None
    assert "aprobado en pedido del 01/02" in page.text
    fields = {"action-2": "approved", "markup-2": str(markup), "remember-2": "1", "price-2": "300"}
    data = payload(preview(client, url, [selection(page)[2]], **fields))
    assert client.post(url + "/confirmar", data={"payload": data}, follow_redirects=False).status_code == 303
    assert "aprobado en pedido del 01/02" in client.get(url).text
    with SessionLocal() as db:
        latest = supplier_current.latest_approved_costs(db, [link[0]])[link[0]]
        assert (latest.source, latest.effective_cost, latest.markup_pct) == ("lista", 150, markup)
        assert db.scalars(select(SupplierMarkupRevision)).one().previous_pct == 55
        assert supplier_current.current_markups(db, [link[0]])[link[0]][0] == markup
    params = dict(supplier_id=supplier, code="001", order_date="2027-02-02")
    assert Decimal(client.get("/precios-pedidos/anterior", params=params).json()["markup"]) == markup
    line = dict(name="Bolsa", quantity="1", code="001", cost=1000)
    manual = client.post("/precios-pedidos/nuevo", json=dict(supplier_id=supplier, order_date="2027-02-02",
                                                             lines=[line])).json()["url"]
    assert client.get(manual).context["lines"][0].markup == markup


def test_order_with_other_unit_only_updates_markup_and_invalidates_selection(client, monkeypatch):
    supplier = add_supplier()
    product = CatalogProduct("60", "Bolsa", sale_unit="unidad")
    link = seed_presentations(product)["60"]
    path = price_row(client, supplier, b"001;Bolsa;150,00\n")
    assert approve(client, path, link).status_code == 303
    url = path.split("/filas")[0] + "/precios"
    approved_order(client, monkeypatch, supplier, product, link[0], "2027-01-30", unit="pack")
    page = client.get(url)
    item, = page.context["items"]
    assert item.previous is None and item.markup_pct == 55
    approved_order(client, monkeypatch, supplier, product, link[0], "2027-01-31", unit="pack", number="008")
    assert client.post(url + "/seleccionar", data={"filas": [selection(page)[2]]}).status_code == 409


def test_partial_review_handles_edits_alerts_rejection_and_reload(client):
    first, path = batches(client)
    assert "5 filas para revisar" not in client.get("/listas-de-proveedores").text
    assert "4 filas para revisar" in client.get("/listas-de-proveedores").text
    listing = client.get(path + "?umbral=30")
    assert listing.status_code == 200, listing.text
    assert all(value in listing.text for value in (
        "+140 %", "−10 %", "Sin cambios", "Extraordinaria", "Pendiente de vincular", "$ 3.360,00",
    ))
    assert "Extraordinaria" not in client.get(path).text
    assert "000AUS" in client.get(path + "?estado=ausentes").text
    assert "000AUS" in client.get(first).text
    tokens = selection(listing)
    assert client.post(path + "/seleccionar").status_code == 422
    build = client.post(path + "/seleccionar", data={"filas": [tokens[2], tokens[5]]})
    assert build.status_code == 200 and set(selection(build)) == {2, 5}
    assert client.get(path + "/editar", params={"fila": tokens[3]}).status_code == 200

    fields = {
        "action-2": "approved", "markup-2": "52,5", "expected-2": "1400", "direction-2": "arriba",
        "step-2": "100", "remember-2": "1", "action-5": "discarded", "reason-5": "Falta revisar el código",
    }
    invalid = preview(client, path, [tokens[2], tokens[5]], **dict(fields, **{"reason-5": ""}))
    assert invalid.status_code == 422 and "Ingresá el motivo" in invalid.text
    confirmed = preview(client, path, [tokens[2], tokens[5]], **fields)
    assert "$ 3.660,00" in confirmed.text and "$ 3.700,00" in confirmed.text
    data = payload(confirmed)
    with SessionLocal() as db:
        for model in (SupplierPriceDecision, SupplierMarkupRevision):
            assert db.scalar(select(func.count()).select_from(model)) == 0
    edited = client.post(path + "/confirmar", data={"payload": data, "volver": "1"})
    assert edited.status_code == 200 and 'value="52,5"' in edited.text
    no_csrf = TestClient(app, cookies={COOKIE: client.cookies.get(COOKIE)})
    assert no_csrf.post(path + "/confirmar", data={"payload": data}).status_code == 403
    operator = reviewer("operador", "operator")
    assert operator.get(path).status_code == 403
    assert operator.post(path + "/confirmar", data={"payload": data}).status_code == 403
    saved = client.post(path + "/confirmar", data={"payload": data}, follow_redirects=False)
    assert saved.status_code == 303
    assert client.post(path + "/confirmar", data={"payload": data}).status_code == 409
    reloaded = client.get(saved.headers["location"])
    assert all(value in reloaded.text for value in (
        "Lista para enviar", "Falta revisar el código", "$ 3.700,00", "+140 %", "admin",
    ))
    assert set(selection(reloaded)) == {3, 4, 6}
    assert "000SIN" in client.get(path + "?estado=descartadas").text
    assert "000SIN" not in client.get(path + "?estado=pendientes").text
    with SessionLocal() as db:
        approved, discarded = db.scalars(select(SupplierPriceDecision).order_by(SupplierPriceDecision.line_number)).all()
        assert (approved.state, approved.line_number, approved.effective_cost, approved.approved_price,
                approved.expected_price, approved.snapshot["external_id"]) == ("approved", 2, 2400, 3700, 1400, "1")
        assert (discarded.state, discarded.line_number, discarded.approved_price) == ("discarded", 5, None)
        markup = db.scalars(select(SupplierMarkupRevision)).one()
        assert markup.markup_pct == Decimal(approved.snapshot["markup_pct"]) == Decimal("52.5")
        assert markup.cost_revision_id == approved.cost_revision_id


def test_simultaneous_reviewers_conflict_and_losing_selection_stays_pending(client):
    _, path = batches(client)
    second = reviewer("revisora", "admin")
    tokens = selection(client.get(path))
    first_payload = payload(preview(client, path, [tokens[2]],
                                    **{"action-2": "approved", "markup-2": "40", "expected-2": "1400"}))
    second_payload = payload(preview(second, path, [tokens[2], tokens[3]], **{
        "action-2": "approved", "markup-2": "60", "expected-2": "1400",
        "action-3": "approved", "markup-3": "40", "expected-3": "1400", "price-3": "1200",
    }))
    gate = Barrier(2)

    def submit(instance, data):
        gate.wait(timeout=5)
        return instance.post(path + "/confirmar", data={"payload": data}, follow_redirects=False).status_code

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(submit, client, first_payload)
        other = pool.submit(submit, second, second_payload)
        result = first.result(timeout=10), other.result(timeout=10)
    assert sorted(result) == [303, 409]
    with SessionLocal() as db:
        saved = db.scalars(select(SupplierPriceDecision).order_by(SupplierPriceDecision.line_number)).all()
        assert [decision.line_number for decision in saved] == ([2] if result[0] == 303 else [2, 3])
        assert {db.get(User, row.decided_by).username for row in saved} == ({"admin"} if result[0] == 303 else {"revisora"})
        assert db.scalar(select(func.count()).select_from(SupplierMarkupRevision)) == 0


def test_preview_checks_fractional_prices_and_revalidates_problematic_rows_before_saving(client):
    supplier = add_supplier()
    product = seed_presentations(CatalogProduct("7", "Alta", sale_unit="unidad"))["7"]
    row = price_row(client, supplier, b"000ALT;Alta;750,50\n000SIN;No vinculado;875,00\n")
    assert approve(client, row, product).status_code == 303
    path = row.split("/filas")[0] + "/precios"
    tokens = selection(client.get(path))
    fields = {"action-2": "approved", "markup-2": "40", "expected-2": "0"}
    assert preview(client, path, [tokens[2]], **fields).status_code == 422
    good = payload(preview(client, path, [tokens[2]], **dict(fields, **{"price-2": "1050"})))
    actions = json.loads(good)
    actions.append({**actions[0], "line": 3, "version": tokens[3].split(":")[1]})
    denied = client.post(path + "/confirmar", data={"payload": json.dumps(actions)})
    assert denied.status_code == 422 and "Pendiente de vincular" in denied.text
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SupplierPriceDecision)) == 0


def test_approval_requires_the_same_dys_revision_and_queues_only_approved_rows(client, price_catalog):
    _, path = batches(client)
    tokens = selection(client.get(path))
    approved = {"action-2": "approved", "markup-2": "40", "price-2": "3700"}
    data = payload(preview(client, path, [tokens[2]], **approved))
    assert json.loads(data)[0]["revision"] == "a" * 64
    price_catalog.edits[1] = dys_prices.PriceState(1, 1400, "b" * 64, True)
    reply = client.post(path + "/confirmar", data={"payload": data})
    assert reply.status_code == 409 and "cambió el precio o la revisión" in reply.text
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SupplierPriceDecision)) == 0
        assert db.scalar(select(func.count()).select_from(SupplierPricePublication)) == 0

    data = payload(preview(client, path, [tokens[2]], **approved))
    assert client.post(path + "/confirmar", data={"payload": data}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        job = db.scalars(select(SupplierPricePublication)).one()
        operation = db.scalars(select(SupplierPriceOperation)).one()
        decision = db.get(SupplierPriceDecision, operation.decision_id)
        assert operation.operation_id == decision.id and operation.publication_id == job.id
        assert (operation.expected_price, operation.expected_revision, operation.new_price) == (1400, "b" * 64, 3700)
        assert job.sent_at is None and decision.snapshot["expected_revision"] == "b" * 64


def test_unconfirmed_legacy_price_and_conflict_need_a_fresh_approval(client, price_catalog, monkeypatch):
    _, path = batches(client)
    token = selection(client.get(path))[2]
    data = payload(preview(client, path, [token], **{"action-2": "approved", "markup-2": "40"}))
    assert client.post(path + "/confirmar", data={"payload": data}, follow_redirects=False).status_code == 303
    with SessionLocal.begin() as db:
        # Recrear una aprobación anterior a 0035, que sólo conocía el precio manual.
        operation = db.scalars(select(SupplierPriceOperation)).one()
        decision = db.get(SupplierPriceDecision, operation.decision_id)
        decision.snapshot = {key: value for key, value in decision.snapshot.items() if key != "expected_revision"}
        db.delete(operation)
        db.flush()
        db.delete(db.get(SupplierPricePublication, operation.publication_id))
        decision_id = decision.id
    history_url, edit_url = path + "/2/publicaciones", path + "/2/reaprobar"
    assert not publication.process_one()
    assert "Requiere nueva aprobación" in client.get(history_url).text

    price_catalog.edits[1] = dys_prices.PriceState(1, 1700, "b" * 64, True)
    assert "$ 1.700,00" in client.get(edit_url).text
    form = {"expected": "1700", "revision": "b" * 64, "price": "3600"}
    assert client.post(edit_url, data=form, follow_redirects=False).status_code == 303
    assert client.post(edit_url, data=form).status_code == 409

    exchanges = []

    def reconcile(batch_id, rows):
        exchanges.append((batch_id, rows))
        if len(exchanges) == 1:
            raise dys_prices.DysPriceError("Respuesta perdida.")
        return {
            "batch_id": batch_id, "recorded_at": utcnow().isoformat(), "catalog_revision": None,
            "results": [{"status": "conflict", "operation_id": rows[0]["operation_id"]}],
        }

    monkeypatch.setattr(price_catalog, "reconcile", reconcile, raising=False)
    assert publication.process_one() and not exchanges
    assert publication.process_one()
    assert "Respuesta perdida" in client.get(history_url).text
    assert not publication.process_one()
    with SessionLocal.begin() as db:
        db.scalars(select(SupplierPricePublication)).one().retry_at = utcnow() - timedelta(seconds=1)
    assert publication.process_one() and not publication.process_one()
    assert exchanges[0] == exchanges[1]
    failed_id = exchanges[0][1][0]["operation_id"]
    assert "Conflicto" in client.get(history_url).text
    price_catalog.edits[1] = dys_prices.PriceState(1, 1800, "c" * 64, True)
    assert "1.800,00" in client.get(edit_url, params={"hasta": failed_id}).text
    form.update(expected="1800", revision="c" * 64, after=failed_id)
    assert client.post(edit_url, data=form, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        attempts = publication.attempts(db, [decision_id])
        assert [item.operation.expected_price for item in attempts] == [1800, 1700]
        assert attempts[0].operation.operation_id != attempts[1].operation.operation_id
        assert attempts[0].publication.id != attempts[1].publication.id
        assert db.get(SupplierPriceDecision, decision_id).expected_price == 1400


def test_dys_receipt_must_match_every_operation_and_the_confirmed_price():
    operation_id, batch_id = str(uuid4()), str(uuid4())
    operation = {"operation_id": operation_id, "product_id": 1, "expected_price_ars": 1000,
                 "expected_revision": "a" * 64, "new_price_ars": 1200}
    result = {**operation, "status": "applied",
              "current": {"product_id": 1, "price_ars": 1200, "revision": "b" * 64, "active": True}}
    receipt = {"batch_id": batch_id, "recorded_at": utcnow().isoformat(), "catalog_revision": "c" * 64,
               "results": [result]}
    assert dys_prices._receipt(receipt, batch_id, [operation]) == receipt
    for bad in (dict(receipt, catalog_revision=None), dict(receipt, results=[]),
                dict(receipt, results=[result, result]),
                dict(receipt, results=[dict(result, current=dict(result["current"], price_ars=1100))])):
        with pytest.raises(dys_prices.DysPriceError):
            dys_prices._receipt(bad, batch_id, [operation])


def test_review_migration_keeps_originals_and_guards_confirmed_history(scratch_database):
    baseline, revision = "0033_supplier_markup", "0034_supplier_price_review"
    migrate(scratch_database, baseline)
    content = b"Codigo Barra;Descripcion;Precio\n000SIN;Sin asociar;875,00\n"
    with Session(scratch_database) as db:
        supplier = Supplier(name="Prueba migratoria", name_key="prueba migratoria", active=True)
        # Insert explícito: el esquema previo a 0051 no tiene users.active.
        actor_id = db.execute(text("INSERT INTO users (username, password_hash, role) VALUES ('prueba', 'ficticio', 'admin') RETURNING id")).scalar_one()
        db.add(supplier)
        db.flush()
        batch_id, _ = record_price_list(
            db, supplier_id=supplier.id, list_date=date(2027, 2, 1), uploaded_by=actor_id,
            origin="Prueba", filename="lista.csv", content=content,
        )
        db.commit()

    migrate(scratch_database, revision)
    with Session(scratch_database) as db:
        assert db.get(SupplierPriceOriginal, batch_id).content == content
    migrate(scratch_database, baseline, downgrade=True)
    assert "supplier_price_decisions" not in inspect(scratch_database).get_table_names()
    migrate(scratch_database, revision)
    with Session(scratch_database) as db:
        batch = db.get(SupplierPriceBatch, batch_id)
        db.add(SupplierPriceDecision(
            id=uuid4(), batch_id=batch.id, line_number=2, state="discarded", list_date=batch.list_date,
            reason="Prueba de conservación", snapshot={}, decided_by=actor_id,
        ))
        db.commit()
    with pytest.raises(RuntimeError, match="decisiones de precios"):
        migrate(scratch_database, baseline, downgrade=True)
    with Session(scratch_database) as db:
        assert db.scalars(select(SupplierPriceDecision)).one().reason == "Prueba de conservación"
        assert db.get(SupplierPriceOriginal, batch_id).content == content

def test_alberto_vat_rounding_price_lookup_and_manual_fallback(client, price_catalog, monkeypatch):
    supplier = add_supplier("Cotillón Alberto")
    product = seed_presentations(CatalogProduct("33", "Blanco", sale_unit="unidad"))["33"]
    row = price_row(client, supplier, b"779789700285;Blanco;4.614,73\n")
    initial = client.get(row).text
    assert 'value="added" selected' in initial and 'value="21"' in initial
    assert "$ 5.583,82" in initial
    assert approve(client, row, product, vat_mode="added", vat_pct="21").status_code == 303
    price_catalog.edits[33] = dys_prices.PriceState(33, 7000, "a" * 64, True)
    path = row.split("/filas")[0] + "/precios"
    listing = client.get(path)
    assert all(text in listing.text for text in ("$ 7.900,00", "$ 7.000,00", "+12,86 %", "$ 5.583,82"))
    assert "$ 7.900,00" in client.get(row).text
    token = selection(listing)[2]
    editor = client.get(path + "/editar", params={"fila": token})
    assert all(text in editor.text for text in ('value="arriba" selected', 'value="100"', 'value="7000"'))
    fields = {"action-2": "approved", "markup-2": "40", "direction-2": "arriba", "step-2": "100"}
    page = preview(client, path, [token], **fields)
    assert "$ 7.900,00" in page.text and json.loads(payload(page))[0]["revision"] == "a" * 64
    fields["price-2"] = "7850"
    manual = preview(client, path, [token], **fields)
    assert "Precio final manual" in manual.text and "$ 7.850,00" in manual.text
    monkeypatch.setattr(dys_prices, "configured_client", lambda: None)
    assert "Ingresá al editar" in client.get(path).text
    fields["expected-2"] = "7500"
    offline = preview(client, path, [token], **fields)
    assert "$ 7.500,00" in offline.text and "Confirmar decisiones" not in offline.text
    assert client.post(path + "/confirmar", data={"payload": payload(offline)}).status_code == 422
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SupplierPricePublication)) == 0
