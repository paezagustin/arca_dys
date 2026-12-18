"""Intenciones locales inmutables. Un envío incierto siempre repite el mismo contenido."""
import os
from uuid import uuid4

from sqlalchemy import select

from app.core.config import settings
from app.models.business import Supplier
from app.models.restock import RestockProduct
from app.models.supplier_prices import SupplierDraft, SupplierPriceRow
from app.services import (
    dys_prices,
    supplier_bulk_links,
    supplier_costs,
    supplier_orders,
    supplier_settings,
)
from app.services.dys_catalog import MAX_ID, SALE_UNITS
from app.services.dys_prices import INVALID_REPLY, DysPriceError
from app.services.restock_catalog import SOURCE, lock_catalog

PATH = "/api/internal/v1/product-drafts/"


def _exchange(body=None):
    if settings.environment != "production" or settings.integrations_mode != "production":
        raise DysPriceError("Modo de prueba. No se envían altas a DYS.")
    client = dys_prices.configured_client()
    if not client:
        raise DysPriceError("Falta configurar la conexión privada de precios de DYS.")
    return client.exchange(client.url.removesuffix(dys_prices.PATH) + PATH, body=body)


def categories(db):
    try:
        status, data = _exchange()
        rows = data.get("categories")
        if status != 200 or not isinstance(rows, list) or any(
            not isinstance(c, dict) or type(c.get("id")) is not int or not 0 < c["id"] <= MAX_ID
            or not isinstance(c.get("name"), str) or not c["name"].strip() for c in rows
        ):
            raise DysPriceError(INVALID_REPLY)
        return {c["id"]: c["name"] for c in rows}, ""
    except DysPriceError as error:
        local = db.execute(select(RestockProduct.catalog_category_id, RestockProduct.catalog_category_name)
                           .where(RestockProduct.source == SOURCE, RestockProduct.catalog_category_active,
                                  RestockProduct.catalog_category_id.is_not(None))
                           .distinct().order_by(RestockProduct.catalog_category_name))
        return dict(local.all()), f"{error} Se muestran las categorías de la última sincronización."


def history(db, batch_id):
    return {item.line_number: item for item in db.scalars(
        select(SupplierDraft).where(SupplierDraft.batch_id == batch_id).order_by(SupplierDraft.line_number)
    )}


def prepare(db, batch, choices, actor_id):
    selected = {choice.line: choice for choice in choices}
    if not selected or len(selected) != len(choices):
        raise ValueError("Revisá la selección de filas.")
    db.refresh(batch, with_for_update=True)
    lock_catalog(db, wait=True)
    rows = db.scalars(select(SupplierPriceRow).where(
        SupplierPriceRow.batch_id == batch.id, SupplierPriceRow.line_number.in_(selected),
    ).order_by(SupplierPriceRow.code).with_for_update()).all()
    if len(rows) != len(selected):
        raise ValueError("Hay filas ajenas a esta lista.")
    for row in rows:
        if row.code:
            supplier_costs.lock_code(db, batch.supplier_id, row.code)
    supplier = db.get(Supplier, batch.supplier_id, with_for_update={"read": True}, populate_existing=True)
    previous = history(db, batch.id)
    result = []
    defaults = supplier_settings.defaults(db, supplier)
    for match in supplier_bulk_links.matches(db, batch, supplier, rows, defaults, lock=True):
        row = match.row
        choice = selected[row.line_number]
        existing = previous.get(row.line_number)
        if not existing and not match.can_create:
            raise ValueError(f"Línea {choice.line} no disponible. Volvé a cruzar el pedido.")
        factor = supplier_costs.decimal_field(choice.factor, "el factor", 9, 6)
        name = choice.name.strip()
        if not name or not name.isprintable() or choice.unit not in SALE_UNITS or factor <= 0:
            raise ValueError(f"Revisá nombre, unidad y factor de la línea {choice.line}.")
        _, price = supplier_orders.quote(row, defaults, factor)
        if price != choice.price or not 0 < price <= dys_prices.MAX_PRICE:
            raise ValueError(f"Revisá el precio de la línea {choice.line}. Volvé a cruzar el pedido.")
        key = existing.id if existing else uuid4()
        payload = {"operation_id": str(key), "supplier_id": supplier.id, "manufacturer_code": row.code,
                   "category_id": choice.category, "name": name, "sale_unit": choice.unit, "price_ars": price}
        if existing:
            if existing.payload != payload or existing.factor != factor:
                raise ValueError(f"La línea {choice.line} ya tiene otra intención guardada.")
        else:
            db.add(SupplierDraft(id=key, batch_id=batch.id, line_number=choice.line,
                                 actor_id=actor_id, payload=payload, factor=factor))
        result.append({"line": choice.line, "id": key})
    db.commit()
    return result


def _receipt(payload):
    status, data = _exchange(payload)
    if status == 409:
        error = data.get("error")
        if error == {"code": "operation_id_reused"}:
            return "conflict", None
        if not isinstance(error, dict) or error.get("code") != "code_exists":
            raise DysPriceError(INVALID_REPLY)
        key = error.get("product_id")
        state = "existing"
    elif status in (200, 201) and data.get("operation_id") == payload["operation_id"]:
        key = data.get("product_id")
        state = "created"
    else:
        raise DysPriceError(INVALID_REPLY)
    if type(key) is not int or not 0 < key <= MAX_ID:
        raise DysPriceError(INVALID_REPLY)
    return state, key


def send(db, batch_id, key):
    draft = db.scalar(select(SupplierDraft).where(
        SupplierDraft.id == key, SupplierDraft.batch_id == batch_id,
    ).with_for_update().execution_options(populate_existing=True))
    if not draft:
        raise ValueError("No encontramos esa intención en la lista.")
    notice = ""
    if draft.state == "pending":
        try:
            draft.state, draft.dys_id = _receipt(draft.payload)
        except DysPriceError as error:
            notice = f"{error} La intención quedó guardada. Reintentá desde Cargar pedido."
    result = {"state": draft.state, "product": draft.dys_id, "notice": notice}
    db.commit()
    return result


def admin_base():
    url = os.getenv("DYS_ADMIN_URL", "").strip().rstrip("/")
    return url + "/catalog/product/" if url.startswith(("https://", "http://")) else ""
