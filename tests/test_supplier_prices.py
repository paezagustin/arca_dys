from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from hashlib import sha256
import re
from threading import Barrier
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.main import app
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceOriginal, SupplierPriceRow
from app.services.access import COOKIE, lookup_session, start_session
from app.services.supplier_prices import MAX_FILE_BYTES, MAX_ROWS, parse_price_list, record_price_list

ROOT = "/listas-de-proveedores"
HEADER = b"Codigo Barra;Descripcion;Precio\n"
LIST_DATE = date(2027, 2, 1)


def add_supplier(name="Cotillón de prueba", active=True):
    with SessionLocal.begin() as db:
        supplier = Supplier(name=name, name_key=name.casefold(), active=active)
        db.add(supplier)
        db.flush()
        return supplier.id


def upload(client, supplier, content, filename="precios.csv", **values):
    data = {"supplier_id": supplier, "list_date": LIST_DATE.isoformat(), "origin": "Correo de prueba"}
    data.update(values)
    return client.post(f"{ROOT}/nueva", data=data, files={"csv_file": (filename, content, "text/csv")},
                       follow_redirects=False)


def test_history_uses_first_upload_per_supplier_and_original_requires_admin(client):
    supplier = add_supplier()
    other = add_supplier("Otro cotillón")
    content = b"\xef\xbb\xbf" + HEADER + b'0000123;"Kit; caja";12.000,00\n'
    form = client.get(f"{ROOT}/nueva")
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', form.text).group(1)
    del client.headers["x-csrf-token"]
    assert upload(client, supplier, content, csrf_token="vencido").status_code == 403
    first = upload(client, supplier, content, csrf_token=csrf)
    assert first.status_code == 303
    detail = first.headers["location"]
    repeated = upload(client, supplier, content, "otro-nombre.csv", list_date="2027-02-08", csrf_token=csrf)
    assert repeated.headers["location"] == detail + "?repetido=1"
    assert upload(client, other, content, csrf_token=csrf).headers["location"] != detail
    assert "ya estaba guardado" in client.get(repeated.headers["location"]).text
    assert "0000123" in client.get(detail).text
    assert "Correo de prueba" in client.get(detail).text
    assert sha256(content).hexdigest() in client.get(detail).text
    download = client.get(f"{detail}/original")
    assert download.content == content
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["cache-control"] == "no-store"
    with SessionLocal.begin() as db:
        employee = User(username="operador", role="operator", password_hash="sin acceso por contraseña")
        db.add(employee)
        db.flush()
        admin_batch = db.get(SupplierPriceBatch, UUID(detail.rsplit("/", 1)[-1]))
        assert (admin_batch.filename, admin_batch.list_date) == ("precios.csv", LIST_DATE)
        assert db.scalar(select(func.count()).select_from(SupplierPriceBatch)) == 2
    with SessionLocal() as db:
        employee = db.scalar(select(User).where(User.username == "operador"))
        token, _ = start_session(db, employee)
    guest = TestClient(app)
    for path in (ROOT, f"{ROOT}/nueva", detail, f"{detail}/original"):
        assert guest.get(path, follow_redirects=False).status_code == 303
    assert "Listas de proveedores" not in guest.get("/page/invoice").text
    guest.cookies.set(COOKIE, token)
    for path in (ROOT, f"{ROOT}/nueva", detail, f"{detail}/original"):
        assert guest.get(path, follow_redirects=False).status_code == 403
    assert upload(guest, supplier, content).status_code == 403


