"""Aprobaciones de envío, conciliación durable y reaprobar con otro lote."""
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.billing import utcnow
from app.models.restock import RestockProduct
from app.models.supplier_prices import SupplierPriceDecision, SupplierPriceOperation, SupplierPricePublication
from app.services import dys_prices
from app.services.dys_catalog import MAX_ID
from app.services.restock import Conflict

RESULTS = {
    "applied": "Aplicada",
    "unchanged": "Aplicada · El precio ya estaba vigente",
    "conflict": "Conflicto · La ficha cambió en DYS",
    "product_not_found": "Error · Ficha ausente en DYS",
    "product_inactive": "Error · Ficha inactiva en DYS",
    "invalid_row": "Error · Operación inválida",
    "duplicate_product": "Error · Ficha repetida en el lote",
    "operation_id_reused": "Error · Identificador de operación reutilizado",
}


@dataclass(frozen=True)
class Attempt:
    operation: SupplierPriceOperation
    publication: SupplierPricePublication
    result: dict | None

    @property
    def label(self):
        if self.result is not None:
            return RESULTS[self.result["status"]]
        if self.publication.finished_at:
            return "Error · Envío rechazado"
        if self.publication.sent_at:
            return "Enviada · Pendiente de conciliación"
        return "Aprobada · Lista para enviar"

    @property
    def can_correct(self):
        return self.publication.finished_at is not None and (
            self.result is None or self.result["status"] in dys_prices.REJECTED
        )


def external_id(value):
    if (not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 19
            or not 1 <= int(value) <= MAX_ID or str(int(value)) != value):
        raise ValueError("La ficha no tiene un identificador válido de DYS.")
    return int(value)


def _attempt(operation, publication):
    identifier = str(operation.operation_id)
    result = next((row for row in (publication.receipt or {}).get("results", ())
                   if row["operation_id"] == identifier), None)
    return Attempt(operation, publication, result)


def attempts(db, decision_ids, *, latest=False):
    operation = SupplierPriceOperation
    query = select(operation, SupplierPricePublication).join(SupplierPricePublication).where(
        operation.decision_id.in_(decision_ids),
    ).order_by(operation.decision_id, operation.id.desc())
    if latest:
        query = query.distinct(operation.decision_id)
    return [_attempt(row, publication) for row, publication in db.execute(query)]


def queue(db, rows, actor_id):
    """Guardar exactamente los valores que se aprobaron, en la misma transacción."""
    publication = SupplierPricePublication(id=uuid4(), approved_by=actor_id)
    db.add(publication)
    db.flush()
    for decision_id, operation_id, state, price in rows:
        db.add(SupplierPriceOperation(
            operation_id=operation_id, decision_id=decision_id, publication_id=publication.id,
            product_external_id=state.product_id, expected_price=state.price,
            expected_revision=state.revision, new_price=int(price),
        ))


def _correction_target(db, decision, after):
    previous = attempts(db, [decision.id], latest=True)
    if previous and (str(previous[0].operation.operation_id) != after or not previous[0].can_correct):
        raise Conflict("La publicación cambió. Revisá su historial.")
    if not previous and after:
        raise Conflict("La publicación cambió. Revisá su historial.")
    if db.scalar(select(SupplierPriceDecision.id).where(
        SupplierPriceDecision.product_id == decision.product_id, SupplierPriceDecision.list_date >= decision.list_date,
        SupplierPriceDecision.state == "approved", SupplierPriceDecision.id != decision.id,
    ).limit(1)):
        raise Conflict("Ya hay una aprobación más reciente para esta ficha. Revisá esa lista.")
    return external_id(decision.snapshot.get("external_id"))


def correction_state(db, decision, after):
    product_id = _correction_target(db, decision, after)
    return dys_prices.require_client().product(product_id)


def correct(db, decision, after, state, price, actor_id):
    # La ficha también se bloquea al hacer una aprobación original.
    db.get(RestockProduct, decision.product_id, with_for_update=True)
    if _correction_target(db, decision, after) != state.product_id:
        raise Conflict("La ficha de la propuesta cambió. Volvé a revisarla.")
    queue(db, [(decision.id, uuid4(), state, price)], actor_id)


def check_reviewed(state, expected, revision):
    if str(state.price) != expected or state.revision != revision:
        raise Conflict("DYS cambió el precio o la revisión de la ficha. Volvé a previsualizar antes de aprobar.")


def _payload(db, job_id):
    rows = db.scalars(select(SupplierPriceOperation).where(
        SupplierPriceOperation.publication_id == job_id,
    ).order_by(SupplierPriceOperation.id))
    return [{
        "operation_id": str(row.operation_id), "product_id": row.product_external_id,
        "expected_price_ars": row.expected_price, "expected_revision": row.expected_revision,
        "new_price_ars": row.new_price,
    } for row in rows]


def process_one():
    client = dys_prices.configured_client()
    if client is None:
        return False
    with SessionLocal.begin() as db:
        job = db.scalar(select(SupplierPricePublication).where(
            SupplierPricePublication.finished_at.is_(None), SupplierPricePublication.retry_at <= utcnow(),
        ).order_by(SupplierPricePublication.retry_at, SupplierPricePublication.id)
          .limit(1).with_for_update(skip_locked=True))
        if job is None:
            return False
        if job.sent_at is None:
            # Persistir el intento antes de cualquier HTTP. Tras un corte se consulta el mismo UUID.
            job.sent_at = utcnow()
            return True
        job.attempts += 1
        try:
            job.receipt = client.reconcile(str(job.id), _payload(db, job.id))
        except dys_prices.BatchIdReused as error:
            job.last_error = str(error)
            job.finished_at = utcnow()
        except dys_prices.DysPriceError as error:
            job.last_error = str(error)
            job.retry_at = utcnow() + timedelta(seconds=min(30 * 2 ** min(job.attempts - 1, 5), 900))
        else:
            job.last_error = None
            job.finished_at = utcnow()
    return True
