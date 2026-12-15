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
from app.models.restock import RestockProduct, RestockProductSupplier
from app.models.settings import User
from app.models.supplier_prices import (
    SupplierCostRevision, SupplierMarkupRevision, SupplierPriceBatch, SupplierPriceOriginal, SupplierPriceRow,
)
from app.services.access import COOKIE, lookup_session, start_session
from app.services import supplier_costs
from app.services.restock_catalog import CatalogProduct, CatalogSnapshot, apply_snapshot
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


def seed_presentations(*products):
    with SessionLocal.begin() as db:
        apply_snapshot(db, CatalogSnapshot(products))
        return {p.external_id: (p.id, p.version) for p in db.scalars(select(RestockProduct))}


def price_row(client, supplier, content, list_date=LIST_DATE):
    response = upload(client, supplier, HEADER + content, list_date=list_date.isoformat())
    assert response.status_code == 303
    return response.headers["location"] + "/filas/2"


def approve(client, path, product, **values):
    return client.post(path, data={"presentation": f"{product[0]}:{product[1]}",
                                   "conversion": "1", **values}, follow_redirects=False)


def test_cost_mapping_is_scoped_to_supplier_and_reused_until_new_pack(client):
    first = add_supplier()
    second = add_supplier("Otro proveedor")
    products = seed_presentations(
        CatalogProduct("42", "Cotillón de prueba", barcode="000B12", sale_unit="unidad"),
        CatalogProduct("43", "Cotillón de prueba", barcode="000B12", sale_unit="bolsa"),
    )
    product = products["42"]
    old = price_row(client, first, b"000B12;Cotillon de prueba x12;12.000,00\n")
    other = price_row(client, second, b"000B12;Cotillon de prueba x12;15.600,00\n")

    page = client.get(old).text
    assert all(s in page for s in ("varias coincidencias", "DYS 42", "DYS 43", 'name="presentation" value=""'))
    suggestions = client.get(old + "/presentaciones", params={"q": "Cotillon"}).json()
    assert [item["unit"] for item in suggestions] == ["unidad", "bolsa"]
    assert approve(client, old, product, conversion="0").status_code == 422
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(RestockProductSupplier)) == 0
        assert db.scalar(select(func.count()).select_from(SupplierCostRevision)) == 0

    assert approve(client, old, product, conversion="12").status_code == 303
    assert approve(client, old, product, conversion="12").status_code == 303
    assert "$ 1.000,00 / unidad" in client.get(old).text
    assert "Pendiente de vincular" in client.get(other.rsplit("/filas", 1)[0]).text
    assert approve(client, other, (product[0], 2), conversion="12").status_code == 303
    assert "$ 1.300,00 / unidad" in client.get(other).text
    with SessionLocal() as db:
        revision = db.scalar(select(SupplierCostRevision).where(SupplierCostRevision.supplier_id == first))
        revision_id = revision.id
        assert revision.code == "000B12"
        assert db.scalar(select(func.count()).select_from(RestockProductSupplier)) == 2
        assert db.scalar(select(func.count()).select_from(SupplierCostRevision)) == 2
        assert db.scalar(select(func.count()).select_from(RestockProductSupplier).where(RestockProductSupplier.preferred)) == 0

    choice = client.post(old + "/preferir", data={"revision": revision_id, "version": 3}, follow_redirects=False)
    assert choice.status_code == 303
    assert "Proveedor preferido en Faltantes</dt><dd>Cotillón de prueba" in client.get(other).text
    reused = price_row(client, first, b"000B12;Cotillon de prueba x12;13.200,00\n", date(2027, 2, 8))
    assert "$ 1.100,00 / unidad" in client.get(reused).text
    changed = price_row(client, first, b"000B12;Cotillon de prueba x24;21.600,00\n", date(2027, 2, 15))
    page = client.get(changed).text
    assert "Pendiente de revisión" in page
    assert 'name="conversion" value=""' in page
    assert approve(client, changed, (product[0], 4), conversion="24").status_code == 409
    assert approve(client, changed, (product[0], 4), revision=revision_id, conversion="24").status_code == 303
    page = client.get(changed).text
    assert "$ 900,00 / unidad" in page
    assert "$ 1.100,00 / unidad · DYS 42" in page
    assert "$ 1.000,00 / unidad · DYS 42" in page
    assert approve(client, old, (product[0], 4), revision=revision_id, conversion="11").status_code == 409
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(RestockProductSupplier)) == 2
        assert db.scalar(select(func.count()).select_from(SupplierCostRevision)) == 3
        links = db.scalars(select(RestockProductSupplier).order_by(RestockProductSupplier.supplier_id)).all()
        assert [(link.product_id, link.preferred) for link in links] == [(product[0], True), (product[0], False)]


