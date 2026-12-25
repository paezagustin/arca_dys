"""Solo datos confirmados de Mostral. La sesión usa el motor de historial web."""
from typing import Literal

from pydantic import Field

from app.api.mostral_pos_web import shifts_statement
from app.models.mostral_pos import PosStation
from app.services import mostral_pos_catalog as catalog, mostral_pos_history as history, mostral_pos_report
from app.services.listings import paginate
from app.services.mostral_pos_cash import PosCashError
from contracts.mostral_pos.v1.models import CashTotals
from .common import Input, Page, Period, Uuid, money, pages

GROUPS = dict(dia="day", operador="operator", puesto="station", medio="method", producto="product", rubro="category")
AMOUNTS = {*CashTotals.model_fields, "amount", "gross", "net", "collections"}


class Sales(Period, Page):
    agrupar: Literal[*GROUPS] = "dia"
    puesto_id: Uuid = None
    operador_id: Uuid = None
    pagina_grupos: int = Field(default=1, ge=1)


class Operation(Input):
    operacion_id: Uuid


class Shift(Input):
    turno_id: Uuid


def fields(row):
    return {key: money(value) if key in AMOUNTS else value
            for key, value in row._mapping.items() if key != "snapshot"}


def report(page):
    return dict(**pages(page), filas=[fields(row) for row in page.items])


def sales(db, ctx, args):
    filters = history.HistoryFilters(*args.dates(today_only=True), args.puesto_id, args.operador_id)
    data = history.read_history(db, filters, GROUPS[args.agrupar], page=args.pagina,
                                group_page=args.pagina_grupos, sync_page=args.pagina)
    return dict(totales=fields(data["totals"]), grupos=report(data["breakdown"]),
                operaciones=report(data["operations"]), sin_sincronizar=report(data["synchronization"]),
                puestos=[dict(puesto_id=i, nombre=name) for i, name in data["stations"]],
                operadores=[dict(operador_id=i, nombre=name) for i, name in data["operators"]])


def operation(db, ctx, args):
    data = history.read_operation(db, args.operacion_id, 1)
    if not data:
        raise LookupError("No encontramos esa operación confirmada.")
    result = dict(operacion=fields(data["operation"]))
    if "corrections" in data:
        result["correcciones"] = report(data["corrections"])
    if "movement" in data:
        result["motivo"] = data["movement"].reason
    for key, label in (("sale", "venta"), ("collection", "cobro"), ("original", "original")):
        if key in data:
            item = data[key]
            result[label] = dict(pagos=[dict(medio=p.method, importe=money(p.amount)) for p in item.payments],
                                 renglones=[line.model_dump(mode="json") for line in getattr(item, "lines", [])])
    if "correction" in data:
        result["correccion"] = data["correction"].model_dump(mode="json", exclude={"correction"})
    return result


def shifts(db, ctx, args):
    page = paginate(db, shifts_statement(), args.pagina, scalars=False)
    return dict(**pages(page), turnos=[dict(turno_id=r.id, caja=name, fecha=r.business_date, apertura=r.opened_at,
                cierre=r.closed_at, inicial=money(r.opening_cash), contado=money(r.counted_cash)) for r, name in page.items])


def shift(db, ctx, args):
    try:
        data = mostral_pos_report.read_report(db, args.turno_id, readonly_snapshot=True)
    except PosCashError as error:
        raise LookupError(str(error)) from None
    return data.model_dump(mode="json")


def stations(db, ctx, args):
    publication = catalog.latest_publication(db)
    query = catalog.station_statuses(publication.revision if publication else None)
    rows = db.execute(query.add_columns(PosStation.id).order_by(PosStation.name))
    return dict(puestos=[dict(puesto_id=i, nombre=name, estado=catalog.STATUS_LABELS[status],
                              observado=record.observed_at if record else None,
                              ventas_pendientes=record.pending_sales if record else None,
                              etiquetas_pendientes=record.pending_labels if record else None)
                         for name, record, status, i in rows])


OPERATIONS = {
    "ventas_mostral": (Sales, sales), "ver_operacion_mostral": (Operation, operation),
    "listar_turnos_caja": (Page, shifts), "ver_turno_caja": (Shift, shift), "estado_puestos": (Input, stations),
}
