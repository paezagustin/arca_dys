from concurrent.futures import ThreadPoolExecutor
from datetime import date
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
from app.models.supplier_prices import SupplierMarkupRevision, SupplierPriceBatch, SupplierPriceDecision, SupplierPriceOriginal
from app.services.access import COOKIE, start_session
from app.services.restock_catalog import CatalogProduct
from app.services.supplier_prices import record_price_list
from tests.test_migrations import migrate, scratch_database
from tests.test_supplier_prices import add_supplier, approve, price_row, seed_presentations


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


def test_review_migration_keeps_originals_and_guards_confirmed_history(scratch_database):
    baseline, revision = "0033_supplier_markup", "0034_supplier_price_review"
    migrate(scratch_database, baseline)
    content = b"Codigo Barra;Descripcion;Precio\n000SIN;Sin asociar;875,00\n"
    with Session(scratch_database) as db:
        supplier = Supplier(name="Prueba migratoria", name_key="prueba migratoria", active=True)
        actor = User(username="prueba", role="admin", password_hash="ficticio")
        db.add_all([supplier, actor])
        db.flush()
        actor_id = actor.id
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
