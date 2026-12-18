from datetime import date
from io import BytesIO
import shutil
import subprocess

import pytest
import requests
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.expiries import PushSubscription
from app.models.settings import User
from app.services import expiry_push
from app.services.restock_catalog import CatalogProduct
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceDownload
from app.services.supplier_price_download import DownloadProblem, DownloadSettings
from scripts import import_be_natural as command
from tests.test_be_natural import SAMPLE
from tests.test_supplier_prices import add_supplier, approve, markup_fields, seed_presentations, submit_markup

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
    for invalid in ("https://evilgoogle.com", "http://docs.google.com", "https://docs.google.com@otro.test"):
        target[0] = invalid
        calls.clear()
        with pytest.raises(DownloadProblem):
            command.download(config)
        assert calls == [command.URL]


@pytest.mark.skipif(not shutil.which("bash"), reason="Requiere Bash")
def test_wrapper():
    subprocess.run([shutil.which("bash"), "tests/test_be_natural_cron.sh"], check=True)


def test_changes_notification_and_markup(client, sheet, monkeypatch):
    sent = []
    monkeypatch.setattr(expiry_push, "private_key", lambda: object())
    monkeypatch.setattr(expiry_push, "send", lambda info, data, key: sent.append((info["endpoint"], data)) or 201)
    with SessionLocal.begin() as db:
        db.add(User(username="personal", role="operator", password_hash="test"))
        db.flush()
        for user in db.scalars(select(User)):
            db.add(PushSubscription(user_id=user.id, endpoint=user.role, p256dh="test", auth="test", label="test"))
    assert command.main() == 0
    with SessionLocal() as db:
        first = db.scalar(select(SupplierPriceBatch.id))
    product = seed_presentations(CatalogProduct("60", "Harina", sale_unit="unidad"))["60"]
    row = f"{ROOT}/{first}/filas/2"
    assert approve(client, row, product).status_code == 303
    assert submit_markup(client, row, markup_fields(client, row), "remember", "60").status_code == 303
    sheet[0] = sheet[0].replace(b"1.534", b"2.000")
    assert command.main() == command.main() == 0
    with SessionLocal() as db:
        batch = db.scalar(select(SupplierPriceBatch.id).where(SupplierPriceBatch.id != first))
        assert all(device.last_sent_on is None for device in db.scalars(select(PushSubscription)))
    assert len(sent) == 1 and sent[0][0] == "admin" and sent[0][1]["batch"] == str(batch)
    link = f"{ROOT}/{batch}/precios?estado=cambios"
    history = client.get(ROOT).text
    assert link in history and "1 precio cambió · Revisar precios" in history
    review = client.get(link)
    assert review.status_code == 200 and "BN-HARINA-DE-PISTACHO-1KG" in review.text
    assert "BN-TOPPING" not in review.text
    assert "$ 3.200,00" in client.get(f"{ROOT}/{batch}/filas/2").text
