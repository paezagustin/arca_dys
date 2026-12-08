"""Reportes de catálogo de Mostral y comparación con publicaciones confirmadas."""
from datetime import timedelta

from sqlalchemy import DateTime, case, func, select
from sqlalchemy.dialects.postgresql import insert

from app.models.billing import utcnow
from app.models.mostral_pos import PosCatalogStatus, PosStation
from app.models.supplier_prices import SupplierPricePublication
from app.services.mostral_pos_cash import PosCashError
from contracts.mostral_pos.v1.models import CatalogStatusReceipt

REPORT_TTL = timedelta(minutes=15)
MAX_CLOCK_AHEAD = timedelta(minutes=2)

STATUS_LABELS = {
    "expired": "Credencial vencida",
    "unknown": "Sin confirmación",
    "stale": "Sin reporte reciente",
    "unpublished": "Sin publicación de referencia",
    "mismatch": "Revisión distinta",
    "current": "Al día",
}


def read_catalog_status(db, station_id):
    row = db.get(PosCatalogStatus, station_id)
    if row is None:
        return None
    return CatalogStatusReceipt(report_seq=row.report_seq, received_at=row.received_at)


def record_catalog_status(db, station_id, report):
    now = utcnow()
    if report.observed_at > now + MAX_CLOCK_AHEAD:
        raise PosCashError(422, "invalid_request", "La fecha del reporte está adelantada. Revisá el reloj del puesto.")

    fields = report.model_dump()
    statement = insert(PosCatalogStatus).values(station_id=station_id, received_at=now, **fields)
    db.execute(statement.on_conflict_do_update(
        index_elements=[PosCatalogStatus.station_id],
        set_={key: statement.excluded[key] for key in (*fields, "received_at")},
        where=PosCatalogStatus.report_seq < statement.excluded.report_seq,
    ))
    row = db.get(PosCatalogStatus, station_id)
    if row.report_seq == report.report_seq and any(getattr(row, key) != value for key, value in fields.items()):
        raise PosCashError(409, "report_seq_conflict", "Ese número de reporte ya se recibió con otros datos.")
    result = CatalogStatusReceipt(report_seq=row.report_seq, received_at=row.received_at)
    db.commit()
    return result


def latest_publication(db):
    # DYS serializa sus publicaciones. La conciliación local de un lote viejo puede llegar después.
    receipt = SupplierPricePublication.receipt
    revision = receipt["catalog_revision"].as_string().label("revision")
    recorded_at = receipt["recorded_at"].as_string().cast(DateTime(timezone=True)).label("recorded_at")
    return db.execute(select(revision, recorded_at).where(
        SupplierPricePublication.finished_at.is_not(None), revision.is_not(None),
    ).order_by(recorded_at.desc(), SupplierPricePublication.id.desc()).limit(1)).one_or_none()


def station_statuses(revision):
    report = PosCatalogStatus
    now = utcnow()
    cutoff = now - REPORT_TTL
    status = case(
        (PosStation.expires_at <= now, "expired"),
        (report.station_id.is_(None), "unknown"),
        ((report.observed_at <= cutoff) | (report.received_at <= cutoff), "stale"),
        (report.catalog_revision.is_(None), "unknown"),
        (report.catalog_revision == revision, "current") if revision else (True, "unpublished"),
        else_="mismatch",
    ).label("status")
    return (select(PosStation.name, report, status).select_from(PosStation).outerjoin(report)
            .where(PosStation.revoked_at.is_(None)))


def stations_needing_review(db):
    publication = latest_publication(db)
    stations = station_statuses(publication.revision if publication else None).subquery()
    return db.scalar(select(func.count()).select_from(stations).where(stations.c.status != "current"))
