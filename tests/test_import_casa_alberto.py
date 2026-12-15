from datetime import date
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
import sys

import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceDownload, SupplierPriceWorkbook
from app.services.supplier_price_review import partial_list
from app.services.supplier_prices import record_price_list
from scripts import import_casa_alberto as command
from scripts.suppliers import alberto_xls, casa_alberto
from tests.test_alberto_xls import xls
from tests.test_supplier_prices import LIST_DATE, add_supplier, upload

ROOT = "/listas-de-proveedores"


@pytest.fixture
def portal(client, monkeypatch):
    with SessionLocal.begin() as db:
        supplier = Supplier(name="Cotillón Alberto", name_key="cotillon alberto", active=True)
        db.add(supplier)
        db.flush()
        user_id = db.scalar(select(User.id).where(User.role == "admin"))
        monkeypatch.setenv("CASA_ALBERTO_SUPPLIER_ID", str(supplier.id))
        monkeypatch.setenv("SUPPLIER_CSV_USER_ID", str(user_id))
        record_price_list(db, supplier_id=supplier.id, list_date=date(2026, 12, 1), uploaded_by=user_id,
                          origin="prueba", filename="anterior.csv", commit=False,
                          content=b"Codigo Barra;Descripcion;Precio\nAnterior;Elemento;1,00")
    data = {"precios": xls("precios", [("01", "Un producto", 10), ("02", "Otro", 2)]),
            "cambios": xls("cambios", [("03", "Nuevo", 3, "14/12/2026")])}

    def fake(kind):
        return casa_alberto.Workbook(f"{casa_alberto.NAMES[kind]}_14122026_500.xls", date(2026, 12, 14), data[kind])

    monkeypatch.setattr(casa_alberto, "download", fake)
    monkeypatch.setattr(alberto_xls, "MAX_ROWS", 1)
    return data


def test_parts_evidence_idempotency_and_partial_lists(client, portal):
    for kind in ("precios", "precios", "cambios"):
        assert command.main(["--kind", kind]) == 0
    with SessionLocal() as db:
        attempts = db.scalars(select(SupplierPriceDownload).order_by(SupplierPriceDownload.id)).all()
        assert [a.state for a in attempts] == ["imported", "unchanged", "imported"]
        assert [len(a.parts) for a in attempts] == [2, 2, 1]
        assert db.scalar(select(func.count()).select_from(SupplierPriceWorkbook)) == 2
        assert attempts[0].xls_sha256 == sha256(portal["precios"]).hexdigest()
        assert client.get(f"{ROOT}/descargas/{attempts[0].id}/xls").content == portal["precios"]
        page = client.get(ROOT + "/descargas").text
        assert "Último éxito" in page and "Último intento" in page and "Ver lote 2" in page and "CambiosPrecios" in page
        batches = db.scalars(select(SupplierPriceBatch).where(partial_list(SupplierPriceBatch.id))).all()
        assert len(batches) == 3
        for batch in batches:
            assert batch.list_date == date(2026, 12, 14) and batch.origin == "portal Casa Alberto"
            assert str(batch.id) in page
            absent = client.get(f"{ROOT}/{batch.id}/precios?estado=ausentes")
            assert "No se calculan ausentes" in absent.text and "Elemento" not in absent.text


def test_errors_last_success_and_lock(client, portal, monkeypatch, capsys):
    assert command.main(["--kind", "cambios"]) == 0
    portal["precios"] = casa_alberto.OLE + b"privado"
    assert command.main(["--kind", "precios"]) == 1

    def fail(kind):
        raise casa_alberto.DownloadProblem("authentication_required", "Sesión vencida")

    monkeypatch.setattr(casa_alberto, "download", fail)
    assert command.main(["--kind", "cambios"]) == 1
    assert "Último éxito" in client.get(ROOT).text
    monkeypatch.delenv("SUPPLIER_CSV_USER_ID")
    assert command.main(["--kind", "cambios"]) == 1
    with SessionLocal.begin() as db:
        runs = db.scalars(select(SupplierPriceDownload).order_by(SupplierPriceDownload.id)).all()
        assert [a.state for a in runs] == ["imported", "format_changed", "authentication_required", "configuration_error"]
        assert client.get(f"{ROOT}/descargas/{runs[1].id}/xls").content == portal["precios"]
        db.scalar(select(func.pg_advisory_xact_lock(func.hashtextextended(
            f"supplier-price-download:{runs[0].supplier_id}", 0))))
        assert command.main(["--kind", "precios"]) == 1
        assert db.scalar(select(func.count()).select_from(SupplierPriceDownload)) == 4
    stderr = capsys.readouterr().err
    assert "busy" in stderr and "privado" not in stderr


