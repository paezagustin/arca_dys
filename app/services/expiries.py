"""Controles manuales de vencimiento, sin movimientos de stock."""

import re
from datetime import timedelta
from decimal import Decimal
from math import ceil
from uuid import UUID

from sqlalchemy import Integer, and_, cast, column, func, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import joinedload

from app.models.billing import utcnow
from app.models.expiries import Expiry, ExpiryEvent
from app.models.mostral_pos import PosCashShift, PosSale, PosSaleCorrection
from app.models.restock import RestockProduct
from app.services import restock, restock_catalog
from app.services.business import record_date
from app.utils.text import normalized

URGENT_DAYS = 7
MID_DAYS = 15
NOTICE_DAYS = 30
BANDS = {
    "overdue": "Vencidos",
    str(URGENT_DAYS): f"0 a {URGENT_DAYS} días",
    str(MID_DAYS): f"{URGENT_DAYS + 1} a {MID_DAYS} días",
    str(NOTICE_DAYS): f"{MID_DAYS + 1} a {NOTICE_DAYS} días",
    "later": f"Más de {NOTICE_DAYS}",
}
REASONS = {"sold": "Vendido", "removed": "Retirado", "discarded": "Descartado"}


def today():
    return utcnow().astimezone(restock.LOCAL_ZONE).date()


def _recent_sales(db, day, references):
    """Una sola lectura de los 60 días comerciales para todo el lote."""
    if not references:
        return {}
    lines = func.jsonb_array_elements(PosSale.snapshot["lines"]).table_valued(
        column("item", JSONB)
    ).render_derived().lateral("lines")
    item = lines.c.item
    ref = item["presentation_id"].astext
    query = (
        select(ref, func.sum(cast(item["units"].astext, Integer)),
               func.sum(cast(item["net_grams"].astext, Integer)))
        .select_from(PosSale).join(PosCashShift, PosCashShift.id == PosSale.shift_id)
        .join(lines, true())
        .where(PosCashShift.business_date.between(day - timedelta(days=59), day),
               ~select(PosSaleCorrection.id).where(PosSaleCorrection.sale_id == PosSale.id).exists(),
               ref.in_(references))
        .group_by(ref)
    )
    return {key: (units or 0, grams or 0) for key, units, grams in db.execute(query)}


def _suggest(day, sales, quantity, unit, expires_on):
    remaining = (record_date(expires_on) - day).days
    days, daily, duration = NOTICE_DAYS, None, None
    reason = "Sin cantidad, se sugieren 30 días."
    if quantity is not None:
        quantity = restock.purchase_fields({"quantity": quantity})["quantity"]
        if quantity is None:
            raise ValueError("Cantidad inválida")
        units, grams = sales
        label = normalized(unit or "").rstrip(".")
        if label in {"kg", "kgs", "kilo", "kilos", "kilogramo", "kilogramos"}:
            sold, threshold = Decimal(grams) / 1000, 5
        elif label in {"g", "gr", "grs", "gramo", "gramos"}:
            sold, threshold = grams, 5000
        elif label in {"u", "un", "ud", "uds", "unidad", "unidades"}:
            sold, threshold = units, 12
        else:
            sold, threshold = 0, 12
        if sold:
            # Calcular con el total sin redondear la tasa diaria antes del techo.
            daily = float(Decimal(sold) / 60)
            duration = quantity * 60 / sold
            days = min(120, max(15, 15 * ceil(duration * Decimal("1.5") / 15)))
            reason = "Según las ventas de Mostral en 60 días, con un margen del 50 %."
            duration = float(duration)
        else:
            days = 90 if quantity >= threshold else NOTICE_DAYS
            reason = ("La unidad no es comparable con la venta registrada." if units or grams
                      else "Sin ventas registradas en Mostral en los últimos 60 días.")
            reason += f" Por la cantidad se sugieren {days} días."
    if remaining <= days:
        days = max(0, remaining)
        reason += f" Quedan {days} días como máximo. Ya entra en aviso."
        if remaining < 0:
            reason += " La fecha ya pasó."
    return dict(dias=days, motivo=reason, venta_diaria=daily, dias_para_vender=duration)


