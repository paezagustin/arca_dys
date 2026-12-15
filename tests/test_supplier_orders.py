import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.supplier_prices import SupplierDraft
from app.services import dys_drafts
from app.services.dys_prices import DysPriceError
from app.services.restock_catalog import (
    CatalogCategory,
    CatalogProduct,
    CatalogSnapshot,
    apply_snapshot,
)
from app.services.supplier_orders import read_order
from tests.test_supplier_prices import HEADER, add_supplier, upload


def test_paste_reordered_columns_and_missing_codes():
    order = read_order(b"", "", "Cantidad\tDescripción\tCódigo\tPrecio\n4\tUno\t001\t8,50\n2\tDos\t001\n3\tOtro")
    assert list(order.rows) == ["001"]
    assert len(order.rows["001"]) == 2
    assert order.count == 3 and order.missing == [3]
    assert list(read_order(b"", "", "000123\n000124").rows) == ["000123", "000124"]
    with pytest.raises(ValueError):
        read_order(b"", "", "Cantidad;Descripción\n1;Prueba")


def test_json_select_empty_and_repeated():
    content = json.dumps([
        {"numero": "1", "fecha": "2026-12-01", "aviso": "Vacío", "renglones": []},
        {"numero": "2", "fecha": "2026-12-02", "cantidad_indicada": 100, "renglones": [
            {"codigo_alberto": "0001", "nombre": "Otro", "cantidad": 100, "precio_alberto_sin_iva": "1.25"},
            {"codigo_alberto": "0001"}, {}, None,
        ]},
    ]).encode()
    assert read_order(content, "1", "").notice == "Vacío"
    order = read_order(content, "2", "")
    assert order.indicated == "100" and order.count == 4
    assert len(order.rows["0001"]) == 2 and order.missing == [3, 4]
    with pytest.raises(ValueError):
        read_order(content, "3", "")


def sample(client):
    supplier = add_supplier("Cotillón Alberto")
    content = HEADER + b"001;Manga x10u 001;774,66\n002;Azucar;100,00\n003;Otra;20,00\n"
    url = upload(client, supplier, content).headers["location"]
    with SessionLocal.begin() as db:
        apply_snapshot(db, CatalogSnapshot((
            CatalogProduct("50", "Manga", category=CatalogCategory(1, "Insumos", True), sale_unit="pack",
                           manufacturer_code="002"),
        )))
    return url


CHOICE = {"line": 2, "name": "Manga", "category": 1, "unit": "unidad", "factor": "10", "price": 200}


def test_preview_and_mock(client, monkeypatch):
    url = sample(client)
    monkeypatch.setenv("DYS_ARCA_PRICE_TOKEN", "fake")
    monkeypatch.setenv("DYS_ARCA_CATALOG_URL", "http://localhost")
    page = client.post(url + "/pedido", data={"pasted": "Código\n001\n002\n000\n001"})
    assert page.status_code == 200
    for text in ("Nuevos (1)", "Fichas DYS y revisión (1)", "Repetido × 2", "Similar · Manga",
                 "No figura en esta lista", 'value="Manga x10u"', "Insumos", "Modo de prueba"):
        assert text in page.text
    content = json.dumps([{"numero": "7", "renglones": [
        {"codigo_alberto": "001", "nombre": "Manga x5u", "precio_alberto_sin_iva": "2.00"}
    ]}]).encode()
    page = client.post(url + "/pedido", files={"file": ("pedido.json", content)}, data={"number": "7"})
    assert "Revisar precio del pedido" in page.text and "Revisar empaque" in page.text
    assert "774,66" in page.text
    path = url + "/borradores"
    for invalid in ({"line": 3}, {"price": 1}, {"factor": "0"}, {"unit": "otra"}, {"is_active": True}):
        assert client.post(path, json=[{**CHOICE, **invalid}]).status_code in (409, 422)
    assert client.post(path, json=[CHOICE, {**CHOICE, "line": 4, "price": 1}]).status_code == 409
    with SessionLocal() as db:
        assert not db.scalar(select(SupplierDraft.id))
    saved = client.post(path, json=[CHOICE]).json()
    assert client.post(path, json=[CHOICE]).json() == saved
    assert client.post(path, json=[{**CHOICE, "name": "Cambio"}]).status_code == 409
    assert client.post(path + "/" + saved[0]["id"]).json()["state"] == "pending"
    assert saved[0]["id"] in client.get(url + "/pedido").text


def test_lost_response_retry_and_sync(client, monkeypatch):
    url = sample(client)
    path = url + "/borradores"
    sent = []

    def exchange(body):
        sent.append(body)
        with SessionLocal() as db:
            draft = db.get(SupplierDraft, UUID(body["operation_id"]))
            assert draft.actor_id and draft.payload == body and draft.state == "pending"
        if len(sent) == 1:
            raise DysPriceError("Corte")
        return 200, {"operation_id": body["operation_id"], "product_id": 77}

    monkeypatch.setattr(dys_drafts, "_exchange", exchange)
    monkeypatch.setenv("DYS_ADMIN_URL", "https://example.invalid/admin/")
    key = client.post(path, json=[CHOICE]).json()[0]["id"]
    send = path + "/" + key
    assert "Corte" in client.post(send).json()["notice"]
    assert client.post(send).json()["product"] == 77
    assert client.post(send).json()["state"] == "created"
    assert len(sent) == 2 and sent[0] == sent[1]
    assert "/admin/catalog/product/77/change/" in client.get(url + "/pedido").text
    with SessionLocal.begin() as db:
        apply_snapshot(db, CatalogSnapshot((CatalogProduct("77", "Manga", sale_unit="unidad",
                                                          manufacturer_code="001"),)))
    assert "Listos para confirmar (1)" in client.get(url + "/vincular").text


def test_concurrent_click_and_conflict(client, monkeypatch):
    path = sample(client) + "/borradores"
    barrier = Barrier(2)

    def click(_):
        barrier.wait(timeout=10)
        return client.post(path, json=[CHOICE]).json()[0]["id"]

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(click, range(2))
    assert first == second
    monkeypatch.setattr(dys_drafts, "_exchange", lambda body: (409, {"error": {"code": "code_exists", "product_id": 55}}))
    result = client.post(path + "/" + first).json()
    assert result["state"] == "existing" and result["product"] == 55
    monkeypatch.setattr(dys_drafts, "_exchange", lambda body: (409, {"error": {"code": "operation_id_reused"}}))
    assert dys_drafts._receipt({}) == ("conflict", None)
    with SessionLocal() as db:
        assert len(db.scalars(select(SupplierDraft)).all()) == 1