def test_weight_and_adjustments_preserve_cost_base_and_avoid_double_charging(client):
    supplier = add_supplier()
    products = seed_presentations(
        CatalogProduct("54", "Chocolate", barcode="000KG", presentation="100 gr", sale_unit="100 gr"),
        CatalogProduct("55", "Ajustes de prueba", barcode="000AJ", sale_unit="unidad"),
    )
    weight = price_row(client, supplier, b"000KG;Chocolate 2,5 kg;20.000,00\n")
    assert approve(client, weight, products["54"], conversion="25").status_code == 303
    assert "$ 800,00 / 100 gr" in client.get(weight).text

    base = price_row(client, supplier, b"000AJ;Ajustes de prueba;1.000,00\n")
    assert approve(client, base, products["55"], vat_pct="21", vat_mode="none").status_code == 422
    assert approve(client, base, products["55"], discount_pct="10", vat_mode="added", vat_pct="21",
                   vat_recoverable="1", freight="150").status_code == 303
    assert "$ 1.050,00 / unidad" in client.get(base).text
    with SessionLocal() as db:
        prior = db.scalar(select(SupplierCostRevision.id).where(SupplierCostRevision.code == "000AJ"))

    taxed = price_row(client, supplier, b"000AJ;Ajustes de prueba;1.000,00\n\n", date(2027, 2, 8))
    assert approve(client, taxed, (products["55"][0], 2), revision=prior, discount_pct="10", freight="150",
                   vat_mode="added", vat_pct="21").status_code == 303
    assert "$ 1.239,00 / unidad" in client.get(taxed).text
    with SessionLocal() as db:
        prior = db.scalar(select(SupplierCostRevision.id).where(SupplierCostRevision.code == "000AJ")
                          .order_by(SupplierCostRevision.id.desc()).limit(1))

    gross = price_row(client, supplier, b"000AJ;Ajustes de prueba;1.210,00\n", date(2027, 2, 15))
    assert approve(client, gross, (products["55"][0], 2), revision=prior, discount_pct="10", freight="150",
                   vat_mode="included", vat_pct="21").status_code == 303
    assert "$ 1.239,00 / unidad" in client.get(gross).text
    with SessionLocal() as db:
        prior = db.scalar(select(SupplierCostRevision.id).where(SupplierCostRevision.code == "000AJ")
                          .order_by(SupplierCostRevision.id.desc()).limit(1))
    recovered = price_row(client, supplier, b"000AJ;Ajustes de prueba;1.210,00\n\n", date(2027, 2, 22))
    assert approve(client, recovered, (products["55"][0], 2), revision=prior, discount_pct="10", freight="150",
                   vat_mode="included", vat_pct="21", vat_recoverable="1").status_code == 303
    assert "$ 1.050,00 / unidad" in client.get(recovered).text


def test_pending_invalid_and_stale_forms_leave_restock_unchanged(client):
    supplier = add_supplier()
    products = seed_presentations(
        CatalogProduct("42", "Sin unidad", barcode="000SIN"),
        CatalogProduct("43", "Fresco", barcode="000OK", sale_unit="kg"),
    )
    pending = price_row(client, supplier, b"000SIN;Sin unidad;875,00\n"
                        b"000CON;Fresco;440,00\n000CON;Fresco;540,00\n000OK;Fresco;1.100,00\n")
    assert approve(client, pending, products["42"]).status_code == 422
    assert approve(client, pending.rsplit("/", 1)[0] + "/3", products["43"]).status_code == 404
    valid = pending.rsplit("/", 1)[0] + "/5"
    assert TestClient(app).get(valid, follow_redirects=False).status_code == 303
    assert client.post(valid, data={}, headers={"x-csrf-token": "vencido"}).status_code == 403
    seed_presentations(CatalogProduct("43", "Fresco", barcode="000OK", sale_unit="100 gr"))
    assert approve(client, valid, products["43"]).status_code == 409
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(RestockProductSupplier)) == 0
        assert db.scalar(select(func.count()).select_from(SupplierCostRevision)) == 0


