"""Equivalencias aprobadas y costos de compra de presentaciones DYS."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
import os
import re

from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.orm import aliased

from app.models.business import Supplier
from app.models.restock import RestockProduct, RestockProductSupplier
from app.models.supplier_prices import SupplierCostRevision, SupplierIgnoredCode, SupplierPriceBatch, SupplierPriceRow
from app.services.dys_catalog import SALE_UNITS
from app.services.restock import (
    Conflict, add_supplier_products, available_product, matching, positive_id, require_version,
    set_supplier_preference,
)
from app.services.restock_catalog import SOURCE
from app.utils.text import normalized

VAT_MODES = {"none": "Sin ajuste de IVA", "added": "IVA fuera del precio", "included": "IVA incluido en el precio"}


@dataclass(frozen=True)
class ListCost:
    revision: SupplierCostRevision
    product: RestockProduct
    approved_description: str
    linked: bool
    chosen_supplier_id: int | None
    chosen_supplier: str | None
    superseded: bool

    def effective_cost(self, row):
        if normalized(self.approved_description) == normalized(row.description):
            return effective_cost(row.list_cost, self.revision)
        return None

    def usable(self, row, *, supplier_active):
        return (
            not self.superseded and supplier_active and self.linked and self.product.available
            and self.product.catalog_sale_unit == self.revision.sale_unit
            and self.effective_cost(row) is not None
        )


def is_alberto(supplier):
    configured = os.getenv("CASA_ALBERTO_SUPPLIER_ID", "").strip()
    return str(supplier.id) == configured if configured else normalized(supplier.name) == "cotillon alberto"


def is_be_natural(supplier):
    configured = os.getenv("BE_NATURAL_SUPPLIER_ID", "").strip()
    return str(supplier.id) == configured if configured else normalized(supplier.name) == "be natural"


def vat_defaults(supplier):
    if not is_be_natural(supplier) and is_alberto(supplier):
        return {"vat_mode": "added", "vat_pct": "21", "vat_recoverable": ""}
    return {"vat_mode": "none", "vat_pct": "", "vat_recoverable": ""}


def cost_with_vat(list_cost, terms=None, *, vat=None):
    """Mercadería por empaque, con descuento y el IVA que integra el costo, antes del flete."""
    if list_cost is None:
        return None
    if terms is None:
        rate = Decimal(vat["vat_pct"]) if vat["vat_mode"] == "added" else Decimal(0)
        return list_cost * (1 + rate / 100)
    with localcontext() as context:
        context.prec = 42
        return _merchandise(list_cost, terms)


def _merchandise(list_cost, terms):
    discounted = list_cost * (1 - terms.discount_pct / 100)
    multiplier = 1 + terms.vat_pct / 100
    if terms.vat_mode == "added" and not terms.vat_recoverable:
        return discounted * multiplier
    if terms.vat_mode == "included" and terms.vat_recoverable:
        return discounted / multiplier
    return discounted


def effective_cost(list_cost, terms):
    """ARS por base de venta. Conservar la precisión para el cálculo de recargos."""
    with localcontext() as context:
        context.prec = 42
        return (_merchandise(list_cost, terms) + terms.freight) / terms.conversion


def cost_cents(amount):
    if amount is None:
        return None
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def costs_for_rows(db, batch, rows):
    codes = {row.code for row in rows if row.state == "candidate"}
    if not codes:
        return {}
    revision = SupplierCostRevision
    source = aliased(SupplierPriceRow)
    link = aliased(RestockProductSupplier)
    preferred = aliased(RestockProductSupplier)
    newer = aliased(SupplierCostRevision)
    superseded = select(newer.id).where(
        newer.supplier_id == revision.supplier_id, newer.code == revision.code, newer.valid_from > batch.list_date,
    ).exists()
    query = (
        select(revision, RestockProduct, source.description, link.product_id.is_not(None),
               preferred.supplier_id, Supplier.name, superseded)
        .join(RestockProduct, RestockProduct.id == revision.product_id)
        .join(source, and_(source.batch_id == revision.batch_id, source.line_number == revision.line_number))
        .outerjoin(link, and_(link.product_id == revision.product_id, link.supplier_id == revision.supplier_id))
        .outerjoin(preferred, and_(preferred.product_id == revision.product_id, preferred.preferred))
        .outerjoin(Supplier, Supplier.id == preferred.supplier_id)
        .where(revision.supplier_id == batch.supplier_id, revision.valid_from <= batch.list_date,
               revision.code.in_(codes))
        .distinct(revision.code)
        .order_by(revision.code, revision.valid_from.desc())
    )
    return {record[0].code: ListCost(*record) for record in db.execute(query)}


def previous_rows(db, batch, row):
    """Listas anteriores del mismo proveedor y código, ordenadas por fecha de lista."""
    return db.execute(
        select(SupplierPriceBatch, SupplierPriceRow)
        .join(SupplierPriceRow, SupplierPriceRow.batch_id == SupplierPriceBatch.id)
        .where(SupplierPriceBatch.supplier_id == batch.supplier_id, SupplierPriceBatch.list_date < batch.list_date,
               SupplierPriceRow.code == row.code, SupplierPriceRow.state == "candidate")
        .order_by(SupplierPriceBatch.list_date.desc(), SupplierPriceBatch.uploaded_at.desc(), SupplierPriceBatch.id)
        .limit(10)
    ).all()


def presentation_matches(db, *, code="", description="", query=""):
    candidates = select(RestockProduct).where(RestockProduct.source == SOURCE, available_product())
    if query:
        candidates = candidates.where(*matching(RestockProduct.search_text, query))
    else:
        factory = RestockProduct.manufacturer_code == code
        barcode = RestockProduct.barcode == code
        name = normalized(description)
        exact_name = RestockProduct.name_key == name
        name_in_description = and_(func.length(RestockProduct.name_key) >= 4,
                                   func.strpos(f" {name} ", literal(" ") + RestockProduct.name_key + " ") > 0)
        candidates = candidates.where(or_(factory, barcode, exact_name, name_in_description))
        candidates = candidates.order_by(case((factory, 0), (barcode, 1), (exact_name, 2), else_=3))
    return db.scalars(candidates.order_by(RestockProduct.name_key, RestockProduct.id).limit(21)).all()


def decimal_field(value, label, integers, places, *, default=None):
    raw = str(value).strip().replace(",", ".")
    if not raw and default is not None:
        return default
    fraction = rf"(?:\.[0-9]{{1,{places}}})?" if places else ""
    if not re.fullmatch(rf"[0-9]{{1,{integers}}}{fraction}", raw):
        raise ValueError(f"Revisá {label}. Usá hasta {integers} enteros y {places} decimales.")
    return Decimal(raw)


def vat_terms(values):
    vat_mode = values.get("vat_mode")
    vat_pct = decimal_field(values.get("vat_pct", ""), "el IVA", 3, 4, default=Decimal(0))
    vat_recoverable = values.get("vat_recoverable", "") == "1"
    if (vat_mode not in VAT_MODES or (vat_mode == "none" and (vat_pct or vat_recoverable))
            or (vat_mode != "none" and not 0 < vat_pct <= 100)):
        raise ValueError("Revisá el tratamiento, porcentaje y recuperabilidad del IVA.")
    return vat_mode, vat_pct, vat_recoverable


def _terms(values, product):
    zero = Decimal(0)
    conversion = decimal_field(values.get("conversion", ""), "el factor de conversión", 9, 6)
    if conversion <= 0:
        raise ValueError("Ingresá un factor mayor que cero.")
    discount = decimal_field(values.get("discount_pct", ""), "el descuento", 3, 4, default=zero)
    if discount >= 100:
        raise ValueError("El descuento debe ser menor que 100%.")
    vat_mode, vat_pct, vat_recoverable = vat_terms(values)
    freight = decimal_field(values.get("freight", ""), "el flete", 16, 2, default=zero)
    return dict(product_id=product.id, sale_unit=product.catalog_sale_unit, conversion=conversion,
                discount_pct=discount, vat_mode=vat_mode, vat_pct=vat_pct, vat_recoverable=vat_recoverable,
                freight=freight)


def lock_code(db, supplier_id, code):
    key = f"supplier-cost:{supplier_id}:{code}"
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


def ignored_codes(db, supplier_id, rows):
    return set(db.scalars(select(SupplierIgnoredCode.code).where(
        SupplierIgnoredCode.supplier_id == supplier_id, SupplierIgnoredCode.ignored,
        SupplierIgnoredCode.code.in_([row.code for row in rows if row.state == "candidate"]),
    )))


def set_ignored(db, batch, row, actor_id, ignored):
    lock_candidate_code(db, batch, row, allow_ignored=True)
    preference = db.get(SupplierIgnoredCode, (batch.supplier_id, row.code), populate_existing=True)
    if preference is None:
        if not ignored:
            return
        preference = SupplierIgnoredCode(supplier_id=batch.supplier_id, code=row.code)
        db.add(preference)
    if preference.ignored != ignored:
        preference.ignored = ignored
        preference.updated_by = actor_id
        preference.batch_id, preference.line_number = batch.id, row.line_number


def lock_candidate_code(db, batch, row, *, allow_ignored=False):
    if row.state != "candidate":
        raise ValueError("Solo podés vincular filas candidatas.")
    lock_code(db, batch.supplier_id, row.code)
    if not allow_ignored and ignored_codes(db, batch.supplier_id, [row]):
        raise Conflict("El código está ignorado. Volvé a incluirlo antes de editar la equivalencia.")
    supplier = db.get(Supplier, batch.supplier_id, with_for_update={"read": True}, populate_existing=True)
    if supplier is None or not supplier.active:
        raise Conflict("El proveedor está archivado.")


def approve_cost(db, batch, row, actor_id, values):
    lock_candidate_code(db, batch, row)
    selection = values.get("presentation", "").split(":")
    if len(selection) != 2:
        raise ValueError("Elegí una presentación de Dulce y Salado.")
    product = db.get(RestockProduct, positive_id(selection[0]), with_for_update=True, populate_existing=True)
    if not product or product.source != SOURCE or not product.available or product.catalog_sale_unit not in SALE_UNITS:
        raise ValueError("Elegí una presentación activa con unidad de venta sincronizada.")
    terms = _terms(values, product)

    latest = db.scalar(select(SupplierCostRevision).where(
        SupplierCostRevision.supplier_id == batch.supplier_id, SupplierCostRevision.code == row.code,
    ).order_by(SupplierCostRevision.valid_from.desc()).limit(1))
    if latest and latest.valid_from > batch.list_date:
        raise Conflict("Este código ya tiene una equivalencia de fecha posterior. Abrí esa lista o una más reciente.")

    same = latest and all(getattr(latest, key) == value for key, value in terms.items())
    if same:
        source = db.get(SupplierPriceRow, (latest.batch_id, latest.line_number))
        same = normalized(source.description) == normalized(row.description)
    linked = db.get(RestockProductSupplier, (product.id, batch.supplier_id))
    if same and linked:
        # La misma confirmación puede llegar después de que la asociación incremente la versión de la ficha.
        return

    if values.get("revision", "") != (str(latest.id) if latest else ""):
        raise Conflict("La equivalencia cambió mientras la revisabas. Volvé a abrir la fila.")
    require_version(product, selection[1])
    if latest and latest.valid_from == batch.list_date and not same:
        raise Conflict("Ya existe una equivalencia con esa fecha. Registrá el cambio en una lista posterior.")
    if not linked:
        add_supplier_products(db, batch.supplier_id, [product.id])
    if not same:
        db.add(SupplierCostRevision(supplier_id=batch.supplier_id, code=row.code, valid_from=batch.list_date,
                                    batch_id=batch.id, line_number=row.line_number, approved_by=actor_id, **terms))


def choose_cost_supplier(db, batch, row, revision_id, version):
    lock_candidate_code(db, batch, row)
    cost = costs_for_rows(db, batch, [row]).get(row.code)
    if cost is None or cost.revision.id != revision_id:
        raise Conflict("Volvé a abrir una lista vigente con una equivalencia utilizable.")
    db.refresh(cost.product, with_for_update=True)
    if not cost.usable(row, supplier_active=True):
        raise Conflict("Volvé a abrir una lista vigente con una equivalencia utilizable.")
    set_supplier_preference(db, batch.supplier_id, cost.product.id, {"preferred": "1", "version": version})
