"""Cruce temporal del pedido. Los importes del pedido nunca alimentan costos."""
import csv
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, localcontext
from io import StringIO

from sqlalchemy import select

from app.models.restock import RestockProduct
from app.models.supplier_prices import SupplierDraft, SupplierPriceRow
from app.services import (
    received_orders,
    supplier_bulk_links,
    supplier_costs,
    supplier_markups,
    supplier_suggestions,
)
from app.services.restock_catalog import SOURCE
from app.services.supplier_price_review import rounded_price
from app.utils.text import normalized

MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 1000
HEADERS = {
    "code": {"codigo", "cod", "codigo alberto", "codigo de barras", "codigo barra", "sku", "codigo producto", "codigo de producto", "codigo de fabrica", "cod. producto"},
    "name": {"nombre", "descripcion", "producto", "articulo"},
    "quantity": {"cant", "cantidad"},
    "price": {"precio", "neto", "precio unitario", "precio sin iva", "precio neto"},
}


def _reference_price(value):
    text = value.replace("$", "").strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", text):
        text = text.replace(".", "")
    if re.fullmatch(r"\d{1,16}(?:[.,]\d{1,2})?", text):
        return Decimal(text.replace(",", "."))
    return None


@dataclass
class Order:
    title: str
    rows: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)
    count: int = 0
    indicated: str = ""
    notice: str = ""
    number: str = ""
    order_date: date | None = None

    def add(self, code, name="", quantity="", price=""):
        self.count += 1
        if self.count > MAX_ROWS:
            raise ValueError("El pedido supera los 1000 renglones.")
        code = str(code).strip() if type(code) in (str, int) else ""
        if not code or len(code) > 120 or not code.isprintable():
            self.missing.append(self.count)
            return
        values = [str(v).strip()[:200] if type(v) in (int, float, str) else "" for v in (name, quantity, price)]
        self.rows.setdefault(code, []).append(values)


def read_order(content, number, pasted):
    if bool(content) == bool(pasted.strip()):
        raise ValueError("Subí un JSON o pegá una tabla, una opción por vez.")
    if len(content) > MAX_BYTES or len(pasted) > MAX_BYTES:
        raise ValueError("El pedido supera el límite de 4 MB.")
    if content:
        try:
            orders = json.loads(content.decode("utf-8-sig"))
        except (ValueError, RecursionError):
            raise ValueError("El archivo no es un JSON válido.") from None
        if not isinstance(orders, list) or not number:
            raise ValueError("Elegí el número de pedido del archivo.")
        found = [o for o in orders if isinstance(o, dict) and str(o.get("numero")) == number]
        if len(found) != 1 or not isinstance(found[0].get("renglones"), list):
            raise ValueError("Número ausente, repetido o sin renglones válidos.")
        item = found[0]
        order = Order(f"Pedido {number} · {str(item.get('fecha', ''))[:20]}",
                      indicated=str(item.get("cantidad_indicada", ""))[:16], notice=str(item.get("aviso") or "")[:300])
        order.number = number
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                order.order_date = datetime.strptime(str(item.get("fecha")), fmt).date()
                break
            except ValueError:
                continue
        for row in item["renglones"]:
            row = row if isinstance(row, dict) else {}
            order.add(row.get("codigo_alberto"), row.get("nombre"), row.get("cantidad"),
                      row.get("precio_alberto_sin_iva"))
        return order

    if not pasted.lstrip("\ufeff\r\n").strip():
        raise ValueError("Pegá una tabla con códigos.")
    order = Order("Tabla pegada")
    first = pasted.lstrip("\ufeff\r\n").splitlines()[0]
    separator = next((s for s in ("\t", ";", ",") if s in first), "\t")
    reader = csv.reader(StringIO(pasted.lstrip("\ufeff\r\n")), delimiter=separator, strict=True)
    try:
        header = [normalized(h.replace("_", " ")).strip(".: ") for h in next(reader)]
        columns = {}
        for index, label in enumerate(header):
            for key, labels in HEADERS.items():
                if label in labels:
                    if key == "code" and key in columns:
                        raise ValueError("Hay dos columnas de código.")
                    columns[key] = index
        if "code" not in columns:
            if columns:
                raise ValueError("Agregá un encabezado Código o pegá solo los códigos.")
            reader = csv.reader(StringIO(pasted.lstrip("\ufeff")), delimiter=separator, strict=True)
            columns = {"code": 0, "name": 1, "quantity": 2, "price": 3}
        for cells in reader:
            if cells:
                order.add(**{key: cells[i] if i < len(cells) else "" for key, i in columns.items()})
    except csv.Error:
        raise ValueError("Revisá los separadores y las comillas de la tabla.") from None
    return order


def quote(row, defaults, factor):
    vat, markup = defaults
    gross = supplier_costs.cost_with_vat(row.list_cost, vat=vat)
    with localcontext() as context:
        context.prec = 42
        price = rounded_price(supplier_markups.calculate(gross / factor, markup))
    return gross, int(price)


