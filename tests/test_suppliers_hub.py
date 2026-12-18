from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import SupplierPriceDownload, SupplierPricePart
from app.services.access import COOKIE, start_session
from app.services.restock_catalog import CatalogProduct
from tests.test_received_orders import MANUAL
from tests.test_supplier_prices import HEADER, LIST_DATE, add_supplier, approve, price_row, seed_presentations, upload

ROOT = "/proveedores"


def test_admin_only(client):
    supplier = add_supplier()
    paths = (ROOT, f"{ROOT}/{supplier}")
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
        token, _ = start_session(db, user)
    employee = TestClient(app)
    employee.cookies.set(COOKIE, token)
    for path in paths:
        assert employee.get(path).status_code == 403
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
