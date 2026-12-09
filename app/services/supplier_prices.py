"""Validación y registro de listas CSV. Los candidatos conservan el costo de lista."""
import csv
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from hashlib import sha256
from io import StringIO
from uuid import UUID, uuid4

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.business import Supplier
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceOriginal, SupplierPriceRow

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10_000
HEADER = ["Codigo Barra", "Descripcion", "Precio"]
PRICE = re.compile(r"-?(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]{2}")
PRICE_LIMIT = Decimal("10000000000000000")


@dataclass
class ParsedRow:
    line_number: int
    code: str | None = None
    description: str | None = None
    raw_price: str | None = None
    list_cost: Decimal | None = None
    state: str = "candidate"
    error: str | None = None


@dataclass
class ParsedList:
    encoding: str | None
    rows: list[ParsedRow] = field(default_factory=list)
    error: str | None = None


def _list_cost(value: str) -> Decimal:
    if not value:
        raise ValueError("Falta el precio.")
    if len(value) > 60 or not PRICE.fullmatch(value):
        raise ValueError("Precio inválido. Usá coma y dos decimales, como 1.250,00.")
    cost = Decimal(value.replace(".", "").replace(",", "."))
    if not 0 < cost < PRICE_LIMIT:
        raise ValueError("El precio tiene que ser positivo y admitir hasta 16 enteros.")
    return cost


def _parse_row(line: int, cells: list[str]) -> ParsedRow:
    if len(cells) != len(HEADER):
        return ParsedRow(line, state="invalid", error="La fila debe tener tres columnas.")
    code, description, price = (cell.strip() for cell in cells)
    row = ParsedRow(line, description=description[:500] or None, raw_price=price[:60])
    errors = []
    if code and len(code) <= 120 and code.isprintable():
        row.code = code
    else:
        errors.append("Revisá el código. Es obligatorio y admite hasta 120 caracteres de texto.")
    if not description or len(description) > 500:
        errors.append("Revisá la descripción. Es obligatoria y admite hasta 500 caracteres.")
    try:
        row.list_cost = _list_cost(price)
    except ValueError as exc:
        errors.append(str(exc))
    if errors:
        row.state, row.error = "invalid", " ".join(errors)
    return row


def _flag_repeated_codes(rows: list[ParsedRow]) -> None:
    by_code = defaultdict(list)
    for row in rows:
        if row.code is not None:
            by_code[row.code].append(row)
    for group in by_code.values():
        if len(group) == 1:
            continue
        signatures = {(row.description, row.list_cost, row.state) for row in group}
        if len(signatures) > 1:
            lines = ", ".join(str(row.line_number) for row in group[:5])
            if len(group) > 5:
                lines += ", …"
            for row in group:
                row.state = "conflict"
                message = f"Código repetido con datos distintos. Revisá las líneas {lines}."
                row.error = f"{message} {row.error}" if row.error else message
        elif group[0].state == "candidate":
            for row in group[1:]:
                row.state = "duplicate"
                row.error = f"Fila repetida. Se conserva como candidata la línea {group[0].line_number}."


def parse_price_list(content: bytes) -> ParsedList:
    if content.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")) or b"\x00" in content:
        return ParsedList(None, error="Guardá el CSV como UTF-8 o Windows-1252.")
    try:
        decoded = content.decode("utf-8-sig")
        encoding = "utf-8"
    except UnicodeDecodeError:
        try:
            decoded = content.decode("cp1252")
            encoding = "cp1252"
        except UnicodeDecodeError:
            return ParsedList(None, error="Guardá el CSV como UTF-8 o Windows-1252.")
    reader = csv.reader(StringIO(decoded, newline=""), delimiter=";", strict=True)
    rows = []
    try:
        if next(reader, None) != HEADER:
            return ParsedList(encoding, error="El encabezado debe contener Codigo Barra, Descripcion y Precio, en ese orden.")
        while True:
            line = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            if not cells or (len(cells) == 1 and not cells[0].strip()):
                continue
            if len(rows) == MAX_ROWS:
                return ParsedList(encoding, error="La lista supera el máximo de 10.000 filas.")
            rows.append(_parse_row(line, cells))
    except csv.Error:
        return ParsedList(encoding, error=f"No se pudo leer el CSV desde la línea {reader.line_num}.")
    if not rows:
        return ParsedList(encoding, error="La lista no contiene filas.")
    _flag_repeated_codes(rows)
    return ParsedList(encoding, rows)


def record_price_list(
    db: Session, *, supplier_id: int, list_date: date, uploaded_by: int,
    origin: str, filename: str, content: bytes, commit: bool = True,
) -> tuple[UUID, bool]:
    """Devuelve el lote y si ya existía. El llamador puede confirmar con su propio historial."""
    if not content or len(content) > MAX_FILE_BYTES:
        raise ValueError("Elegí un CSV de hasta 2 MiB con contenido.")
    origin = origin.strip() or "Carga manual"
    if not origin.isprintable():
        raise ValueError("Revisá el texto del origen de la lista.")
    supplier = db.scalar(select(Supplier.id).where(Supplier.id == supplier_id, Supplier.active.is_(True))
                         .with_for_update(read=True))
    if supplier is None:
        raise ValueError("Elegí un proveedor activo de la lista.")

    digest = sha256(content).hexdigest()
    existing = select(SupplierPriceBatch.id).where(
        SupplierPriceBatch.supplier_id == supplier_id, SupplierPriceBatch.sha256 == digest,
    )
    if previous := db.scalar(existing):
        return previous, True

    parsed = parse_price_list(content)
    candidates = sum(row.state == "candidate" for row in parsed.rows)
    if candidates == 0:
        state = "rejected"
    elif candidates == len(parsed.rows):
        state = "validated"
    else:
        state = "with_issues"
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    filename = "".join(char for char in filename if char.isprintable()).strip()[:200] or "lista.csv"
    statement = pg_insert(SupplierPriceBatch).values(
        id=uuid4(), supplier_id=supplier_id, list_date=list_date, uploaded_by=uploaded_by,
        origin=origin, filename=filename, sha256=digest, encoding=parsed.encoding, state=state,
        row_count=len(parsed.rows), candidate_count=candidates, error=parsed.error,
    ).on_conflict_do_nothing(constraint="uq_supplier_price_batch_hash").returning(SupplierPriceBatch.id)
    batch_id = db.scalar(statement)
    if batch_id is None:
        return db.scalars(existing).one(), True

    db.execute(insert(SupplierPriceOriginal).values(batch_id=batch_id, content=content))
    if parsed.rows:
        db.execute(insert(SupplierPriceRow), [dict(asdict(row), batch_id=batch_id) for row in parsed.rows])
    if commit:
        db.commit()
    return batch_id, False