def proposed_name(row):
    name = re.sub(r"(?:^|\s)[(\[]?" + re.escape(row.code) + r"[)\]]?\s*$", "", row.description)
    return supplier_suggestions.SUFFIX.sub("", name).rstrip(" -·")[:180]


def preview(db, batch, supplier, order, drafts, defaults, *, suggestions=True):
    rows = db.scalars(select(SupplierPriceRow).where(
        SupplierPriceRow.batch_id == batch.id, SupplierPriceRow.code.in_(order.rows),
        SupplierPriceRow.state != "duplicate",
    ).order_by(SupplierPriceRow.line_number)).all()
    groups = {"linked": [], "review": [], "new": [], "pending": []}
    matches = {m.row.code: m for m in supplier_bulk_links.matches(db, batch, supplier, rows, defaults)}
    for code, references in order.rows.items():
        match = matches.get(code)
        notes = []
        for name, quantity, price in references:
            parts = [name, f"Cantidad {quantity}" if quantity else "", f"Precio {price}" if price else ""]
            if match and match.row.state == "candidate":
                if price and _reference_price(price) != match.row.list_cost:
                    parts.append("Revisar precio del pedido")
                if name and supplier_suggestions.pack_factor(name) != supplier_suggestions.pack_factor(match.row.description):
                    parts.append("Revisar empaque")
            notes.append(" · ".join(filter(None, parts)))
        item = {"code": code, "count": len(references), "references": notes, "match": match}
        if not match or match.row.state != "candidate":
            groups["pending"].append(item)
        elif match.group == "vinculados":
            groups["linked"].append(item)
        elif not match.can_create or match.row.line_number in drafts:
            groups["review"].append(item)
        else:
            row = match.row
            factor = received_orders.suggested_factor(row.description, "", supplier_suggestions.pack_factor(row.description) or 1)
            gross, price = quote(row, defaults, factor)
            item.update(name=proposed_name(row), factor=factor, gross=gross, price=price,
                        kg_factor=received_orders.suggested_factor(row.description, "kg", factor))
            groups["new"].append(item)
    if suggestions and groups["new"]:
        products = db.scalars(select(RestockProduct).where(RestockProduct.source == SOURCE)
                              .order_by(RestockProduct.id)).all()
        names = {p.id: supplier_suggestions.name_tokens(p.name + " " + p.presentation.partition(" · ")[2])
                 for p in products}
        barcodes = {}
        for product in products:
            if product.barcode:
                barcodes.setdefault(product.barcode, []).append(product)
        by_id = {p.id: p for p in products}
        for item in groups["new"]:
            codes = supplier_suggestions.barcode_options(item["code"])
            similar = {p.id: p for code in codes for p in barcodes.get(code, [])}
            for key in supplier_suggestions.name_matches(item["name"], names):
                similar[key] = by_id[key]
            item["similar"] = list(similar.values())
    return groups


def received_lines(db, batch, supplier, order, groups, defaults):
    lines = _batch_lines(db, batch, order, groups, defaults)
    pending = {item["code"]: item for item in groups["pending"]}
    if pending:
        for source in received_orders.order_batches(db, batch):
            if source.id == batch.id:
                continue
            remaining = Order(order.title, rows={code: order.rows[code] for code in pending})
            drafts = set(db.scalars(select(SupplierDraft.line_number).where(SupplierDraft.batch_id == source.id)))
            other = preview(db, source, supplier, remaining, drafts, defaults, suggestions=False)
            for code, line in _batch_lines(db, source, remaining, other, defaults).items():
                pending.pop(code)["other_batch"] = source.id
                lines[code] = line
            if not pending:
                break
    return [lines[code] for code in order.rows if code in lines]


def _batch_lines(db, batch, order, groups, defaults):
    linked = groups["linked"]
    costs = supplier_costs.costs_for_rows(db, batch, [item["match"].row for item in linked])
    markups = received_orders.latest_markups(db, batch, costs)

    lines = {}
    for item in linked + groups["new"] + groups["review"]:
        code = item["code"]
        row = item["match"].row
        if code in costs:
            cost = costs[code]
            pct = markups.get(cost.product.id, defaults[1])
            name, unit = cost.product.name, cost.revision.sale_unit
            terms = cost.revision
            factor = received_orders.suggested_factor(row.description, unit, terms.conversion)
            effective = cost.effective_cost(row)
            if factor != terms.conversion:
                effective = effective * terms.conversion / factor
            price = rounded_price(supplier_markups.calculate(effective, pct))
        elif "factor" in item:
            name, price = item["name"], item["price"]
            unit = "unidad" if item["factor"] > 1 else "presentación completa"
        else:
            name = row.description
            _, price = quote(row, defaults, 1)
            unit = "presentación completa"
        quantity = " + ".join(q for _, q, _ in order.rows[code] if q)
        lines[code] = dict(code=code, name=name, quantity=quantity, sale_unit=unit, sale_price=int(price))
    return lines