@pytest.mark.parametrize("kind,filename,expected", [
    ("cambios", "CambiosPrecios_13122026_1.xls", date(2026, 12, 13)),
    ("precios", "lista.xls", date(2026, 12, 14)),
    ("bultos", "bultos.csv", LIST_DATE),
])
def test_web_workbook(client, portal, monkeypatch, kind, filename, expected):
    with SessionLocal() as db:
        supplier = db.scalar(select(Supplier.id))
    if kind == "bultos":
        monkeypatch.delenv("CASA_ALBERTO_SUPPLIER_ID")
        portal[kind] = xls(kind, [("04", "Caja", 12)], title="Bultos")
    response = upload(client, supplier, portal[kind], filename)
    assert response.status_code == 303, response.text
    with SessionLocal() as db:
        attempt = db.scalars(select(SupplierPriceDownload)).one()
        assert attempt.xls_sha256 == sha256(portal[kind]).hexdigest()
        assert attempt.list_date == expected
        assert len(attempt.parts) == (2 if kind == "precios" else 1)
        for part in attempt.parts:
            batch = db.get(SupplierPriceBatch, part.batch_id)
            assert batch.list_date == expected and batch.origin == "subida manual Casa Alberto"
            assert part.partial == (kind != "bultos")
        target = response.headers["location"]
        if kind == "precios":
            assert target == f"{ROOT}/descargas?intento={attempt.id}"
            page = client.get(target).text
            assert "Ver lote 2" in page and "subida manual Casa Alberto" in page
        else:
            assert target == f"{ROOT}/{attempt.batch_id}"
            repeated = upload(client, supplier, portal[kind], filename)
            assert repeated.headers["location"] == target + "?repetido=1"


def test_web_rejects_invalid_xls_supplier_and_csrf(client, portal, monkeypatch):
    other = add_supplier("Otro")
    with SessionLocal() as db:
        supplier = db.scalar(select(Supplier.id).where(Supplier.id != other))
    content = portal["cambios"]
    assert upload(client, other, content, "lista.xls").status_code == 422
    monkeypatch.setenv("CASA_ALBERTO_SUPPLIER_ID", str(other))
    assert upload(client, supplier, content, "lista.xls").status_code == 422
    monkeypatch.delenv("CASA_ALBERTO_SUPPLIER_ID")
    assert upload(client, other, content, "lista.xls").status_code == 422
    for invalid in (b"no es un XLS", casa_alberto.OLE + b"error", xls("precios", [], wrong=True)):
        response = upload(client, supplier, invalid, "lista.xls", origin="<script>test</script>")
        assert response.status_code == 422 and "XLS inválido" in response.text
        assert "<script>test</script>" not in response.text
    assert upload(client, supplier, content.ljust(casa_alberto.MAX_XLS + 1, b"x"), "lista.xls").status_code == 413
    client.headers.pop("x-csrf-token")
    assert upload(client, supplier, content, "lista.xls", csrf_token="malo").status_code == 403
    with SessionLocal() as db:
        assert not db.scalar(select(SupplierPriceDownload))
        assert not db.scalar(select(SupplierPriceWorkbook))


def test_web_exact_xls_limit(client, portal):
    with SessionLocal() as db:
        supplier = db.scalar(select(Supplier.id))
    content = portal["cambios"].ljust(casa_alberto.MAX_XLS, b"\0")
    assert upload(client, supplier, content, "lista.xls").status_code == 303


def test_saved_session_attempts_without_supplier_id(portal, monkeypatch, capsys):
    monkeypatch.delenv("CASA_ALBERTO_SUPPLIER_ID")
    cookies = [dict(name="clients", value="secret-test", domain=casa_alberto.HOST)]
    states = iter(["authentication_required", "format_changed", "imported"])

    def saved(rows, renewed, *, kind):
        assert rows == cookies and kind == "cambios"
        state = next(states)
        if state == "authentication_required":
            raise casa_alberto.DownloadProblem(state, "Volvé a iniciar sesión a mano.")
        renewed.extend(cookies)
        if state == "format_changed":
            raise casa_alberto.DownloadProblem(state, "Sin publicación.")
        return casa_alberto.download(kind)

    monkeypatch.setattr(casa_alberto, "saved_session", saved)
    for index, code in enumerate([1, 1, 0]):
        monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO(json.dumps(cookies).encode())))
        assert command.main(["--kind", "cambios", "--session-stdin"]) == code
        out, err = capsys.readouterr()
        assert "secret-test" not in err
        if index:
            assert json.loads(out) == cookies
        else:
            assert not out and "a mano" in err
    with SessionLocal() as db:
        attempts = db.scalars(select(SupplierPriceDownload).order_by(SupplierPriceDownload.id)).all()
        assert [a.state for a in attempts] == ["authentication_required", "format_changed", "imported"]
        assert "a mano" in attempts[0].message
