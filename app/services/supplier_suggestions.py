"""Indicios para revisar nombres, empaques y presentaciones de proveedores."""
import re

from rapidfuzz import fuzz, process
from sqlalchemy import select

from app.models.restock import RestockProduct
from app.services import dys_catalog
from app.services.restock import available_product
from app.services.restock_catalog import CatalogReadError, SOURCE
from app.utils.text import normalized

MIN_SCORE = 75
SUFFIX = re.compile(r"(?:^|\s)\d{2,5}-\d{3,8}\s*$")
PACK = re.compile(r"\b(?:bulto|caja|pack)\s*(?:de\s*)?(\d{1,5})\s*[x×]\s*"
                  r"(?=\d+(?:[.,]\d+)?\s*(?:kg|grs?|g|gramos|ml|cc|lts?|l|un|u)\b)")
UNITS = re.compile(r"(?<![a-z])[x×]\s*(\d{1,5})\s*(?:unidades|unid|un|u)\b")
SIMPLE = re.compile(r"(?<![a-z])[x×]\s*(\d{1,5})\b(?!\s*(?:kg|grs?|g|gramos|ml|cc|lts?|l|cm|mm|m)\b)")


def barcode_options(code):
    if not re.fullmatch(r"(?:[0-9]{12}|[0-9]{14})", code):
        return [code]
    base = code[1:13] if len(code) == 14 else code
    total = sum(int(digit) * (1 if i % 2 == 0 else 3) for i, digit in enumerate(base))
    return [code, base + str(-total % 10)]


def pack_factor(description):
    text = SUFFIX.sub("", normalized(description))
    match = PACK.search(text)
    if match:
        return int(match[1]) or None
    if re.search(r"\b\d+\s*(?:paq\.?|paquetes?)?\s*[x×]\s*\d", text):
        return None
    match = UNITS.search(text) or SIMPLE.search(text)
    if match:
        return int(match[1]) or None
    if re.search(r"\b(?:bulto|pack|caja)\b|\d\s*[x×]\s*\d", text):
        return None
    return 1


def name_tokens(text):
    text = SUFFIX.sub("", normalized(text))
    text = PACK.sub("", text)
    text = UNITS.sub("", text)
    text = SIMPLE.sub("", text)
    text = re.sub(r"\b(\d+)\s*(?:g|gr|grs|gramos)\b", r"\1g", text)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def similar_name(description, product):
    brand = product.presentation.partition(" · ")[2]
    return fuzz.token_set_ratio(name_tokens(description), name_tokens(f"{product.name} {brand}")) >= MIN_SCORE


def name_matches(description, names):
    query = name_tokens(description)
    if not query:
        return {}
    return {key: score for _, score, key in process.extract(
        query, names, scorer=fuzz.token_set_ratio, limit=3, score_cutoff=MIN_SCORE,
    )}


def suggest(db, row):
    codes = barcode_options(row.code)
    fetch = dys_catalog.configured_barcode_fetch()
    remote = None
    if fetch:
        try:
            remote = fetch(codes)
        except CatalogReadError:
            pass
    products = select(RestockProduct).where(RestockProduct.source == SOURCE, available_product())
    names, strong = {}, {}
    # En la copia de catálogo, presentation se arma como «unidad · marca».
    for key, external, barcode, factory, name, presentation in db.execute(products.with_only_columns(
        RestockProduct.id, RestockProduct.external_id, RestockProduct.barcode,
        RestockProduct.manufacturer_code, RestockProduct.name, RestockProduct.presentation,
    ).order_by(RestockProduct.id)):
        if factory == row.code:
            strong[key] = f"Código de fábrica exacto · {factory}"
        elif remote is not None and external in remote:
            strong[key] = f"Código de barras en DYS · {remote[external]}"
        elif remote is None and barcode in codes:
            strong[key] = f"Código de barras en la copia local · {barcode}"
        brand = presentation.partition(" · ")[2]
        names[key] = name_tokens(f"{name} {brand}")
    reasons = dict(strong)
    for key, score in name_matches(row.description, names).items():
        label = f"Nombre · {score:.0f}/100"
        reasons[key] = f"{strong[key]} · {label}" if key in strong else label
    if not reasons:
        return [], {}
    selected = {p.id: p for p in db.scalars(products.where(RestockProduct.id.in_(reasons)))}
    return [selected[key] for key in reasons if key in selected], reasons
