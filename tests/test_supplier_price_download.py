from concurrent.futures import ThreadPoolExecutor
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient
from requests.adapters import HTTPAdapter
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.main import app
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import (
    SupplierPriceBatch, SupplierPriceDecision, SupplierPriceDownload, SupplierPriceOriginal, SupplierPricePublication,
)
from app.services.supplier_price_download import DownloadConfiguration, DownloadSettings, run_download
from app.services.supplier_prices import MAX_FILE_BYTES
from scripts import download_supplier_price_csv as command

ROOT = "/listas-de-proveedores"
CSV = b"Codigo Barra;Descripcion;Precio\n0000123;Guirnalda de prueba;1.100,00\n000B12;Caja de prueba x12;12.000,00\n"
SEND = HTTPAdapter.send


@pytest.fixture
def provider(monkeypatch, client, socket_enabled):
    with SessionLocal.begin() as db:
        supplier = Supplier(name="Cotillón Alberto (prueba)", name_key="cotillón alberto (prueba)", active=True)
        db.add(supplier)
        db.flush()
        supplier_id, user_id = supplier.id, db.scalar(select(User.id).where(User.role == "admin"))

    class Provider(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.paths.append((self.path, self.headers.get("Cookie")))
            self.server.received.set()
            if not self.server.release.wait(4) or self.server.response is None:
                self.close_connection = True
                return
            status, headers, body = self.server.response
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    return

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        server.paths = []
        server.received, server.release = Event(), Event()
        server.release.set()
        server.response = csv_response(CSV)
        address = f"http://127.0.0.1:{server.server_port}"

        def local_send(adapter, request, **kwargs):
            assert request.url.startswith(address + "/")
            return SEND(adapter, request, **kwargs)

        monkeypatch.setattr(HTTPAdapter, "send", local_send)
        monkeypatch.setenv("SUPPLIER_CSV_URL", address + "/exportar")
        monkeypatch.setenv("SUPPLIER_CSV_SUPPLIER_ID", str(supplier_id))
        monkeypatch.setenv("SUPPLIER_CSV_USER_ID", str(user_id))
        monkeypatch.setenv("SUPPLIER_CSV_COOKIE", "sesion=ficticia")
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.release.set()
            server.shutdown()
            thread.join()


def csv_response(content, list_date="2027-02-01"):
    return 200, {"Content-Type": "text/csv", "X-List-Date": list_date}, content


def test_command_records_valid_duplicate_and_no_new_list(provider, client):
    assert command.main() == 0
    provider.response = csv_response(CSV, "2027-02-08")
    assert command.main() == 0
    provider.response = (204, {}, b"")
    assert command.main() == 0
    with SessionLocal() as db:
        batch = db.scalars(select(SupplierPriceBatch)).one()
        states = db.scalars(select(SupplierPriceDownload).order_by(SupplierPriceDownload.id)).all()
        assert [item.state for item in states] == ["imported", "unchanged", "unchanged"]
        assert [item.batch_id for item in states] == [batch.id, batch.id, None]
        assert (batch.list_date, batch.origin, batch.candidate_count) == (date(2027, 2, 1), "Descarga programada", 2)
        assert db.get(SupplierPriceOriginal, batch.id).content == CSV
        for model in (SupplierPriceDecision, SupplierPricePublication):
            assert db.scalar(select(func.count()).select_from(model)) == 0
    history = client.get(ROOT + "/descargas")
    assert history.status_code == 200
    assert "El archivo ya estaba guardado" in history.text and "Lista guardada para revisión" in history.text
    assert "Último éxito" in client.get(ROOT).text
    assert TestClient(app).get(ROOT + "/descargas", follow_redirects=False).status_code == 303
    assert provider.paths == [("/exportar", "sesion=ficticia")] * 3


@pytest.mark.parametrize(("response", "state", "message", "rejected_batch"), [
    (None, "download_error", "No se pudo descargar el CSV", False),
    ((500, {}, b"error privado"), "download_error", "HTTP 500", False),
    ((302, {"Location": "/login?token=oculto"}, b""), "authentication_required", "La sesión del proveedor venció", False),
    ((200, {"Content-Type": "text/html"}, b"<form><input type='password'></form>"),
     "authentication_required", "La sesión del proveedor venció", False),
    (csv_response(b"Codigo Barra;Precio\n0000123;1.100,00\n"), "format_changed", "Revisá el lote rechazado", True),
    (csv_response(CSV, "01/02/2027"), "format_changed", "Falta la fecha de la lista", False),
    ((200, {"Content-Type": "application/vnd.ms-excel"}, b"xls privado"),
     "format_changed", "otro tipo de archivo", False),
])
def test_failed_download_keeps_last_success(provider, client, capsys, response, state, message, rejected_batch):
    assert command.main() == 0
    provider.response = response
    assert command.main() == 1
    stderr = capsys.readouterr().err
    assert state in stderr and "ficticia" not in stderr and "oculto" not in stderr
    with SessionLocal() as db:
        runs = db.scalars(select(SupplierPriceDownload).order_by(SupplierPriceDownload.id)).all()
        assert [run.state for run in runs] == ["imported", state]
        assert bool(runs[-1].batch_id) is rejected_batch
        assert db.scalar(select(func.sum(SupplierPriceBatch.candidate_count))) == 2
    home = client.get(ROOT).text
    assert 'role="alert"' in home and message in home and "Último éxito" in home
    assert "/listas-de-proveedores/nueva" in home
    assert "oculto" not in home and "error privado" not in home
    assert len(provider.paths) == 2


def test_running_download_blocks_a_second_request(provider):
    settings = DownloadSettings.from_env()
    provider.release.clear()
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(run_download, settings)
        try:
            assert provider.received.wait(3)
            assert pool.submit(run_download, settings).result(timeout=3) == "busy"
        finally:
            provider.release.set()
        assert first.result(timeout=4) == "imported"
    assert len(provider.paths) == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SupplierPriceDownload)) == 1
        assert db.scalar(select(func.count()).select_from(SupplierPriceBatch)) == 1


def test_maximum_time_and_bytes(provider, monkeypatch):
    provider.release.clear()
    monkeypatch.setattr(command, "DOWNLOAD_SECONDS", 0.1)
    assert command.main() == 1
    monkeypatch.setattr(command, "DOWNLOAD_SECONDS", 20)
    provider.response = csv_response(b"a" * (MAX_FILE_BYTES + 1))
    provider.release.set()
    assert command.main() == 1
    with SessionLocal() as db:
        results = db.scalars(select(SupplierPriceDownload).order_by(SupplierPriceDownload.id)).all()
        assert "tiempo máximo" in results[0].message and "2 MiB" in results[1].message
        assert db.scalar(select(func.count()).select_from(SupplierPriceBatch)) == 0


def test_disabled_and_external_url_do_not_contact_provider(provider, monkeypatch):
    monkeypatch.setenv("SUPPLIER_CSV_URL", "")
    assert command.main() == 0
    monkeypatch.setenv("SUPPLIER_CSV_URL", "https://example.invalid/lista.csv")
    with pytest.raises(DownloadConfiguration):
        DownloadSettings.from_env()
    assert provider.paths == []
