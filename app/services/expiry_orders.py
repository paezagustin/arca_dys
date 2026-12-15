"""Progreso por edición del pedido: al reemplazarlo se reutilizan ID y posiciones."""
from collections import defaultdict
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.models.business import Supplier
from app.models.expiries import ExpiryEntry
from app.models.restock import RestockProduct
from app.models.supplier_prices import ReceivedOrder, ReceivedOrderLine
from app.services import expiries, received_orders, restock

SKIPS = {"missing": "No llegó", "exempt": "No vence"}


def detail(db, order_id):
    header = db.execute(
        select(ReceivedOrder, Supplier.name).join(Supplier).where(ReceivedOrder.id == order_id)
        .with_for_update(read=True, of=ReceivedOrder)
    ).one_or_none()
    if not header:
        raise LookupError("No encontramos el pedido.")
    order, supplier = header
    history = defaultdict(list)
    entries = select(ExpiryEntry).options(joinedload(ExpiryEntry.expiry)).where(
        ExpiryEntry.order_id == order_id, ExpiryEntry.saved_at == order.saved_at
    ).order_by(ExpiryEntry.id)
    for entry in db.scalars(entries):
        history[entry.position, entry.product_id].append(entry)

    linked, pending = [], []
    lines = select(ReceivedOrderLine, RestockProduct).outerjoin(RestockProduct).where(
        ReceivedOrderLine.order_id == order_id
    ).order_by(ReceivedOrderLine.position)
    for line, product in db.execute(lines):
        if product is None:
            pending.append(line)
            continue
        actions = history[line.position, line.product_id]
        linked.append(dict(line=line, product=product, key=uuid4(),
                           dates=[a.expiry for a in actions if a.expiry_id],
                           skip=SKIPS.get(actions[-1].action) if actions else None))
    return dict(order=order, supplier=supplier, linked=linked, pending=pending, skips=SKIPS)


def save(db, order_id, position, values, actor):
    try:
        key = UUID(str(values.get("request_key")))
        version = UUID(str(values.get("version")))
    except ValueError:
        raise ValueError("Volvé a abrir el pedido.") from None
    action = values.get("action")
    if action not in {"date", *SKIPS}:
        raise ValueError("Elegí qué guardar.")
    received_orders.lock_order(db, order_id)
    line = received_orders.checked_line(db, order_id, position, version)
    if not line.product_id:
        raise ValueError("Primero vinculá el producto.")
    saved_at = db.get(ReceivedOrder, order_id).saved_at
    source = dict(order_id=order_id, saved_at=saved_at, position=position, product_id=line.product_id)
    previous = db.scalar(select(ExpiryEntry).where(ExpiryEntry.request_key == key))
    fields = dict(**source, action=action, actor_id=actor)
    if previous and any(getattr(previous, k) != v for k, v in fields.items()):
        raise restock.Conflict("Ese formulario ya se usó. Actualizá la página.")

    if action == "date":
        data = {k: values.get(k, "") for k in ("lot", "quantity", "expires_on", "confirm")}
        data.update(request_key=key, product_id=line.product_id,
                    unit=line.sale_unit if data["quantity"].strip() else "")
        result = expiries.create(db, data, actor, require_new=previous is None)
    else:
        if db.scalar(select(ExpiryEntry.id).filter_by(**source, action="date").limit(1)):
            raise restock.Conflict("Ya hay fechas cargadas para este renglón.")
        result = {"skip": SKIPS[action]}
    if not previous:
        db.add(ExpiryEntry(request_key=key, expiry_id=result.get("id"), **fields))
    return result