def test_concurrent_equivalence_approvals_create_one_link_and_one_revision(client):
    supplier = add_supplier()
    products = seed_presentations(CatalogProduct("42", "Prueba sin barra", sale_unit="unidad"))
    path = price_row(client, supplier, b"000QA;Prueba sin barra x12;12.000,00\n")
    assert "Revisá la coincidencia sugerida" in client.get(path).text
    token = client.cookies.get(COOKIE)
    csrf = client.headers["x-csrf-token"]
    gate = Barrier(2)

    def write(conversion):
        local = TestClient(app, cookies={COOKIE: token}, headers={"x-csrf-token": csrf})
        gate.wait(timeout=5)
        return approve(local, path, products["42"], conversion=conversion).status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = list(pool.map(write, ("12", "24")))
    assert sorted(statuses) == [303, 409]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(RestockProductSupplier)) == 1
        assert db.scalar(select(func.count()).select_from(SupplierCostRevision)) == 1


def test_concurrent_supplier_choices_recheck_version_after_waiting_for_product(client, monkeypatch):
    suppliers = [add_supplier(), add_supplier("Otro proveedor")]
    product = seed_presentations(CatalogProduct("42", "Caja de prueba", sale_unit="unidad"))["42"]
    paths = [price_row(client, supplier, b"000QA;Caja de prueba;12.000,00\n") for supplier in suppliers]
    for offset, path in enumerate(paths):
        assert approve(client, path, (product[0], product[1] + offset), conversion="12").status_code == 303
    with SessionLocal() as db:
        saved = [(cost.batch_id, cost.id) for cost in db.scalars(select(SupplierCostRevision))]

    gate = Barrier(2)
    original_read = supplier_costs.costs_for_rows

    def synchronized_read(*args):
        result = original_read(*args)
        gate.wait(timeout=5)
        return result

    monkeypatch.setattr(supplier_costs, "costs_for_rows", synchronized_read)

    def write(item):
        batch_id, revision_id = item
        try:
            with SessionLocal.begin() as db:
                batch = db.get(SupplierPriceBatch, batch_id)
                row = db.get(SupplierPriceRow, (batch_id, 2))
                supplier_costs.choose_cost_supplier(db, batch, row, revision_id, "3")
                return True
        except supplier_costs.Conflict:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(write, saved)) == [False, True]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(RestockProductSupplier)
                         .where(RestockProductSupplier.preferred)) == 1
        assert db.get(RestockProduct, product[0]).version == 4


def markup_fields(client, path):
    page = client.get(path).text
    return {name: re.search(rf'name="{name}" value="([^"]+)"', page).group(1)
            for name in ("revision_id", "product_version", "markup_id")}


def submit_markup(client, path, fields, decision, percent=""):
    return client.post(path + "/recargo", data={**fields, "decision": decision, "markup_pct": percent},
                       follow_redirects=False)


def test_remember_markup_by_presentation_across_lists_and_reset(client):
    supplier = add_supplier()
    products = seed_presentations(
        CatalogProduct("60", "Presentación de prueba", barcode="000A60", sale_unit="unidad"),
        CatalogProduct("61", "Presentación de prueba", barcode="0000123", sale_unit="bolsa"),
    )
    original = price_row(client, supplier, b"000A60;Presentacion unidad;1.000,00\n"
                         b"0000123;Presentacion bolsa;1.000,00\n")
    other_presentation = original.rsplit("/", 1)[0] + "/3"
    assert approve(client, original, products["60"]).status_code == 303
    assert approve(client, other_presentation, products["61"]).status_code == 303
    default = client.get(original).text
    assert all(text in default for text in ("$ 1.400,00", "28,57 %", "Múltiplo de $100 hacia arriba"))
    assert "Presentación de prueba · unidad · DYS 60" in default
    form = markup_fields(client, original)
    assert submit_markup(client, original, form, "remember", "60").status_code == 303
    assert submit_markup(client, original, form, "remember", "60").status_code == 409
    saved = client.get(original).text
    assert all(text in saved for text in ("$ 1.600,00", "37,50 %", "Anterior 40 %", "Correo de prueba"))
    assert "$ 1.400,00" in client.get(other_presentation).text

    next_day = date(2027, 2, 8)
    next_list = price_row(client, supplier, b"000A60;Presentacion unidad;1.100,00\n", next_day)
    assert "$ 1.760,00" in client.get(next_list).text
    form = markup_fields(client, next_list)
    preview = submit_markup(client, next_list, form, "preview", "15,125")
    assert preview.status_code == 200
    assert all(text in preview.text for text in ("$ 1.266,38", "15,125 % (solo esta vez)", "60 %"))
    assert submit_markup(client, next_list, form, "remember", "x").status_code == 422
    assert "$ 1.760,00" in client.get(next_list).text
    assert submit_markup(client, next_list, form, "reset").status_code == 303
    assert "$ 1.540,00" in client.get(next_list).text
    assert "$ 1.600,00" in client.get(original).text
    assert submit_markup(client, original, markup_fields(client, original), "remember", "50").status_code == 409

    decreased = price_row(client, supplier, b"000A60;Presentacion unidad;900,00\n", date(2027, 2, 15))
    assert "$ 1.260,00" in client.get(decreased).text
    with SessionLocal() as db:
        revisions = db.scalars(select(SupplierMarkupRevision).order_by(SupplierMarkupRevision.id)).all()
        assert [(r.previous_pct, r.markup_pct, r.valid_from) for r in revisions] == [
            (40, 60, LIST_DATE), (60, 40, next_day),
        ]
        assert all(r.product_id == products["60"][0] and r.line_number == 2
                   and db.get(User, r.approved_by).username == "admin" for r in revisions)
        assert f"/{revisions[0].batch_id}/" in original
        assert f"/{revisions[1].batch_id}/" in next_list


