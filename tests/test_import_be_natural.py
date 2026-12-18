from datetime import date
from io import BytesIO
import shutil
import subprocess

import pytest
import requests
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.settings import User
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceDownload
from app.services.supplier_price_download import DownloadProblem, DownloadSettings
from scripts import import_be_natural as command
from tests.test_be_natural import SAMPLE
from tests.test_supplier_prices import add_supplier

ROOT = "/listas-de-proveedores"


@pytest.fixture
def sheet(client, monkeypatch):
    add_supplier("Be Natural")
    with SessionLocal() as db:
        monkeypatch.setenv("SUPPLIER_CSV_USER_ID", str(db.scalar(select(User.id).where(User.role == "admin"))))
    monkeypatch.delenv("BE_NATURAL_SUPPLIER_ID", raising=False)
    monkeypatch.setattr(command, "business_today", lambda: date(2026, 12, 9))
    data = [(SAMPLE + "".join(f",Producto {i},,,100\n" for i in range(197))).encode()]
    monkeypatch.setattr(command, "download", lambda config: data[0])
    return data


def test_import(client, sheet):
    assert command.main() == command.main() == 0
    sheet[0] = sheet[0].replace(b"1.534", b"1.535")
    assert command.main() == 0
    sheet[0] = b"otro formato"
    assert command.main() == 1
    with SessionLocal() as db:
        first, same, changed, broken = db.scalars(select(SupplierPriceDownload).order_by(SupplierPriceDownload.id))
        assert [first.state, same.state, changed.state, broken.state] == [
            "imported", "unchanged", "imported", "format_changed",
        ]
        assert same.batch_id == first.batch_id and broken.batch_id is None
        assert db.get(SupplierPriceBatch, first.batch_id).list_date == date(2026, 12, 2)
        assert db.get(SupplierPriceBatch, changed.batch_id).list_date == date(2026, 12, 9)
        assert "09/12/2026" in changed.message
        assert client.get(ROOT + "/descargas").text.count(str(first.batch_id)) == 2


def test_redirects(monkeypatch):
    target = ["https://sheet.googleusercontent.com/data"]
    calls = []

    def send(self, request, **kwargs):
        calls.append(request.url)
        response = requests.Response()
        response.raw = BytesIO(b"csv")
        if request.url == command.URL:
            response.status_code = 307
            response.headers["Location"] = target[0]
        else:
            response.status_code = 200
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    config = DownloadSettings(1, 1, command.URL)
    assert command.download(config) == b"csv"
    assert calls == [command.URL, target[0]]
    for target[0] in ("https://evilgoogle.com", "http://docs.google.com", "https://docs.google.com@otro.test"):
        calls.clear()
        with pytest.raises(DownloadProblem):
            command.download(config)
        assert calls == [command.URL]


@pytest.mark.skipif(not shutil.which("bash"), reason="Requiere Bash")
def test_wrapper():
    subprocess.run([shutil.which("bash"), "-n", "deploy/cron/be-natural.sh"], check=True)
