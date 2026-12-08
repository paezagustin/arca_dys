from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import require_admin
from app.core.database import get_db
from app.models.mostral_pos import PosCashRegister, PosCashShift, PosLateSale, PosOperator, PosStation
from app.services.listings import paginate
from app.services.mostral_pos_cash import PosCashError
from app.services.mostral_pos_catalog import (
    STATUS_LABELS, latest_publication, station_statuses, stations_needing_review,
)
from app.services.mostral_pos_report import read_report
from app.services.mostral_pos_sales import reconcile_late_sale
from app.web import templates
from contracts.mostral_pos.v1.models import SaleCommand

router = APIRouter(prefix="/caja-mostral", dependencies=[Depends(require_admin)])


@router.get("")
def list_shifts(request: Request, page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    statement = (select(PosCashShift, PosCashRegister.name)
                 .join(PosCashRegister, PosCashRegister.id == PosCashShift.cash_register_id)
                 .order_by(PosCashShift.opened_at.desc(), PosCashShift.id.desc()))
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
    return templates.TemplateResponse(request=request, name="mostral_shift.html", status_code=error.status if error else 200,
                                      context={"report": report, "register": register, "late": late, "sales": sales,
                                               "error": str(error) if error else None, "failed_sale": failed_sale,
                                               "note": note})


@router.get("/{shift_id}")
def shift_detail(request: Request, shift_id: UUID, page: Annotated[int, Query(ge=1)] = 1,
                 db: Session = Depends(get_db)):
    return _render_shift(request, db, shift_id, page)


@router.post("/{shift_id}/ventas-tardias/{sale_id}")
def resolve_sale(request: Request, shift_id: UUID, sale_id: UUID, note: Annotated[str, Form(max_length=200)],
                 page: Annotated[int, Query(ge=1)] = 1, db: Session = Depends(get_db)):
    try:
        reconcile_late_sale(db, shift_id, sale_id, request.state.user.id, note)
    except PosCashError as exc:
        db.rollback()
        return _render_shift(request, db, shift_id, page, exc, sale_id, note)
    return RedirectResponse(f"/caja-mostral/{shift_id}#ventas-tardias", status_code=303)