def test_markup_uses_unrounded_cost_and_explicit_supplier_choice(client):
    first, other = add_supplier(), add_supplier("Proveedor alternativo")
    product = seed_presentations(CatalogProduct("12", "Caja de prueba", sale_unit="unidad"))["12"]
    first_path = price_row(client, first, b"000B12;Caja de prueba;1,00\n")
    other_path = price_row(client, other, b"000B12;Caja de prueba;2,00\n")
    assert approve(client, first_path, product, conversion="3").status_code == 303
    old_form = markup_fields(client, first_path)
    assert "$ 0,47" in client.get(first_path).text  # 1/3 * 1,4, antes de mostrar centavos.
    assert approve(client, other_path, (product[0], 2), conversion="3").status_code == 303
    for path in (first_path, other_path):
        assert "Elegí el proveedor de esta presentación para calcular" in client.get(path).text
        assert 'name="markup_pct"' not in client.get(path).text
    assert submit_markup(client, first_path, old_form, "remember", "60").status_code == 409
    with SessionLocal() as db:
        revision_ids = dict(db.execute(select(SupplierCostRevision.supplier_id, SupplierCostRevision.id)).all())
    assert client.post(first_path + "/preferir", data={"revision": revision_ids[first], "version": 3},
                       follow_redirects=False).status_code == 303
    assert submit_markup(client, first_path, markup_fields(client, first_path), "remember", "60").status_code == 303
    assert client.post(other_path + "/preferir", data={"revision": revision_ids[other], "version": 4},
                       follow_redirects=False).status_code == 303
    assert "Proveedor para el cálculo</dt><dd>Proveedor alternativo" in client.get(other_path).text
    assert "$ 1,07" in client.get(other_path).text  # 2/3 * 1,6 con la excepción de la misma presentación.
    assert 'name="markup_pct"' not in client.get(first_path).text


def test_markup_writes_require_admin_csrf_and_fresh_revision(client):
    supplier = add_supplier()
    product = seed_presentations(CatalogProduct("30", "Prueba", sale_unit="unidad"))["30"]
    path = price_row(client, supplier, b"000TEST;Prueba;750,50\n")
    assert approve(client, path, product).status_code == 303
    assert "$ 1.050,70" in client.get(path).text
    form = markup_fields(client, path)
    assert submit_markup(TestClient(app), path, form, "remember", "60").status_code == 303
    token, csrf = client.cookies.get(COOKIE), client.headers["x-csrf-token"]
    assert submit_markup(TestClient(app, cookies={COOKIE: token}), path, form, "remember", "60").status_code == 403

    gate = Barrier(2)

    def write(percent):
        local = TestClient(app, cookies={COOKIE: token}, headers={"x-csrf-token": csrf})
        gate.wait(timeout=5)
        return submit_markup(local, path, form, "remember", percent).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(write, ("60", "70"))) == [303, 409]
    with SessionLocal() as db:
        saved = db.scalars(select(SupplierMarkupRevision)).one()
        assert saved.previous_pct == 40 and saved.markup_pct in (60, 70)


def bulk_selection(html):
    versions = dict(re.findall(r'name="(version_\d+)" value="([a-f0-9]+)"', html))
    factors = dict(re.findall(r'name="(factor_\d+)" value="(\d+)"', html))
    return {**versions, **factors, "line": [key.split("_")[1] for key in versions]}


