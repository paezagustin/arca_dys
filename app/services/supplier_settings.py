"""Configuración administrativa y condiciones iniciales por proveedor."""
from app.models.supplier_prices import SupplierPriceSettings
from app.services import supplier_costs, supplier_markups
from app.services.restock import Conflict, require_version

MODES = {"automatica": "Automática", "subida_manual": "Subida manual", "solo_pedidos": "Solo pedidos"}


def vat_values(row):
    return {"vat_mode": row.vat_mode, "vat_pct": format(row.vat_pct.normalize(), "f") if row.vat_pct else "",
            "vat_recoverable": ""}


def defaults(db, supplier):
    row = db.get(SupplierPriceSettings, supplier.id)
    if row is None:
        return supplier_costs.vat_defaults(supplier), supplier_markups.DEFAULT_MARKUP
    return vat_values(row), row.markup_pct if row.markup_pct is not None else supplier_markups.DEFAULT_MARKUP


def order_defaults(db, supplier):
    """Para pedidos: sin configuración se conserva el IVA 21 % sumado de siempre, salvo Be Natural (sin IVA)."""
    row = db.get(SupplierPriceSettings, supplier.id)
    if row is None:
        vat = (supplier_costs.vat_defaults(supplier) if supplier_costs.is_be_natural(supplier)
               else {"vat_mode": "added", "vat_pct": "21", "vat_recoverable": ""})
        return vat, supplier_markups.DEFAULT_MARKUP
    return vat_values(row), row.markup_pct if row.markup_pct is not None else supplier_markups.DEFAULT_MARKUP


def save(db, supplier, values, actor_id):
    # El bloqueo del proveedor cubre también dos altas simultáneas sin configuración previa.
    db.refresh(supplier, with_for_update=True)
    if not supplier.active:
        raise Conflict("El proveedor está archivado.")
    row = db.get(SupplierPriceSettings, supplier.id, with_for_update=True)
    if row is None:
        row = SupplierPriceSettings(supplier_id=supplier.id, version=0)
    require_version(row, values["version"])
    if values["update_mode"] not in MODES:
        raise ValueError("Elegí cómo se actualiza la lista.")
    schedule, notes = values["schedule"].strip(), values["notes"].strip()
    if len(schedule) > 80 or not schedule.isprintable() or "\0" in notes:
        raise ValueError("Revisá el horario y las notas.")
    mode, rate, _ = supplier_costs.vat_terms(values)
    markup = values["markup_pct"].strip()
    row.markup_pct = supplier_markups.parse_markup(markup) if markup else None
    row.vat_mode, row.vat_pct = mode, rate
    row.update_mode, row.schedule, row.notes = values["update_mode"], schedule, notes
    row.version += 1
    row.updated_by = actor_id
    db.add(row)
