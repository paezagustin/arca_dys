from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import SessionLocal
from app.main import app
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import (
    SupplierCostRevision, SupplierPriceDecision, SupplierPriceDownload, SupplierPricePart, SupplierPriceSettings,
)
from app.services import supplier_settings
from app.services.access import COOKIE, start_session
from app.services.restock_catalog import CatalogProduct
from tests.test_received_orders import MANUAL
from tests.test_supplier_prices import (
    HEADER, LIST_DATE, add_supplier, approve, bulk_selection, markup_fields, price_row, seed_presentations,
    submit_markup, upload,
)

ROOT = "/proveedores"


def test_admin_only(client):
    supplier = add_supplier()
    paths = (ROOT, f"{ROOT}/{supplier}", f"{ROOT}/{supplier}/configuracion")
    guest = TestClient(app)
    for path in paths:
        assert guest.get(path, follow_redirects=False).status_code == 303
    assert 'href="/proveedores"' not in guest.get("/precios-pedidos").text
    for path in paths:
        assert guest.get(path, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        user = User(username="turno", role="operator", password_hash="simulado")
        db.add(user)
        db.flush()
        token, csrf = start_session(db, user)
    employee = TestClient(app)
    employee.cookies.set(COOKIE, token)
    for path in paths:
        assert employee.get(path).status_code == 403
    assert employee.post(paths[-1], data=SETTINGS, headers={"x-csrf-token": csrf}).status_code == 403
    assert client.get(f"{ROOT}/{supplier + 1}").status_code == 404


def test_orders_and_supplier_filter(client):
    first = add_supplier("Alfa")
    other = add_supplier("Beta")
    archived = add_supplier("Archivado")
    add_supplier("Vacío")
    price_row(client, archived, b"001;Harina;100,00\n")
    with SessionLocal.begin() as db:
        db.get(Supplier, archived).active = False
    order = dict(order_date="2026-12-15", number="A12", lines=[MANUAL, dict(MANUAL, name="Otro", code="R2")])
    new = "/precios-pedidos/nuevo"
    url = client.post(new, json=dict(order, supplier_id=first)).json()["url"]
    other_url = client.post(new, json=dict(order, supplier_id=other)).json()["url"]
    price_row(client, other, b"002;Azucar;100,00\n")
    page = client.get(ROOT)
    assert 'href="/proveedores"' in page.text
    assert [(r.supplier.id, r.mode, r.pending_orders, r.changes) for r in page.context["rows"]] == [
        (first, "Solo pedidos", 1, 0), (other, "Subida manual", 1, 0)]
    detail = client.get(f"{ROOT}/{first}")
    assert detail.context["tab"] == "pedidos"
    assert url in detail.text and other_url not in detail.text
    assert f"{new}?proveedor={first}" in detail.text
    assert "Cargar pedido desde la lista" not in detail.text
    assert [(r.number, r.products, r.pending) for r in detail.context["orders"].items] == [("A12", 2, 2)]
    assert client.get("/precios-pedidos").context["orders"].total == 2
    changes = client.get(f"{ROOT}/{first}?pestana=cambios")
    assert "No hay una lista vigente" in changes.text
    assert changes.context["batches"].total == 0


def test_split_changes_and_rejected_upload(client):
    supplier = add_supplier()
    product = seed_presentations(CatalogProduct("60", "Harina", sale_unit="kg"))["60"]
    path = price_row(client, supplier, b"001;Harina;100,00\n")
    assert approve(client, path, product).status_code == 303
    later = LIST_DATE + timedelta(days=1)
    first = price_row(client, supplier, b"001;Harina;120,00\n", later).split("/filas/")[0]
    second = price_row(client, supplier, b"002;Azucar;100,00\n", later).split("/filas/")[0]
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        db.add(SupplierPriceDownload(
            supplier_id=supplier, attempted_at=now, finished_at=now, state="imported", message="Prueba",
            parts=[SupplierPricePart(number=i, batch_id=UUID(url.split("/")[-1]), partial=True)
                   for i, url in enumerate((first, second), 1)],
        ))
    later_attempt = now + timedelta(hours=1)
    with SessionLocal.begin() as db:
        db.add(SupplierPriceDownload(
            supplier_id=supplier, attempted_at=later_attempt, finished_at=later_attempt,
            state="download_error", message="Error simulado",
        ))
    rejected = upload(client, supplier, HEADER).headers["location"]
    row, = client.get(ROOT).context["rows"]
    assert row.attempt.attempted_at == later_attempt
    assert row.mode == "Automática" and row.success == now and row.changes == 1
    detail = client.get(f"{ROOT}/{supplier}")
    assert detail.context["tab"] == "cambios"
    assert detail.context["batches"].total == 4
    assert "1 candidata sin vincular" in detail.text
    assert f"{first}/precios?estado=cambios" in detail.text and f"{second}/vincular" in detail.text
    assert f"{rejected}/precios" not in detail.text
    assert f"/listas-de-proveedores/nueva?proveedor={supplier}" in detail.text
    orders = client.get(f"{ROOT}/{supplier}?pestana=pedidos")
    assert f"{second}/pedido" in orders.text and f"{rejected}/pedido" not in orders.text


def test_preselected_supplier(client):
    supplier = add_supplier("Alfa")
    archived = add_supplier("Archivado", active=False)
    for path in ("/precios-pedidos/nuevo", "/listas-de-proveedores/nueva"):
        html = client.get(path, params={"proveedor": supplier}).text
        assert f'name="supplier_id" value="{supplier}"' in html and 'value="Alfa"' in html
        for value in ("abc", "3.2", "9" * 40, archived, archived + 1):
            response = client.get(path, params={"proveedor": value})
            assert response.status_code == 200 and 'name="supplier_id" value=""' in response.text


SETTINGS = dict(version=0, update_mode="automatica", schedule="Todos los días 04:00",
                vat_mode="included", vat_pct="10,5", markup_pct="50", notes="<nota>")


@pytest.mark.parametrize("name,mode,rate", [("Cotillón Alberto", "added", "21"), ("Be Natural", "none", "")])
def test_defaults_without_settings(client, name, mode, rate):
    supplier = add_supplier(name)
    with SessionLocal() as db:
        assert supplier_settings.defaults(db, db.get(Supplier, supplier)) == (
            {"vat_mode": mode, "vat_pct": rate, "vat_recoverable": ""}, Decimal(40))
    path = price_row(client, supplier, b"001;Harina;1.000,00\n")
    batch = path.split("/filas/")[0]
    lines = client.post(batch + "/pedido", data={"pasted": "001"}).context["lines"]
    assert lines[0]["sale_price"] == (1700 if rate else 1400)
    saved = client.post(batch + "/pedido/guardar", json=dict(number="1", order_date="2027-02-01", lines=lines))
    manual = client.post("/precios-pedidos/nuevo", json=dict(supplier_id=supplier, order_date="2027-02-02",
                         lines=[dict(name="Otro", quantity="1", cost="1000")]))
    for response in (saved, manual):
        line, = client.get(response.json()["url"]).context["lines"]
        assert (line.vat_pct, line.vat_included, line.markup) == (int(rate or 0), False, 40)
    with SessionLocal() as db:
        assert db.get(SupplierPriceSettings, supplier) is None


def test_settings_form_csrf_version_and_summary(client):
    supplier = add_supplier()
    price_row(client, supplier, b"001;Harina;100,00\n")
    detail = f"{ROOT}/{supplier}"
    url = detail + "/configuracion"
    form = client.get(url)
    assert form.context["values"]["update_mode"] == "subida_manual"
    assert 'name="version" value="0"' in form.text
    token = client.headers.pop("x-csrf-token")
    assert f'name="csrf_token" value="{token}"' in form.text
    assert client.post(url, data=SETTINGS).status_code == 403
    assert client.post(url, data=dict(SETTINGS, csrf_token="vencido")).status_code == 403
    result = client.post(url, data=dict(SETTINGS, csrf_token=token), follow_redirects=False)
    assert result.status_code == 303 and result.headers["location"].startswith(detail + "?")
    assert "Configuración guardada" in client.get(result.headers["location"]).text
    for path in (ROOT, detail):
        text = client.get(path).text
        assert "Automática" in text and SETTINGS["schedule"] in text and url in text
    assert "&lt;nota&gt;" in client.get(url).text
    client.headers["x-csrf-token"] = token
    assert client.post(url, data=SETTINGS).status_code == 409
    with SessionLocal() as db:
        row = db.get(SupplierPriceSettings, supplier)
        assert row.version == 1 and row.updated_at and db.get(User, row.updated_by).username == "admin"
    changes = dict(SETTINGS, version=1, markup_pct="0")
    assert client.post(url, data=changes, follow_redirects=False).status_code == 303
    assert client.post(url, data=dict(changes, markup_pct="75")).status_code == 409
    with SessionLocal() as db:
        assert supplier_settings.defaults(db, db.get(Supplier, supplier))[1] == 0
    assert client.post(url, data=dict(SETTINGS, version=2, markup_pct="")).status_code == 200
    with SessionLocal() as db:
        assert db.get(SupplierPriceSettings, supplier).markup_pct is None
        assert supplier_settings.defaults(db, db.get(Supplier, supplier))[1] == 40


def test_invalid_settings(client):
    supplier = add_supplier()
    url = f"{ROOT}/{supplier}/configuracion"
    for invalid in (dict(vat_mode="none"), dict(vat_mode="otro"), dict(vat_pct="0"), dict(vat_pct="101"),
                    dict(markup_pct="-1"), dict(markup_pct="1,00001"), dict(markup_pct="1000"),
                    dict(schedule="x" * 81), dict(update_mode="otra")):
        assert client.post(url, data=SETTINGS | invalid).status_code == 422
    with SessionLocal() as db:
        assert db.get(SupplierPriceSettings, supplier) is None


def test_configured_prices_and_explicit_overrides(client):
    supplier = add_supplier("Cotillón Alberto")
    url = f"{ROOT}/{supplier}/configuracion"
    assert client.post(url, data=SETTINGS, follow_redirects=False).status_code == 303
    product = seed_presentations(CatalogProduct("60", "Harina", sale_unit="kg"))["60"]
    path = price_row(client, supplier, b"001;Harina;1.000,00\n002;Azucar;1.000,00\n")
    batch = path.split("/filas/")[0]
    initial = client.get(path)
    assert initial.context["values"]["vat_mode"] == "included"
    assert initial.context["merchandise"] == 1000
    assert approve(client, path, product, vat_mode="added", vat_pct="21").status_code == 303
    item = client.get(batch + "/precios").context["items"][0]
    assert item.markup_pct == 50 and item.amount == 1210
    lines = client.post(batch + "/pedido", data={"pasted": "001\n002"}).context["lines"]
    assert [line["sale_price"] for line in lines] == [1900, 1500]
    saved = client.post(batch + "/pedido/guardar", json=dict(number="1", order_date="2027-02-01", lines=lines))
    linked, new = client.get(saved.json()["url"]).context["lines"]
    assert (linked.markup, linked.vat_pct, linked.vat_included) == (50, 21, False)
    assert (new.markup, new.vat_pct, new.vat_included) == (50, Decimal("10.5"), True)
    draft = dict(line=3, name="Azúcar", category=1, unit="unidad", factor="1", price=1500)
    assert client.post(batch + "/borradores", json=[draft]).is_success

    assert submit_markup(client, path, markup_fields(client, path), "remember", "60").status_code == 303
    assert "Volver al 50 %" in client.get(path).text and "Anterior 50 %" in client.get(path).text
    assert client.get(batch + "/precios").context["items"][0].markup_pct == 60
    assert submit_markup(client, path, markup_fields(client, path), "reset").status_code == 303
    assert client.get(batch + "/precios").context["items"][0].markup_pct == 50

    defaults = client.get("/precios-pedidos/predeterminados", params={"supplier_id": supplier}).json()
    assert defaults == {"vat_included": True, "vat_pct": "10.5", "markup": "50"}
    assert client.get(f"/precios-pedidos/nuevo?proveedor={supplier}").context["defaults"] == defaults
    line = dict(name="Otro", quantity="1", cost="1000")
    manual = client.post("/precios-pedidos/nuevo", json=dict(supplier_id=supplier, order_date="2027-02-02",
                         lines=[line, dict(line, vat_pct=21, vat_included=False, markup=0)]))
    first, second = client.get(manual.json()["url"]).context["lines"]
    assert (first.markup, first.vat_pct, first.vat_included, first.proposed) == (50, Decimal("10.5"), True, 1500)
    assert (second.markup, second.vat_pct, second.vat_included, second.proposed) == (0, 21, False, 1300)
    with SessionLocal() as db:
        assert not db.scalar(select(SupplierPriceDecision.id))


def test_bulk_settings_and_stale_vat(client):
    supplier = add_supplier()
    config = f"{ROOT}/{supplier}/configuracion"
    seed_presentations(CatalogProduct("50", "Manga", sale_unit="pack", manufacturer_code="001"))
    path = price_row(client, supplier, b"001;Manga x10u;1.000,00\n")
    url = path.split("/filas/")[0] + "/vincular"
    assert client.post(config, data=SETTINGS).is_success
    page = client.get(url)
    assert "$ 1.500,00" in page.text
    selection = bulk_selection(page.text)
    assert selection["line"] == ["2"]
    # Cambia el IVA incluido aunque no cambie el costo bruto.
    assert client.post(config, data=dict(SETTINGS, version=1, vat_pct="21")).is_success
    assert "se omitieron" in client.post(url, data=selection).text
    assert client.post(url, data=bulk_selection(client.get(url).text)).is_success
    with SessionLocal() as db:
        cost = db.scalars(select(SupplierCostRevision)).one()
        assert cost.vat_mode == "included" and cost.vat_pct == 21


def test_equivalence_without_vat_fields_uses_supplier_and_keeps_zero_markup(client):
    supplier = add_supplier("Be Natural")
    url = f"{ROOT}/{supplier}/configuracion"
    settings = dict(SETTINGS, vat_mode="added", vat_pct="10,5123", markup_pct="0")
    assert client.post(url, data=settings).is_success
    product = seed_presentations(CatalogProduct("60", "Harina", sale_unit="kg"))["60"]
    path = price_row(client, supplier, b"001;Harina;1.000,00\n")
    assert approve(client, path, product).status_code == 303
    item, = client.get(path.split("/filas/")[0] + "/precios").context["items"]
    assert item.amount == Decimal("1105.123") and item.markup_pct == 0
    assert client.post(url, data=dict(SETTINGS, version=1)).is_success
    updated, = client.get(path.split("/filas/")[0] + "/precios").context["items"]
    assert updated.amount == item.amount and updated.markup_pct == 50 and updated.version != item.version
