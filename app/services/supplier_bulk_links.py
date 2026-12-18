"""Cruce local por código de fábrica. Sólo guarda equivalencias y condiciones de costo."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256

from sqlalchemy import select

from app.models.business import Supplier
from app.models.restock import RestockProduct, RestockProductSupplier
from app.models.supplier_prices import (
    SupplierCostRevision, SupplierMarkupRevision, SupplierPriceDecision, SupplierPriceRow,
)
from app.services import supplier_costs, supplier_markups, supplier_settings, supplier_suggestions
from app.services.dys_catalog import SALE_UNITS
from app.services.listings import Page
from app.services.restock_catalog import SOURCE, lock_catalog
from app.services.supplier_price_review import rounded_price

PAGE_SIZE = 50
GROUPS = {"listos": "Listos para confirmar", "vinculados": "Ya vinculados", "revisar": "Para revisar uno por uno"}


@dataclass
class Match:
    row: SupplierPriceRow
    product: RestockProduct | None
    reason: str
    group: str = "revisar"
    factor: int | None = None
    gross: Decimal | None = None
    markup: Decimal | None = None
    price: Decimal | None = None
    version: str = ""
    can_create: bool = False


def _match(batch, supplier, row, products, cost, newer, ignored, decided, preferred, markup, defaults):
    product = products[0] if len(products) == 1 else None
    if row.state != "candidate":
        return Match(row, product, row.error or "Fila con observaciones")
    if not supplier.active or ignored:
        return Match(row, product, "Código ignorado o proveedor archivado")
    if newer:
        return Match(row, product, "Hay una equivalencia posterior")
    if cost:
        if cost.usable(row, supplier_active=True) and cost.chosen_supplier_id in (None, supplier.id):
            return Match(row, cost.product, "Equivalencia vigente", "vinculados")
        return Match(row, cost.product, "Revisá la equivalencia o el proveedor elegido")
    if decided:
        return Match(row, product, "Fila con decisión de precio")
    if not product:
        return Match(row, None, f"{len(products)} fichas con el mismo código" if products else "Sin coincidencia",
                     can_create=not products and len(row.code) <= 100)
    if not product.available:
        return Match(row, product, "Ficha inactiva o ausente")
    unit = product.catalog_sale_unit
    if unit not in SALE_UNITS:
        return Match(row, product, "Sin unidad de venta sincronizada")
    if preferred not in (None, supplier.id):
        return Match(row, product, "Otro proveedor preferido")
    if not supplier_suggestions.similar_name(row.description, product):
        return Match(row, product, "Nombres muy distintos")
    if markup and markup.valid_from > batch.list_date:
        return Match(row, product, "Hay un recargo posterior")

    count = supplier_suggestions.pack_factor(row.description)
    presentation = product.name + " " + product.description
    sold = supplier_suggestions.pack_factor(presentation)
    if sold is None and any(char.isdigit() for char in presentation):
        return Match(row, product, "Confirmá el factor y el empaque")
    if unit == "unidad" and count and sold in (1, count):
        factor = count
    elif unit in {"pack", "paquete", "caja", "bolsa"} and count and count > 1 and sold in (None, 1, count):
        factor = 1
    else:
        return Match(row, product, "Confirmá el factor y el empaque")
    vat, default_markup = defaults
    gross = supplier_costs.cost_with_vat(row.list_cost, vat=vat)
    pct = markup.markup_pct if markup else default_markup
    with localcontext() as context:
        context.prec = 42
        price = rounded_price(supplier_markups.calculate(gross / factor, pct))
    snapshot = (batch.id, batch.list_date, supplier.id, supplier.name, row.line_number, row.code, row.description,
                row.list_cost, product.id, product.version, product.name, product.description, unit, preferred,
                factor, vat["vat_mode"], vat["vat_pct"], gross, pct, markup.id if markup else None)
    version = sha256(repr(snapshot).encode()).hexdigest()
    return Match(row, product, "Venta por unidad" if factor > 1 else "", "listos", factor, gross, pct, price, version)


def matches(db, batch, supplier, rows, defaults, *, lock=False):
    codes = {row.code for row in rows if row.code}
    query = select(RestockProduct).where(
        RestockProduct.source == SOURCE, RestockProduct.manufacturer_code.in_(codes),
    ).order_by(RestockProduct.id)
    by_code = defaultdict(list)
    ids = []
    for product in db.scalars(query.with_for_update() if lock else query):
        by_code[product.manufacturer_code].append(product)
        ids.append(product.id)
    link = RestockProductSupplier
    preferred = dict(db.execute(select(link.product_id, link.supplier_id).where(
        link.product_id.in_(ids), link.preferred,
    )).all())
    revision = SupplierMarkupRevision
    latest = (select(revision).where(revision.product_id.in_(ids)).distinct(revision.product_id)
              .order_by(revision.product_id, revision.valid_from.desc(), revision.id.desc()))
    markups = {m.product_id: m for m in db.scalars(latest)}
    newer = set(db.scalars(select(SupplierCostRevision.code).where(
        SupplierCostRevision.supplier_id == supplier.id, SupplierCostRevision.code.in_(codes),
        SupplierCostRevision.valid_from > batch.list_date,
    )))
    decided = set(db.scalars(select(SupplierPriceDecision.line_number).where(SupplierPriceDecision.batch_id == batch.id)))
    costs = supplier_costs.costs_for_rows(db, batch, rows)
    ignored = supplier_costs.ignored_codes(db, supplier.id, rows)
    for row in rows:
        products = by_code[row.code]
        key = products[0].id if len(products) == 1 else None
        yield _match(batch, supplier, row, products, costs.get(row.code), row.code in newer, row.code in ignored,
                     row.line_number in decided, preferred.get(key), markups.get(key), defaults)


def page(db, batch, supplier, group, number, defaults):
    rows = db.scalars(select(SupplierPriceRow).where(SupplierPriceRow.batch_id == batch.id)
                      .order_by(SupplierPriceRow.line_number)).all()
    counts = dict.fromkeys(GROUPS, 0)
    items = []
    for item in matches(db, batch, supplier, rows, defaults):
        counts[item.group] += 1
        if item.group == group:
            items.append(item)
    pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    number = min(number, pages)
    start = (number - 1) * PAGE_SIZE
    return counts, Page(items[start:start + PAGE_SIZE], len(items), number, pages, PAGE_SIZE)


def confirm(db, batch, selections, actor_id):
    if not 1 <= len(selections) <= PAGE_SIZE:
        raise ValueError("Seleccioná entre 1 y 50 filas.")
    db.refresh(batch, with_for_update=True)
    # También impide que una sincronización inserte otra ficha con el mismo código.
    lock_catalog(db, wait=True)
    rows = db.scalars(select(SupplierPriceRow).where(
        SupplierPriceRow.batch_id == batch.id, SupplierPriceRow.line_number.in_(selections),
    ).order_by(SupplierPriceRow.code).with_for_update()).all()
    for row in rows:
        if row.code:
            supplier_costs.lock_code(db, batch.supplier_id, row.code)
    supplier = db.get(Supplier, batch.supplier_id, with_for_update={"read": True}, populate_existing=True)
    skipped = set(selections)
    defaults = supplier_settings.defaults(db, supplier)
    for item in matches(db, batch, supplier, rows, defaults, lock=True):
        line = item.row.line_number
        version, factor = selections[line]
        if item.group != "listos" or item.version != version:
            continue
        values = dict(defaults[0], conversion=factor,
                      presentation=f"{item.product.id}:{item.product.version}")
        try:
            supplier_costs.approve_cost(db, batch, item.row, actor_id, values)
        except ValueError as error:
            raise ValueError(f"Línea {line}. {error}") from error
        skipped.remove(line)
    db.flush()
    return sorted(skipped), defaults
