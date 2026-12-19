from datetime import date
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.main import app
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import SupplierCostRevision, SupplierIgnoredCode
from app.services import dys_catalog
from app.services.supplier_prices import record_price_list
from app.services.access import COOKIE
from app.services.restock_catalog import CatalogProduct, CatalogReadError
from app.services.supplier_suggestions import barcode_options, pack_factor
from tests.test_migrations import migrate, scratch_database
from tests.test_restock_catalog_http import BASE_URL, TOKEN, http, page, row
from tests.test_supplier_price_review import selection
from tests.test_supplier_prices import ROOT, add_supplier, approve, price_row, seed_presentations


@pytest.mark.parametrize("text, factor", [
    ("Moldatte BLANCO 500 g 050-90673", 1), ("BULTO 12x500gr Moldatte 050-90673", 12),
    ("Envoltorios x12un", 12), ("Moldes x6 050-90673", 6), ("Chocolate x 500 gr", 1),
    ("Bulto 30 paq. x 100 u.", None), ("Caja 20 x 50", None), ("BULTO", None),
])
def test_packing_text(text, factor):
    assert pack_factor(text) == factor


def test_exact_barcode_options_and_filtered_catalog(http):
    assert barcode_options("779789700285") == ["779789700285", "7797897002851"]
    assert barcode_options("17797897002858") == ["17797897002858", "7797897002851"]
    assert barcode_options("000A-0000001") == ["000A-0000001"]
    replies, calls = http
    replies.extend([(200, page()), (200, page(row(12, barcode="7797897002851")))])
    assert dys_catalog.fetch_barcodes(BASE_URL, TOKEN, barcode_options("779789700285")) == {"12": "7797897002851"}
    assert [params["barcode"] for _, params in calls] == ["779789700285", "7797897002851"]
    replies.append((200, page(row(12, barcode="0000000000000"))))
    with pytest.raises(CatalogReadError):
        dys_catalog.fetch_barcodes(BASE_URL, TOKEN, ["ABC"])


def test_moldatte_unit_and_pack_same_presentation_only_on_confirmation(client, monkeypatch):
    supplier = add_supplier("Cotillón Alberto")
    product = seed_presentations(CatalogProduct("25", "Blánco 500 g", "unidad · Moldatte", sale_unit="unidad"))["25"]
    calls = []

    def lookup(codes):
        calls.append(codes)
        return {"25": "7797897002851"} if "7797897002851" in codes else {}

    monkeypatch.setattr(dys_catalog, "configured_barcode_fetch", lambda: lookup)
    unit = price_row(client, supplier, (
        b"779789700285;Moldatte blanco 500 g 050-90673;4614,73\n"
        b"000005090473;MOLDATTE BLANCO BULTO 12x500gr 050-90673;55000,00\n"
        b"000ABC-00012;Papel metalizado;100,00\n"
    ))
    pack, unrelated = unit[:-1] + "3", unit[:-1] + "4"
    first, second, third = (client.get(url).text for url in (unit, pack, unrelated))
    assert "Código de barras en DYS · 7797897002851" in first and "texto <strong>1</strong>" in first
    assert "Nombre · 100/100" in second and "texto <strong>12</strong>" in second
    assert "DYS 25" in first and "DYS 25" in second and "DYS 25" not in third
    assert calls[-1] == ["000ABC-00012"]
    for html in first, second:
        assert 'name="presentation" value=""' in html and 'name="conversion" value=""' in html
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SupplierCostRevision)) == 0
    assert approve(client, unit, product, conversion="1", vat_mode="added", vat_pct="21").status_code == 303
    chosen = client.get(pack + f"?presentacion={product[0]}").text
    assert 'name="conversion" value=""' in chosen
    key = re.search(r'name="presentation" value="(\d+):(\d+)"', chosen).groups()
    assert approve(client, pack, key, conversion="12", vat_mode="added", vat_pct="21").status_code == 303
    with SessionLocal() as db:
        saved = db.scalars(select(SupplierCostRevision).order_by(SupplierCostRevision.line_number)).all()
        assert [(c.product_id, c.conversion) for c in saved] == [(product[0], 1), (product[0], 12)]