def suggest_notices(db, items):
    day = today()
    ids = {item["product_id"] for item in items}
    query = select(RestockProduct).where(RestockProduct.id.in_(ids), restock.available_product())
    products = {p.id: p.external_id if p.source == restock_catalog.SOURCE else None for p in db.scalars(query)}
    if products.keys() != ids:
        raise ValueError("Revisá las presentaciones.")
    refs = {products[i["product_id"]] for i in items if i["quantity"] is not None} - {None}
    sales = _recent_sales(db, day, refs)
    return [_suggest(day, sales.get(products[i["product_id"]], (0, 0)), i["quantity"], i["unit"], i["expires_on"])
            for i in items]


def suggest_notice(db, product_id, quantity, unit, expires_on):
    return suggest_notices(db, [dict(product_id=product_id, quantity=quantity, unit=unit, expires_on=expires_on)])[0]


def offer_suggestions(db):
    day = today()
    nearest = func.min(Expiry.expires_on)
    # Filtrar después de agrupar para que hoy y los vencidos excluyan toda la ficha.
    query = (
        select(RestockProduct.external_id, nearest)
        .join(Expiry, Expiry.product_id == RestockProduct.id)
        .where(RestockProduct.source == restock_catalog.SOURCE, Expiry.status == "open")
        .group_by(RestockProduct.external_id)
        .having(nearest > day, nearest <= day + timedelta(days=MID_DAYS))
        .order_by(nearest, RestockProduct.external_id)
    )
    return [{"external_id": key, "vence": date.isoformat(), "dias": (date - day).days}
            for key, date in db.execute(query)]


def band(days):
    if days < 0:
        return "overdue"
    for limit in (URGENT_DAYS, MID_DAYS, NOTICE_DAYS):
        if days <= limit:
            return str(limit)
    return "later"


def pos_summary(db, presentation_id):
    day = today()
    query = (
        select(func.count(Expiry.id), func.min(Expiry.expires_on))
        .join(Expiry.product)
        .where(RestockProduct.source == restock_catalog.SOURCE, RestockProduct.external_id == presentation_id,
               Expiry.status == "open", Expiry.expires_on <= day + timedelta(days=URGENT_DAYS))
    )
    count, expires = db.execute(query).one()
    return {"presentation_id": presentation_id, "count": count, "expires_on": expires,
            "days": (expires - day).days if expires else None}


def upcoming(day, limit=None):
    # Mostral conserva su horizonte fijo de consulta.
    cutoff = (day + func.coalesce(Expiry.notice_days, NOTICE_DAYS) if limit is None
              else day + timedelta(days=limit))
    return (select(Expiry).where(Expiry.status == "open", Expiry.expires_on <= cutoff)
            .order_by(Expiry.expires_on, Expiry.id))


def pos_alerts(db):
    day = today()
    query = upcoming(day, MID_DAYS).join(Expiry.product).with_only_columns(
        RestockProduct.name, RestockProduct.presentation, Expiry.expires_on, Expiry.lot, func.count().over()
    )
    rows = db.execute(query.limit(100)).all()
    return {"days_limit": MID_DAYS, "total": rows[0][-1] if rows else 0, "items": [
        dict(name=name, presentation=presentation, expires_on=expires, days=(expires - day).days, lot=lot)
        for name, presentation, expires, lot, _ in rows
    ]}


def notices(db):
    from app.services.dys_drafts import admin_base

    day, base = today(), admin_base()
    groups = [
        ("Vencidos", "urgent", []), ("Vencen hoy", "urgent", []),
        (f"En los próximos {URGENT_DAYS} días", "week", []), (f"En los próximos {NOTICE_DAYS} días", "month", []),
        ("Avisos anticipados", "month", []),
    ]
    for row in db.scalars(upcoming(day).options(joinedload(Expiry.product))):
        days = (row.expires_on - day).days
        product = row.product
        index = sum(days > boundary for boundary in (-1, 0, URGENT_DAYS, NOTICE_DAYS))
        when = ("Venció hace 1 día" if days == -1 else f"Venció hace {-days} días" if days < 0 else
                "Vence hoy" if not days else "Mañana" if days == 1 else f"En {days} días")
        offer = None
        if base and product.source == restock_catalog.SOURCE and product.external_id and 1 <= days <= MID_DAYS:
            offer = f"{base}{product.external_id}/change/"
        details = [product.presentation, row.lot and f"Lote {row.lot}",
                   row.quantity and f"{row.quantity.normalize():f} {row.unit}".replace(".", ",", 1), row.location]
        groups[index][2].append((row, " · ".join(filter(None, details)), when, offer))
    late, due, week, month, early = [len(group[2]) for group in groups]
    summary = [late and f"{late} vencido{'s' if late > 1 else ''}", due and f"{due} hoy",
               week and f"{week} esta semana", month and f"{month} en {NOTICE_DAYS} días",
               early and f"{early} con aviso anticipado"]
    return dict(groups=groups, summary=" · ".join(filter(None, summary)))


