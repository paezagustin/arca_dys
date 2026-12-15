"""Registro transaccional del XLS de Casa Alberto y sus lotes de revisión."""
from datetime import datetime
from hashlib import sha256
import re

from sqlalchemy.dialects.postgresql import insert

from app.models.billing import utcnow
from app.models.business import Supplier
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceDownload, SupplierPricePart, SupplierPriceWorkbook
from app.services.supplier_costs import is_alberto
from app.services.supplier_price_format import DownloadProblem
from app.services.supplier_prices import record_price_list
from scripts.suppliers import alberto_xls, casa_alberto

MANUAL = "subida manual Casa Alberto"


def _filename_date(filename):
    match = re.fullmatch(r".+_([0-9]{8})_[0-9]+\.xls", filename, re.I)
    if match:
        try:
            return datetime.strptime(match[1], "%d%m%Y").date()
        except ValueError:
            pass
    return None


def upload_workbook(db, *, supplier_id, user_id, filename, content, list_date):
    supplier = db.get(Supplier, supplier_id)
    if not supplier or not supplier.active or not is_alberto(supplier):
        raise ValueError("Elegí el proveedor activo Cotillón Alberto o revisá CASA_ALBERTO_SUPPLIER_ID.")
    # También se usa en Content-Disposition al descargar la evidencia.
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    filename = re.sub(r"[^a-zA-Z0-9_ .()-]", "_", filename)
    if not filename.lower().endswith(".xls"):
        filename = "CasaAlberto.xls"
    filename = filename[-200:]
    attempt = SupplierPriceDownload(supplier_id=supplier_id, attempted_at=utcnow())
    book = casa_alberto.Workbook(filename, list_date, content)
    try:
        register_workbook(db, attempt, book, user_id=user_id)
    except DownloadProblem:
        raise ValueError("XLS inválido. Subí el archivo original de CambiosPrecios, Precios o Bultos de Casa Alberto.") from None
    attempt.finished_at = utcnow()
    db.add(attempt)
    db.flush()
    detail_id = attempt.id if len(attempt.parts) > 1 else None
    result = attempt.batch_id, attempt.state == "unchanged", detail_id
    db.commit()
    return result


def register_workbook(db, attempt, workbook, *, user_id, kind=None):
    manual = kind is None
    origin = MANUAL if manual else "portal Casa Alberto"
    digest = sha256(workbook.content).hexdigest()
    db.execute(insert(SupplierPriceWorkbook).values(sha256=digest, content=workbook.content).on_conflict_do_nothing())
    attempt.xls_sha256 = digest
    attempt.xls_filename = workbook.filename
    attempt.list_date = workbook.list_date
    kind, title_date, prices = alberto_xls.read_workbook(workbook.content, kind)
    if manual:
        attempt.list_date = _filename_date(workbook.filename) or title_date or workbook.list_date
    parts = alberto_xls.csv_parts(prices)
    partial = kind == "cambios" or len(parts) > 1
    imported = rejected = False
    batches = []
    for number, content in enumerate(parts, 1):
        batch_id, duplicate = record_price_list(
            db, supplier_id=attempt.supplier_id, uploaded_by=user_id, list_date=attempt.list_date,
            origin=origin, filename=f"{workbook.filename[:-4]}-{number}.csv",
            content=content, commit=False,
        )
        batches.append(batch_id)
        imported |= not duplicate
        rejected |= db.get(SupplierPriceBatch, batch_id).state == "rejected"
    attempt.batch_id = batches[0]
    attempt.state = "format_changed" if rejected else "imported" if imported else "unchanged"
    result = "Hay partes rechazadas" if rejected else "Lista para revisión" if imported else "Sin novedades"
    attempt.message = f"{casa_alberto.NAMES[kind]} · {result} ({len(parts)} CSV)."
    if manual:
        attempt.message = f"{origin} · {attempt.message}"
    attempt.parts = [SupplierPricePart(number=n, batch_id=batch, partial=partial) for n, batch in enumerate(batches, 1)]
