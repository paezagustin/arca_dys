from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import require_admin
from app.core.database import engine, get_db
from app.models.billing import utcnow
from app.models.mostral_pos import PosBackup, PosBackupDownload
from app.models.business import BusinessEntry
from app.models.mostral_pos import PosCashClosure, PosCashRegister, PosCashShift, PosLateSale, PosOperator, PosStation
from app.services.listings import paginate, parse_filters
from app.services.mostral_pos_cash import PosCashError, close_lost_station
from app.services.mostral_pos_catalog import (
    STATUS_LABELS, latest_publication, station_statuses, stations_needing_review,
)
from app.services.mostral_pos_expenses import changes_after_close
from app.services.mostral_pos_history import GROUPS, KINDS, METHODS, HistoryFilters, read_history, read_operation
from app.services.mostral_pos_report import read_report
from app.services.mostral_pos_sales import reconcile_late_sale
from app.web import templates
from contracts.mostral_pos.v1.models import SaleCommand

router = APIRouter(prefix="/caja-mostral", dependencies=[Depends(require_admin)])
history_engine = engine.execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True)


def shifts_statement():
    return (select(PosCashShift, PosCashRegister.name)
            .join(PosCashRegister, PosCashRegister.id == PosCashShift.cash_register_id)
            .order_by(PosCashShift.opened_at.desc(), PosCashShift.id.desc()))