def alerts(db):
    day = today()
    query = upcoming(day).join(Expiry.product).with_only_columns(
        Expiry.id, Expiry.expires_on, RestockProduct.name
    )
    items = []
    for identifier, expires, name in db.execute(query):
        days = (expires - day).days
        # La división intermedia de la lista no genera otro aviso.
        stage = band(days) if days <= URGENT_DAYS else str(NOTICE_DAYS)
        if days > NOTICE_DAYS:
            stage = "anticipado"
        items.append({
            "id": identifier, "expires_on": expires.isoformat(), "name": name, "days": days, "stage": stage,
        })
    return items


def products(db, q):
    q = restock.checked_text(q, "la búsqueda", 180)
    if not normalized(q):
        return []
    exact = RestockProduct.barcode == q
    statement = (
        select(RestockProduct)
        .where(restock.available_product(), or_(exact, and_(*restock.matching(RestockProduct.search_text, q))))
        .order_by(exact.desc(), RestockProduct.name_key, RestockProduct.presentation, RestockProduct.id)
        .limit(20)
    )
    return [product_data(row) for row in db.scalars(statement)]


def product_data(row):
    return {"id": row.id, "name": row.name, "presentation": row.presentation, "barcode": row.barcode}


def snapshot(row):
    return {
        "id": row.id,
        "product_id": row.product_id,
        "expires_on": row.expires_on.isoformat(),
        "notice_days": row.notice_days,
        "lot": row.lot,
        "location": row.location,
        "notes": row.notes,
        "unit": row.unit,
        "quantity": format(row.quantity.normalize(), "f") if row.quantity is not None else None,
        "status": row.status,
        "version": row.version,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat(),
        "closed_by": row.closed_by,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
    }


def open_by_product(db, product_ids):
    grouped = {identifier: [] for identifier in product_ids}
    if grouped:
        query = (select(Expiry).where(Expiry.product_id.in_(product_ids), Expiry.status == "open")
                 .order_by(Expiry.expires_on, Expiry.id))
        for row in db.scalars(query):
            grouped[row.product_id].append(snapshot(row))
    return grouped


def listing(db, product_id, status, selected):
    if status not in {"open", "closed", *REASONS} or (selected and selected not in {*BANDS, "alerts"}):
        raise ValueError("Revisá los filtros")
    day = today()
    query = select(Expiry)
    if product_id:
        query = query.where(Expiry.product_id == restock.positive_id(product_id))
    counts = dict.fromkeys(BANDS, 0)
    if status != "open":
        dates = query.with_only_columns(Expiry.expires_on).where(Expiry.status == "open")
        for value in db.scalars(dates):
            counts[band((value - day).days)] += 1
    query = query.where(Expiry.status != "open" if status == "closed" else Expiry.status == status)
    items = []
    for row in db.scalars(query.options(joinedload(Expiry.product)).order_by(Expiry.expires_on, Expiry.id)):
        days = (row.expires_on - day).days
        key = band(days)
        if status == "open":
            counts[key] += 1
        if not selected or key == selected or (selected == "alerts" and status == "open" and days <= (row.notice_days or NOTICE_DAYS)):
            items.append(dict(snapshot(row), product=product_data(row.product), days=days, band=key))
    return {"items": items, "counts": counts, "today": day.isoformat()}


class Matches(restock.Conflict):
    def __init__(self, rows):
        self.items = [snapshot(row) for row in rows]
        self.confirm = ",".join(f"{row.id}:{row.version}" for row in rows)
        super().__init__("Ya hay controles parecidos. ¿Querés guardar igual?")


