from datetime import date
from hashlib import sha256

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
