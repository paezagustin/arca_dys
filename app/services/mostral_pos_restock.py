"""Avisos de Mostral sobre la misma proyección y los faltantes de la web."""
from uuid import uuid4

from sqlalchemy import select

from app.models.restock import RestockNeed, RestockProduct
from app.services import restock, restock_catalog
from app.services.dys_catalog import MAX_ID
from app.services.mostral_pos_cash import PosCashError
from contracts.mostral_pos.v1.models import RestockNotice


def _commercial_product(db, presentation_id, fetch):
    if int(presentation_id) > MAX_ID:
        raise PosCashError(422, "invalid_request", "Revisá el ID de la presentación.")
    query = (select(RestockProduct).where(RestockProduct.source == restock_catalog.SOURCE,
                                        RestockProduct.external_id == presentation_id).with_for_update())
    product = db.scalar(query)
    if product is not None:
        return product
    if fetch is None:
        raise PosCashError(503, "temporarily_unavailable",
                           "La presentación aún no está en la copia local. Actualizá el catálogo de Faltantes.")
    # Coordinar con la sincronización y con avisos simultáneos de una ficha recién creada.
    restock_catalog.lock_catalog(db, wait=True)
    product = db.scalar(query)
    if product is not None:
        return product
    try:
        incoming = fetch(presentation_id)
        if incoming is not None:
            if incoming.external_id != presentation_id:
                raise ValueError("La identidad no coincide")
            restock_catalog.apply_snapshot(db, restock_catalog.CatalogSnapshot((incoming,)))
    except ValueError:
        raise PosCashError(503, "temporarily_unavailable",
                           "No se pudo actualizar la presentación desde Dulce y Salado.") from None
    if incoming is None:
        raise PosCashError(404, "not_found", "La presentación no figura en el catálogo comercial.")
    return db.scalar(query)


def register_notice(db, command, fetch):
    try:
        details = restock.purchase_fields({"quantity": command.quantity or "", "notes": command.notes})
    except ValueError as error:
        raise PosCashError(422, "invalid_request", str(error)) from None
    product = _commercial_product(db, command.presentation_id, fetch)
    try:
        need, _ = restock.ensure_waiting_need(db, product, str(uuid4()), details)
    except restock.Conflict as error:
        raise PosCashError(409, "product_unavailable", str(error)) from None
    db.flush()
    return need.id


def notice_state(db, receipt):
    info = db.execute(select(RestockNeed, RestockProduct, restock.has_active_supplier())
                      .join(RestockProduct, RestockProduct.id == RestockNeed.product_id)
                      .where(RestockNeed.id == receipt.resource_id)
                      .with_for_update(of=RestockNeed, read=True)).one_or_none()
    if info is None:
        raise PosCashError(404, "not_found", "No encontramos el faltante.")
    need, product, has_supplier = info
    order = restock.need_orders(db, [need]).get(need.id)
    return RestockNotice(receipt=receipt, presentation_id=product.external_id, status=need.status,
                         quantity=format(need.quantity, ".3f") if need.quantity is not None else None,
                         has_supplier=has_supplier, product_available=product.available,
                         order_id=order.id if order else None)