def check_matches(db, product_id, fields, location, values, skip=None):
    lot = normalized(fields["lot"])
    opened = select(Expiry).where(Expiry.product_id == product_id, Expiry.status == "open").order_by(Expiry.id)
    matches = []
    for row in db.scalars(opened):
        if row.id == skip or normalized(row.location) != normalized(location):
            continue
        other = normalized(row.lot)
        same = lot == other if lot and other else fields["expires_on"] == row.expires_on
        if same:
            matches.append(row)
    if matches:
        warning = Matches(matches)
        if values.get("confirm") != warning.confirm:
            raise warning


def editable(values):
    notice = values.get("notice_days")
    if notice not in (None, "") and (not re.fullmatch(r"[0-9]{1,3}", str(notice)) or not 1 <= int(notice) <= 365):
        raise ValueError("Ingresá una anticipación de 1 a 365 días.")
    fields = restock.purchase_fields(values)
    fields.setdefault("unit", "")
    if bool(fields["unit"]) != (fields["quantity"] is not None):
        raise ValueError("Completá cantidad y unidad juntas, o dejá las dos vacías.")
    return dict(
        fields,
        notice_days=int(notice) if notice else None,
        expires_on=record_date(values.get("expires_on")),
        lot=restock.checked_text(values.get("lot"), "el lote", 100),
    )


def audit(db, row, actor, action, before=None):
    db.flush()
    after = snapshot(row)
    db.add(ExpiryEvent(expiry_id=row.id, actor_id=actor, action=action, before=before, after=after))
    return after


def create(db, values, actor, *, require_new=False):
    try:
        key = UUID(str(values.get("request_key")))
    except ValueError:
        raise ValueError("Volvé a abrir el formulario antes de guardar.") from None
    product_id = restock.positive_id(values.get("product_id"))
    fields = editable(values)
    location = restock.checked_text(values.get("location"), "la ubicación", 160)
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"expiry:{key}", 0))))
    existing = db.scalar(select(Expiry).where(Expiry.request_key == key))
    if existing and require_new:
        raise restock.Conflict("Ese formulario ya se usó. Actualizá la página.")
    if existing:
        # Comparar contra el alta original aunque después hayan corregido o cerrado el control.
        original = db.scalar(
            select(ExpiryEvent.after).where(ExpiryEvent.expiry_id == existing.id, ExpiryEvent.action == "create")
        )
        submitted = {"product_id": product_id, "created_by": actor, "location": location, **fields}
        submitted["expires_on"] = fields["expires_on"].isoformat()
        if fields["quantity"] is not None:
            submitted["quantity"] = format(fields["quantity"].normalize(), "f")
        if not original or any(original.get(name) != value for name, value in submitted.items()):
            raise restock.Conflict("Ese formulario ya se usó. Actualizá la página.")
        return snapshot(existing)
    # Serializa las altas y correcciones de la misma ficha antes de buscar coincidencias.
    product = db.get(RestockProduct, product_id, with_for_update=True)
    if not product or not product.available:
        raise LookupError("El producto ya no está disponible.")
    check_matches(db, product_id, fields, location, values)
    row = Expiry(request_key=key, product_id=product_id, location=location, created_by=actor, **fields)
    db.add(row)
    return audit(db, row, actor, "create")


def change(db, identifier, values, actor, *, close):
    identifier = restock.positive_id(identifier)
    if not close:
        product = select(Expiry.product_id).where(Expiry.id == identifier).scalar_subquery()
        db.scalar(select(RestockProduct.id).where(RestockProduct.id == product).with_for_update())
    row = db.get(Expiry, identifier, with_for_update=True)
    if not row:
        raise LookupError("No encontramos el control.")
    restock.require_version(row, values.get("version"))
    if row.status != "open":
        raise restock.Conflict("Ese control ya está cerrado.")
    before = snapshot(row)
    if close:
        reason = values.get("reason")
        if reason not in REASONS:
            raise ValueError("Elegí el motivo del cierre.")
        row.status, row.closed_by, row.closed_at = reason, actor, utcnow()
    else:
        fields = editable({**before, "quantity": before["quantity"] or "", **values})
        if fields["lot"] != row.lot or fields["expires_on"] != row.expires_on:
            check_matches(db, row.product_id, fields, row.location, values, row.id)
        for name, value in fields.items():
            setattr(row, name, value)
    row.version += 1
    return audit(db, row, actor, "close" if close else "edit", before)