@router.get("")
def list_shifts(request: Request, page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    statement = shifts_statement()
    return templates.TemplateResponse(request=request, name="mostral_shifts.html",
                                      context={"shifts": paginate(db, statement, page, scalars=False),
                                               "stations_needing_review": stations_needing_review(db)})


@router.get("/puestos")
def list_station_statuses(request: Request, page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    publication = latest_publication(db)
    statement = station_statuses(publication.revision if publication else None).order_by(PosStation.name)
    return templates.TemplateResponse(request=request, name="mostral_stations.html", context={
        "publication": publication, "stations": paginate(db, statement, page, scalars=False),
        "status_labels": STATUS_LABELS,
    })


@router.get("/copias")
def list_backups(request: Request, page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    statement = (select(PosStation.name, PosBackup.id, PosBackup.received_at, PosBackup.size, PosBackup.version)
                 .select_from(PosStation).outerjoin(PosBackup, PosStation.id == PosBackup.station_id)
                 .order_by(PosStation.name, PosBackup.received_at.desc(), PosBackup.id))
    return templates.TemplateResponse(request=request, name="mostral_backups.html", context={
        "copies": paginate(db, statement, page, scalars=False), "now": utcnow(),
    })


@router.post("/copias/{backup_id}")
def download_backup(request: Request, backup_id: UUID, db: Session = Depends(get_db)):
    row = db.get(PosBackup, backup_id)
    if row is None:
        raise HTTPException(404, "Esa copia ya no está disponible.")
    content = row.content
    if sha256(content).hexdigest() != row.sha256:
        raise HTTPException(409, "La copia no pasó la verificación de integridad.")
    db.add(PosBackupDownload(admin_id=request.state.user.id, station_id=row.station_id,
                             backup_id=row.id, sha256=row.sha256))
    db.commit()
    return Response(content, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="operativa-{backup_id}.mostral"',
    })


@router.get("/ventas")
def sales_history(
    request: Request, desde: str | None = None, hasta: str | None = None,
    puesto: str = "", operador: str = "",
    por: Literal["day", "operator", "station", "method", "product", "category"] = "day",
    page: Annotated[int, Query(ge=1)] = 1, group_page: Annotated[int, Query(ge=1)] = 1,
    sync_page: Annotated[int, Query(ge=1)] = 1,
):
    try:
        dates = parse_filters(start=desde, end=hasta)
        filters = HistoryFilters(dates.start, dates.end, UUID(puesto) if puesto else None,
                                 UUID(operador) if operador else None)
    except ValueError:
        raise HTTPException(422, "Revisá las fechas, el puesto y el operador.") from None
    with Session(history_engine) as db:
        context = read_history(db, filters, por, page=page, group_page=group_page, sync_page=sync_page)
    return templates.TemplateResponse(request=request, name="mostral_sales_history.html", context={
        **context, "filters": filters, "group": por, "groups": GROUPS, "kinds": KINDS, "methods": METHODS,
    })


@router.get("/ventas/{operation_id}")
def sales_operation(request: Request, operation_id: UUID, correction_page: Annotated[int, Query(ge=1)] = 1):
    history_query = urlencode([(name, value) for name, value in request.query_params.multi_items()
                               if name != "correction_page"])
    with Session(history_engine) as db:
        detail = read_operation(db, operation_id, correction_page)
        if detail is None:
            raise HTTPException(404, "No encontramos esa operación confirmada.")
        return templates.TemplateResponse(request=request, name="mostral_sale_operation.html",
                                          context={**detail, "kinds": KINDS, "methods": METHODS,
                                                   "history_query": history_query})


def _render_shift(request, db, shift_id, page=1, error=None, failed_sale=None, note=""):
    try:
        report = read_report(db, shift_id)
    except PosCashError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    register = db.get(PosCashRegister, UUID(report.shift.cash_register_id))
    statement = (select(PosLateSale, PosStation.name, PosOperator.username)
                 .join(PosStation, PosStation.id == PosLateSale.station_id)
                 .join(PosOperator, PosOperator.id == PosLateSale.operator_id)
                 .where(PosLateSale.shift_id == shift_id)
                 .order_by(PosLateSale.resolved_at.is_not(None), PosLateSale.received_at.desc(), PosLateSale.id))
    late = paginate(db, statement, page, scalars=False)
    sales = {row.id: SaleCommand.model_validate(row.snapshot, strict=False) for row, _, _ in late.items}
    # MOST-37: el turno cerrado lleva a Ventas del día de su fecha comercial, nueva o ya registrada.
    daily_sale = db.scalar(select(BusinessEntry.id).where(
        BusinessEntry.kind == "sale", BusinessEntry.active.is_(True),
        BusinessEntry.entry_date == report.shift.business_date)) if report.closed_at else None
    return templates.TemplateResponse(request=request, name="mostral_shift.html", status_code=error.status if error else 200,
                                      context={"report": report, "methods": METHODS, "kinds": KINDS, "register": register, "late": late, "sales": sales,
                                               "error": str(error) if error else None, "failed_sale": failed_sale,
                                               "note": note, "daily_sale": daily_sale,
                                               "closure": db.get(PosCashClosure, shift_id),
                                               "payment_changes": changes_after_close(db, db.get(PosCashShift, shift_id))})


@router.get("/{shift_id}")
def shift_detail(request: Request, shift_id: UUID, page: Annotated[int, Query(ge=1)] = 1,
                 db: Session = Depends(get_db)):
    return _render_shift(request, db, shift_id, page)


@router.post("/{shift_id}/cierre-excepcional")
def exceptional_close(
    request: Request, shift_id: UUID, station_id: Annotated[UUID, Form()],
    last_known_seq: Annotated[int, Form(ge=0, le=2147483647)],
    counted_cash: Annotated[str, Form(pattern=r"^[0-9]{1,16}$")],
    reason: Annotated[str, Form(max_length=200)], confirm: Annotated[str, Form()] = "",
    db: Session = Depends(get_db),
):
    try:
        close_lost_station(db, shift_id, station_id, request.state.user.id, last_known_seq,
                           int(counted_cash), reason, confirm)
    except PosCashError as exc:
        db.rollback()
        return _render_shift(request, db, shift_id, error=exc)
    return RedirectResponse(f"/caja-mostral/{shift_id}", status_code=303)


@router.post("/{shift_id}/ventas-tardias/{sale_id}")
def resolve_sale(request: Request, shift_id: UUID, sale_id: UUID, note: Annotated[str, Form(max_length=200)],
                 page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    try:
        reconcile_late_sale(db, shift_id, sale_id, request.state.user.id, note)
    except PosCashError as exc:
        db.rollback()
        return _render_shift(request, db, shift_id, page, exc, sale_id, note)
    return RedirectResponse(f"/caja-mostral/{shift_id}#ventas-tardias", status_code=303)