def test_name_top_three_and_offline_local_barcode(client, monkeypatch):
    supplier = add_supplier("Cotillón Alberto")
    seed_presentations(*(CatalogProduct(str(i), f"Molde estrella {i}", sale_unit="unidad") for i in range(4, 8)),
                       CatalogProduct("9", "Artículo distinto", barcode="AB-001", sale_unit="unidad"))

    def offline(codes):
        raise CatalogReadError("sin conexión")

    monkeypatch.setattr(dys_catalog, "configured_barcode_fetch", lambda: offline)
    html = client.get(price_row(client, supplier, b"AB-001;Molde estrella;10,00\n")).text
    assert html.count("Nombre · ") == 3 and "Código de barras en la copia local · AB-001" in html


def test_ignore_persists_scoped_and_invalidates_old_selection(client):
    supplier = add_supplier("Cotillón Alberto")
    original = price_row(client, supplier, b"000ABC-00012;Papel;10,00\n")
    prices = original.split("/filas")[0] + "/precios"
    token = selection(client.get(prices))[2]
    action = original + "/ignorar"
    no_csrf = TestClient(app, cookies={COOKIE: client.cookies.get(COOKIE)})
    assert no_csrf.post(action, data={"ignorar": "1"}).status_code == 403
    assert "Código ignorado" in client.post(action, data={"ignorar": "1"}).text
    assert "1 fila para revisar" not in client.get(ROOT).text
    assert client.get(prices + "/editar", params={"fila": token}).status_code == 409
    later = price_row(client, supplier, b"000ABC-00012;Papel;12,00\n", date(2027, 2, 2))
    other = price_row(client, add_supplier("Otro"), b"000ABC-00012;Papel;12,00\n")

    def pending(path):
        return client.get(path.split("/filas")[0] + "/precios?estado=pendientes").text

    assert "000ABC-00012" not in pending(later) and "000ABC-00012" in pending(other)
    with SessionLocal() as db:
        assert db.get(SupplierIgnoredCode, (supplier, "000ABC-00012")).ignored
    assert client.post(action, data={"ignorar": "0"}, follow_redirects=False).status_code == 303
    assert "000ABC-00012" in pending(later)

def test_upgrade_and_downgrade_guard_supplier_evidence(scratch_database):
    previous = "0037_supplier_price_download"
    xls_revision = "0038_supplier_xls"
    migrate(scratch_database, previous)
    with Session(scratch_database) as db:
        supplier = Supplier(name="Proveedor", name_key="proveedor", active=True)
        # Insert explícito: el esquema previo a 0051 no tiene users.active.
        user_id = db.execute(text("INSERT INTO users (username, password_hash, role) VALUES ('prueba', 'ficticio', 'admin') RETURNING id")).scalar_one()
        db.add(supplier)
        db.flush()
        supplier_id = supplier.id
        batch_id, _ = record_price_list(
            db, supplier_id=supplier_id, uploaded_by=user_id, list_date=date(2026, 12, 1),
            origin="Prueba", filename="prueba.csv", content=b"Codigo Barra;Descripcion;Precio\nAB;Papel;1,00",
        )
    migrate(scratch_database)
    migrate(scratch_database, previous, downgrade=True)
    migrate(scratch_database, xls_revision)
    with scratch_database.begin() as connection:
        connection.execute(text("INSERT INTO supplier_price_workbooks(sha256, content) VALUES (:sha, :content)"),
                           {"sha": "a" * 64, "content": b"prueba"})
    with pytest.raises(RuntimeError, match="evidencia XLS"):
        migrate(scratch_database, previous, downgrade=True)
    migrate(scratch_database)
    with Session(scratch_database) as db:
        db.add(SupplierIgnoredCode(supplier_id=supplier_id, code="AB", ignored=True, batch_id=batch_id,
                                   line_number=2, updated_by=user_id))
        db.commit()
    with pytest.raises(RuntimeError, match="preferencias"):
        migrate(scratch_database, xls_revision, downgrade=True)
    with Session(scratch_database) as db:
        assert db.get(SupplierIgnoredCode, (supplier_id, "AB")).ignored
        assert db.scalar(text("SELECT count(*) FROM supplier_price_workbooks")) == 1
