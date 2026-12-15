"""Normalización BIFF8. Los conflictos viajan juntos para que el lector CSV los marque."""
import csv
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from itertools import chain
import re
import unicodedata

import xlrd

from app.services.supplier_price_format import DownloadProblem, HEADER, MAX_FILE_BYTES, MAX_ROWS, PRICE_LIMIT
from scripts.suppliers.casa_alberto import MAX_XLS, OLE

PROFILES = {
    "cambios": ("rptCambiosPreciosPagina", ("codigo", "descripcion", "precio", "fh.cambio")),
    "precios": ("rptPreciosExcelPagina", ("codigo barra", "descripcion", "precio")),
    "bultos": ("rptBultosPagina", ("codigo barra", "descripcion", "precio")),
}
Article = tuple[str, str, Decimal]


@dataclass
class PriceList:
    rows: list[Article] = field(default_factory=list)
    conflicts: dict[str, list[Article]] = field(default_factory=dict)
    latest: dict[str, date] = field(default_factory=dict)


def _header(value):
    return "".join(char for char in unicodedata.normalize("NFD", str(value).strip().lower())
                   if not unicodedata.combining(char))


def _format_error():
    return DownloadProblem("format_changed", "Cambio de formato en la lista XLS de Casa Alberto.")


def normalize(kind: str, content: bytes) -> PriceList:
    return read_workbook(content, kind)[2]


def _title_date(sheet, header):
    for i in range(header):
        for cell in sheet.row_values(i):
            match = re.search(r"(?<!\d)(\d{2}/\d{2}/\d{4})(?!\d)", str(cell))
            if match:
                try:
                    return datetime.strptime(match[1], "%d/%m/%Y").date()
                except ValueError:
                    continue
    return None


def read_workbook(content: bytes, kind: str | None = None) -> tuple[str, date | None, PriceList]:
    if not content.startswith(OLE) or len(content) > MAX_XLS:
        raise _format_error()
    try:
        # xlrd puede emitir diagnósticos con fragmentos del libro dañado.
        with xlrd.open_workbook(file_contents=content, logfile=StringIO(), on_demand=True) as book:
            if book.biff_version != 80:
                raise _format_error()
            if kind is None:
                kind, = (key for key, (name, _) in PROFILES.items() if name in book.sheet_names())
            name, columns = PROFILES[kind]
            sheet = book.sheet_by_name(name)
            start = next(i + 1 for i in range(sheet.nrows)
                         if tuple(map(_header, sheet.row_values(i, 0, len(columns)))) == columns)
            return kind, _title_date(sheet, start - 1), _articles(sheet, start, kind)
    except Exception:
        # El lector BIFF también arroja struct.error, IndexError y errores OLE.
        raise _format_error() from None


def _articles(sheet, start, kind):
    result = PriceList()
    versions = {}
    for i in range(start, sheet.nrows):
        a, b, c = sheet.row(i)[:3]
        if not b.value and not c.value and a.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_TEXT):
            continue  # Separador o sección combinada.
        if (a.ctype != xlrd.XL_CELL_TEXT or b.ctype != xlrd.XL_CELL_TEXT
                or not a.value.strip() or not b.value.strip() or c.ctype != xlrd.XL_CELL_NUMBER):
            raise _format_error()
        code, description = a.value, b.value.strip()
        price = Decimal(str(c.value))
        if (not 0 < price < PRICE_LIMIT or price != price.quantize(Decimal(".01"))
                or not code.isprintable() or code != code.strip() or len(code) > 120
                or len(description) > 500 or "\0" in description):
            raise _format_error()
        if kind == "cambios":
            changed = datetime.strptime(sheet.cell_value(i, 3).strip(), "%d/%m/%Y").date()
            result.latest[code] = max(changed, result.latest.get(code, changed))
        versions.setdefault(code, {})[(code, description, price.quantize(Decimal(".01")))] = None
    if not versions:
        raise _format_error()
    for code, variants in versions.items():
        if len(variants) == 1:
            result.rows.extend(variants)
        else:
            result.conflicts[code] = list(variants)
    return result


def csv_parts(result: PriceList) -> list[bytes]:
    def encode(rows):
        output = StringIO(newline="")
        csv.writer(output, delimiter=";").writerows(rows)
        return output.getvalue().encode("utf-8")

    header = encode([HEADER])
    parts, buffer, count = [], bytearray(header), 0
    groups = chain(([item] for item in result.rows), result.conflicts.values())
    for group in groups:
        block = encode((code, description, f"{price:.2f}".replace(".", ",")) for code, description, price in group)
        if len(group) > MAX_ROWS or len(header) + len(block) > MAX_FILE_BYTES:
            raise _format_error()
        if count + len(group) > MAX_ROWS or len(buffer) + len(block) > MAX_FILE_BYTES:
            parts.append(bytes(buffer))
            buffer, count = bytearray(header), 0
        buffer.extend(block)
        count += len(group)
    if count:
        parts.append(bytes(buffer))
    return parts