def test_rows_preserve_decimal_and_line_numbers_and_block_conflicts(client):
    supplier = add_supplier()
    content = (HEADER + (
        '000001;"Decoración\nde prueba";1.250,50\n'
        '000002;Repetida;300,00\n000002;Repetida;300,00\n'
        '000003;Distinta;440,00\n000003;Distinta;540,00\n'
        '000004;Vacía;\n000005;Mal agrupado;1.00,00\n000006;Truncada\n'
        '000007;Cero;0,00\n000007;Cero;1,00\n'
    ).encode("cp1252"))
    detail = upload(client, supplier, content).headers["location"]
    batch_id = UUID(detail.rsplit("/", 1)[-1])
    with SessionLocal() as db:
        batch = db.get(SupplierPriceBatch, batch_id)
        assert (batch.state, batch.encoding, batch.row_count, batch.candidate_count) == ("with_issues", "cp1252", 10, 2)
        rows = db.scalars(select(SupplierPriceRow).where(SupplierPriceRow.batch_id == batch_id)
                          .order_by(SupplierPriceRow.line_number)).all()
        assert [row.state for row in rows] == ["candidate", "candidate", "duplicate", "conflict", "conflict",
                                               "invalid", "invalid", "invalid", "conflict", "conflict"]
        assert (rows[0].code, rows[0].line_number, rows[0].list_cost) == ("000001", 2, Decimal("1250.50"))
        assert rows[1].line_number == 4
        assert "positivo" in rows[8].error
    assert "Decoración" in client.get(detail).text
    assert "1.250,50" in client.get(detail).text
    assert "000001" not in client.get(detail + "?observaciones=1").text


def test_rejected_inputs_keep_traceable_batches_and_limit_large_uploads(client):
    supplier = add_supplier()
    samples = [
        (b"Codigo Barra;Precio\n001;1,00\n", "El encabezado debe contener"),
        (HEADER, "La lista no contiene filas"),
        (HEADER + b'001;"faltan comillas;1,00\n', "No se pudo leer el CSV"),
        ((HEADER.decode()).encode("utf-16"), "Guardá el CSV como UTF-8"),
        (HEADER + b"001;Precio negativo;-1,00\n", "tiene que ser positivo"),
        (HEADER + b"001;Producto;1,00\n" * (MAX_ROWS + 1), "máximo de 10.000 filas"),
    ]
    for content, error in samples:
        saved = upload(client, supplier, content)
        assert saved.status_code == 303
        detail = saved.headers["location"]
        page = client.get(detail).text
        assert error in page
        assert "Rechazada" in page
        assert client.get(f"{detail}/original").content == content
    oversized = upload(client, supplier, b"x" * (MAX_FILE_BYTES + 1))
    assert oversized.status_code == 413
    assert "hasta 2 MiB" in oversized.text
    assert upload(client, add_supplier("Proveedor archivado", active=False), HEADER).status_code == 422
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SupplierPriceBatch)) == len(samples)
        assert db.scalar(select(func.sum(SupplierPriceBatch.candidate_count))) == 0


def test_concurrent_identical_uploads_reuse_one_batch(client):
    supplier = add_supplier()
    with SessionLocal() as db:
        _, user = lookup_session(db, client.cookies.get(COOKIE))
        admin_id = user.id
    gate = Barrier(2)

    def write():
        with SessionLocal() as db:
            gate.wait(timeout=5)
            return record_price_list(db, supplier_id=supplier, list_date=LIST_DATE, uploaded_by=admin_id,
                                     origin="", filename="precios.csv", content=HEADER + b"01;Prueba;10,00\n")

    with ThreadPoolExecutor(2) as pool:
        first, second = [task.result(timeout=10) for task in (pool.submit(write), pool.submit(write))]
    assert first[0] == second[0]
    assert sum((first[1], second[1])) == 1
    with SessionLocal() as db:
        for model in (SupplierPriceBatch, SupplierPriceOriginal, SupplierPriceRow):
            assert db.scalar(select(func.count()).select_from(model)) == 1


def test_decimal_keeps_cents_and_rejects_non_csv_number_formats():
    content = (HEADER + b"001;Test;9999999999999999,99\n002;Test;10000000000000000,00\n"
               b"003;Test;1e2\n004;Test;400.00\n005;Test;+1,00\n006;Test;NaN\n")
    rows = parse_price_list(content).rows
    assert rows[0].list_cost == Decimal("9999999999999999.99")
    assert all(row.state == "invalid" for row in rows[1:])