def test_bulk_factory_130_exact_codes_replay_and_no_publication(client):
    from app.models.supplier_prices import SupplierPriceDecision, SupplierPricePublication

    supplier = add_supplier("Cotillón Alberto")
    content = HEADER + "".join(f"{i:06};Manga x10u;774,66\n" for i in range(130)).encode()
    url = upload(client, supplier, content).headers["location"] + "/vincular"
    with SessionLocal.begin() as db:
        apply_snapshot(db, CatalogSnapshot(tuple(
            CatalogProduct(str(i + 500), "Manga", sale_unit="pack", manufacturer_code=f"{i:06}", barcode="otra")
            for i in range(130)
        )))
    html = client.get(url).text
    assert "Listos para confirmar (130)" in html and "$ 1.400,00" in html
    assert 'name="line" value="2" aria-label="Vincular línea 2" checked' in html
    assert len(bulk_selection(client.get(url + "?page=3").text)["line"]) == 30
    for n in (50, 50, 30):
        data = bulk_selection(html)
        assert len(data["line"]) == n
        html = client.post(url, data=data).text
        assert f"Equivalencias guardadas · {n}" in html
        assert "se omitieron" in client.post(url, data=data).text
    assert "Ya vinculados (130)" in html
    with SessionLocal() as db:
        costs = db.scalars(select(SupplierCostRevision)).all()
        assert {cost.code for cost in costs} == {f"{i:06}" for i in range(130)}
        assert len(costs) == 130 and all(c.conversion == 1 and c.vat_pct == 21 for c in costs)
        assert all(db.get(RestockProduct, c.product_id).external_id == str(int(c.code) + 500) for c in costs)
        assert not db.scalar(select(SupplierPriceDecision.id))
        assert not db.scalar(select(SupplierPricePublication.id))


def test_bulk_exclusions_unit_pack_and_stale_selection(client):
    supplier = add_supplier()
    other = add_supplier("Otro proveedor")
    content = HEADER + "".join(f"00{i};Manga x10u;100,00\n" for i in range(10)).encode() + b"009;Otro;90,00\n"
    content += b"010;Manga caja 20 x 50;20,00\n011;Manga x10u;20,00\n"
    url = upload(client, supplier, content).headers["location"] + "/vincular"
    with SessionLocal.begin() as db:
        products = [CatalogProduct(str(i + 100), "Chocolate" if i == 5 else "Manga",
                                   sale_unit=None if i == 4 else "unidad" if i == 0 else "pack",
                                   manufacturer_code="6" if i == 6 else f"00{i}", active=i != 3)
                    for i in range(10)]
        products.append(CatalogProduct("200", "Manga", sale_unit="pack", manufacturer_code="002", active=False))
        products.append(CatalogProduct("210", "Manga", sale_unit="pack", manufacturer_code="010"))
        products.append(CatalogProduct("211", "Manga x12u", sale_unit="pack", manufacturer_code="011"))
        apply_snapshot(db, CatalogSnapshot(tuple(products)))
        key = db.scalar(select(RestockProduct.id).where(RestockProduct.manufacturer_code == "007"))
        db.add(RestockProductSupplier(product_id=key, supplier_id=other, preferred=True))
    html = client.get(url).text
    data = bulk_selection(html)
    assert data["line"] == ["2", "3", "10"] and data["factor_2"] == "10"
    assert 'aria-label="Vincular línea 2" checked' not in html
    individual = client.get(url.removesuffix("/vincular") + "/filas/7").text
    assert "Código de fábrica exacto · 005" in individual and 'name="presentation" value=""' in individual
    review = client.get(url + "?grupo=revisar").text
    assert review.count("Confirmá el factor y el empaque") == 2
    for label in ("2 fichas", "inactiva", "Sin unidad", "Nombres muy distintos", "Sin coincidencia",
                  "Otro proveedor preferido", "Código repetido"):
        assert label in review
    with SessionLocal.begin() as db:
        apply_snapshot(db, CatalogSnapshot((CatalogProduct("101", "Manga nueva", sale_unit="pack",
                                                           manufacturer_code="001"),)))
    data["factor_2"] = "8"
    data["factor_10"] = "0"
    assert client.post(url, data=data).status_code == 400
    with SessionLocal() as db:
        assert not db.scalar(select(SupplierCostRevision.id))
    data["factor_10"] = "1"
    result = client.post(url, data=data)
    assert "se omitieron · 3" in result.text
    with SessionLocal() as db:
        assert dict(db.execute(select(SupplierCostRevision.code, SupplierCostRevision.conversion)).all()) == {
            "000": 8, "008": 1,
        }
