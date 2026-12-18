"""Conversión de la planilla pública de Be Natural al perfil PREC-6."""
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import re
import unicodedata

from app.services.supplier_price_format import DownloadProblem, HEADER, MAX_FILE_BYTES, MAX_ROWS, PRICE_LIMIT

MIN_ROWS = 200
UNPRICED = {"consultar", "a consultar", "sin stock", "agotado"}
DATE = re.compile(r"\bVigente al (\d{2}/\d{2}/\d{4})\b", re.I)
PRICE = re.compile(r"\$?\s*((?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)(?:,[0-9]{1,2})?)")
PACK = re.compile(r"^(?:\d|x\s*\d|unidad(?:es)?\b|(?:caja|pack|bolsa|bulto|bolsón|pote|frasco|paquete)\s+x(?=\s|\d|$))", re.I)


def _slug(value):
    plain = unicodedata.normalize("NFKD", value.upper()).encode("ascii", "ignore").decode()
    plain = re.sub(r"(?<=\d)\s+(?=(?:KG|GRS?|G|ML|LT|L)\b)", "", plain)
    return re.sub("[^A-Z0-9]+", "-", plain).strip("-")


def _code(product, pack):
    name, unit = _slug(product), _slug(pack)
    if not name or (pack and not unit):
        raise ValueError
    code = f"BN-{name}" + (f"-{unit}" if unit else "")
    if len(code) > 120:
        code = code[:103] + "-" + sha256(code.encode()).hexdigest()[:16].upper()
    return code


def convert(content):
    try:
        return _convert(content)
    except (ValueError, csv.Error):
        raise DownloadProblem("format_changed", "Revisá la fecha, los productos y los precios de Be Natural.") from None


def _convert(content):
    if len(content) > MAX_FILE_BYTES or b"\0" in content:
        raise ValueError
    output = StringIO()
    writer = csv.writer(output, delimiter=";", lineterminator="\n")
    writer.writerow(HEADER)
    day = product = None
    count = 0
    for cells in csv.reader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True):
        if not cells or not any(cell.strip() for cell in cells):
            continue
        if len(cells) != 5:
            raise ValueError
        label, price = " ".join(cells[1].split()), cells[4].strip()
        if match := DATE.search(label):
            day = datetime.strptime(match[1], "%d/%m/%Y").date()
            product = None
            continue
        if price.casefold() in {"precio", "precios", "precio sin iva"}:
            product = None
            continue
        if price.casefold() in UNPRICED:
            # Presentación sin precio publicado: no entra al lote y el producto sigue vigente.
            continue
        if not price:
            # De una secuencia categoría / producto sólo queda el último título.
            product = label if day and not re.search(r"whatsapp|dirección|lista de precios", label, re.I) else None
            continue
        match = PRICE.fullmatch(price)
        if not label or not day or not match or len(price) > 60:
            raise ValueError
        amount = Decimal(match[1].replace(".", "").replace(",", "."))
        if not 0 < amount < PRICE_LIMIT:
            raise ValueError
        if PACK.match(label):
            if not product:
                raise ValueError
            description, code = f"{product} · {label}", _code(product, label)
        else:
            description, code = label, _code(label, "")
            product = None
        if len(description) > 500:
            raise ValueError
        writer.writerow([code, description, f"{amount:.2f}".replace(".", ",")])
        count += 1
    result = output.getvalue().encode()
    if not day or not MIN_ROWS <= count <= MAX_ROWS or len(result) > MAX_FILE_BYTES:
        raise ValueError
    return day, result
