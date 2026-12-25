from uuid import uuid4
from urllib.parse import urlencode
from fastapi import APIRouter, Request, Depends, Query, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from app.core.database import get_db
from app.models.mostral_pos import PosOperation, PosStation
from app.models.business import BusinessEntry, Supplier
from app.services.business import KINDS, EXPENSE_TYPES, PAYMENT_METHODS as METHODS, snapshot, save_entry, save_supplier, record_date, delete_entry
from app.services.day_closing import approved_mp_total, credit_day, mostral_day, suggested_cash, suggested_credit
from app.services.listings import paginate, parse_filters, business_today
from app.services.money import require_grouped_pesos, require_whole_pesos, whole_pesos
from app.web import exact_money, money, templates

router = APIRouter(prefix="/business", tags=["Gestión"])


def month_to_today():
    today = business_today()
    return today.replace(day=1), today


@router.get("")
def entries(request: Request, kind: str = "all", fecha_desde: str = "", fecha_hasta: str = "",
            supplier_id: str = "",
            page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    start, end = fecha_desde, fecha_hasta
    if not any(key in request.query_params for key in ("kind", "supplier_id", "fecha_desde", "fecha_hasta")):
        start, end = month_to_today()
    try:
        filters = parse_filters("todo", start, end, default_today=False)
        if kind not in {"all", *KINDS}:
            raise ValueError("Elegí filtros válidos")
        if supplier_id not in {"", "none"}:
            if not supplier_id.isdecimal() or len(supplier_id) > 10 or db.get(Supplier, int(supplier_id)) is None:
                raise ValueError("Elegí un proveedor válido")
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    query = select(BusinessEntry).where(BusinessEntry.active.is_(True))
    if kind != "all":
        query = query.where(BusinessEntry.kind == kind)
    if supplier_id:
        query = query.where(BusinessEntry.kind == "expense")
        query = query.where(BusinessEntry.supplier_id.is_(None) if supplier_id == "none"
                            else BusinessEntry.supplier_id == int(supplier_id))
    if filters.start:
        query = query.where(BusinessEntry.entry_date >= filters.start)
    if filters.end:
        query = query.where(BusinessEntry.entry_date <= filters.end)
    grouped = query.order_by(None).subquery()
    totals = dict(db.execute(select(grouped.c.kind, func.sum(grouped.c.amount)).group_by(grouped.c.kind)).all())
    result = paginate(db, query.order_by(BusinessEntry.entry_date.desc(), BusinessEntry.id.desc()), page)
    ids = {row.supplier_id for row in result.items if row.supplier_id}
    suppliers = {s.id: s.name for s in db.scalars(select(Supplier).where(Supplier.id.in_(ids)))} if ids else {}
    ops = [row.pos_operation_id for row in result.items if row.pos_operation_id]
    stations = dict(db.execute(select(PosOperation.id, PosStation.name).join(
        PosStation, PosOperation.station_id == PosStation.id).where(PosOperation.id.in_(ops))).all()) if ops else {}
    return templates.TemplateResponse(request=request, name="business.html", context={
        "stations": stations, "methods": METHODS, "entries": result, "filters": filters,
        "kind": kind, "kinds": KINDS, "expense_types": EXPENSE_TYPES, "suppliers": suppliers, "totals": totals,
        "supplier_id": supplier_id, "supplier_options": list(db.scalars(select(Supplier).order_by(Supplier.name_key, Supplier.id)))})


def entry_form(request, db, row=None, values=None, error=None):
    kind = row.kind if row else (values or {}).get("kind", request.query_params.get("kind", "sale"))
    if kind not in KINDS:
        raise HTTPException(422, "Elegí ventas del día o egresos")
    data = values if values is not None else (dict(snapshot(row), entry_key=row.entry_key) if row else {
        "kind": kind, "entry_date": requested_date(request), "entry_key": str(uuid4())})
    if row and row.pos_operation_id:
        data.setdefault("receipt_number", row.receipt_number)
    data["kind"] = kind
    if row and values is None and row.cash_amount is not None:
        data["cash_amount"] = whole_pesos(row.cash_amount)
    if kind == "sale" and values is not None:
        # Un total enviado por el navegador no participa ni del guardado ni del error.
        data.pop("amount", None)
    mostral = credit = None
    if kind == "sale":
        try:
            day = record_date(data.get("entry_date"))
            mostral = mostral_day(db, day)
            credit = credit_day(db, day, mostral)
        except ValueError:
            mostral = credit = None
    if not row and values is None and kind == "sale":
        suggested_mp = approved_mp_total(db, record_date(data["entry_date"]))
        cash = suggested_cash(mostral)
        debt = suggested_credit(credit)
        data.update(credit_amount="" if debt is None else whole_pesos(debt), cash_amount="" if cash is None else whole_pesos(cash),
                    mp_amount=whole_pesos(suggested_mp) if suggested_mp else "")
    selected = db.get(Supplier, int(data["supplier_id"])) if str(data.get("supplier_id", "")).isdigit() else None
    return templates.TemplateResponse(request=request, name="business_entry.html", context={"row": row,
        "methods": METHODS, "values": data, "selected_supplier": selected, "expense_types": EXPENSE_TYPES,
        "mostral": mostral, "electronic_detail": electronic_detail(mostral), "credit_lines": credit_lines(credit), "error": error}, status_code=422 if error else 200)

def requested_date(request):
    """Caja Mostral abre el alta con la fecha comercial del turno cerrado."""
    try:
        return record_date(request.query_params["entry_date"]).isoformat()
    except (KeyError, ValueError):
        return business_today().isoformat()


def electronic_detail(summary):
    if not summary or not summary.electronic:
        return ""

    def currency(amount):
        return exact_money(amount) if amount % 1 else money(amount)

    parts = " · ".join(f"{label} {currency(amount)}" for label, amount in summary.electronic)
    total = sum(amount for _, amount in summary.electronic)
    return f"{parts} (total {currency(total)})"


def credit_lines(credit):
    """Explica qué fiado suma a la venta del día y qué cobros no se cuentan otra vez."""
    if not credit:
        return []
    lines = [f"Fiado del día {money(credit.total)}: Mostral {money(credit.mostral)} y "
             f"cargado en Fiados {money(credit.web)}. Cuenta como venta del día."]
    if credit.mp_collections:
        lines.append(f"Cobros de fiado por Mercado Pago {money(credit.mp_collections)}: ya descontados, "
                     "porque esa venta se contó al fiarla.")
    if credit.other_collections:
        lines.append(f"Otros cobros de fiado {money(credit.other_collections)}: si alguno entró por Mercado Pago, "
                     "restalo de ese monto para no contarlo dos veces.")
    return lines


def mostral_payload(summary):
    cash = suggested_cash(summary)
    return {"electronic_detail": electronic_detail(summary),
            "closed_shifts": summary.closed_shifts, "open_shifts": summary.open_shifts,
            "cash": "" if cash is None else str(whole_pesos(cash)), "net_cash": str(whole_pesos(summary.cash)),
            "cash_sales": str(whole_pesos(summary.cash_sales)), "cash_refunds": str(whole_pesos(summary.cash_refunds)),
            "new_debt": str(whole_pesos(summary.new_debt)), "counted_cash": str(whole_pesos(summary.counted_cash))}


@router.get("/sales/suggestion")
def sale_suggestion(date: str, db: Session = Depends(get_db)):
    try:
        day = record_date(date)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return daily_suggestion(db, day)


def daily_suggestion(db, day):
    total = approved_mp_total(db, day)
    summary = mostral_day(db, day)
    credit = credit_day(db, day, summary)
    debt = suggested_credit(credit)
    return {"total": str(whole_pesos(total)) if total else "", "mostral": mostral_payload(summary),
            "credit": "" if debt is None else str(whole_pesos(debt)), "credit_lines": credit_lines(credit)}


@router.get("/sales/mp-total")
def mp_total(date: str, db: Session = Depends(get_db)):
    try:
        total = approved_mp_total(db, record_date(date))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"total": str(whole_pesos(total)) if total else ""}


@router.get("/entries/new")
def new_entry(request: Request, db: Session = Depends(get_db)):
    return entry_form(request, db)


@router.get("/entries/{entry_id}")
def edit_entry(entry_id: int, request: Request, db: Session = Depends(get_db)):
    row = db.get(BusinessEntry, entry_id)
    if row is None or not row.active:
        raise HTTPException(404, "Registro no encontrado")
    return entry_form(request, db, row)


async def store_entry(request, db, entry_id=None):
    values = dict(await request.form())
    try:
        fields = ("cash_amount", "mp_amount") if values.get("kind") == "sale" else ("amount",)
        for field in fields:
            if str(values.get(field, "")).strip():
                # El efectivo se escribe con puntos de miles; el resto usa campos numéricos.
                parse = require_grouped_pesos if field == "cash_amount" else require_whole_pesos
                values[field] = parse(values[field])
        row = save_entry(db, values, request.state.user.username, entry_id)
    except (ValueError, IntegrityError) as error:
        db.rollback()
        message = str(error) if isinstance(error, ValueError) else "Ya existe una venta para esa fecha o este formulario fue guardado. Revisá el listado antes de repetirlo."
        return entry_form(request, db, db.get(BusinessEntry, entry_id) if entry_id else None, values, message)
    query = {"stored": row.id}
    start, end = month_to_today()
    if not start <= row.entry_date <= end:
        day = row.entry_date.isoformat()
        query.update(fecha_desde=day, fecha_hasta=day)
    return RedirectResponse("/business?" + urlencode(query), status_code=303)


@router.post("/entries/new")
async def create_entry(request: Request, db: Session = Depends(get_db)):
    return await store_entry(request, db)


@router.post("/entries/{entry_id}")
async def update_entry(entry_id: int, request: Request, db: Session = Depends(get_db)):
    return await store_entry(request, db, entry_id)


@router.post("/entries/{entry_id}/delete")
async def remove_entry(entry_id: int, request: Request, db: Session = Depends(get_db)):
    values = await request.form()
    try:
        delete_entry(db, entry_id, values.get("version"))
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        db.rollback()
        return entry_form(request, db, db.get(BusinessEntry, entry_id), error=str(error))
    kept = {"kind", "fecha_desde", "fecha_hasta", "supplier_id", "page"}
    query = [(key, value) for key, value in request.query_params.multi_items() if key in kept]
    return RedirectResponse("/business?" + urlencode(query + [("deleted", "1")]), status_code=303)


@router.get("/suppliers/search")
def search_suppliers(q: str = Query("", max_length=150), db: Session = Depends(get_db)):
    query = select(Supplier.id, Supplier.name).where(Supplier.active.is_(True))
    if q.strip():
        query = query.where(Supplier.name_key.contains(" ".join(q.casefold().split()), autoescape=True))
    return [{"id": row.id, "name": row.name} for row in db.execute(query.order_by(Supplier.name_key, Supplier.id).limit(20))]


@router.get("/suppliers")
def suppliers(request: Request, q: str = Query("", max_length=150), page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    query = select(Supplier)
    if q.strip():
        query = query.where(Supplier.name_key.contains(" ".join(q.casefold().split()), autoescape=True))
    rows = paginate(db, query.order_by(Supplier.active.desc(), Supplier.name_key, Supplier.id), page)
    return templates.TemplateResponse(request=request, name="suppliers.html", context={"suppliers": rows, "q": q})


def supplier_form(request, db, row=None, values=None, error=None):
    return templates.TemplateResponse(request=request, name="supplier.html", context={"row": row,
        "values": values if values is not None else (snapshot(row) if row else {"active": "1"}),
        "error": error}, status_code=422 if error else 200)



@router.get("/suppliers/new")
def new_supplier(request: Request, db: Session = Depends(get_db)):
    return supplier_form(request, db)


@router.get("/suppliers/{supplier_id}")
def edit_supplier(supplier_id: int, request: Request, db: Session = Depends(get_db)):
    row = db.get(Supplier, supplier_id)
    if row is None:
        raise HTTPException(404, "Proveedor no encontrado")
    return supplier_form(request, db, row)


async def store_supplier(request, db, supplier_id=None):
    values = dict(await request.form())
    try:
        row = save_supplier(db, values, request.state.user.username, supplier_id)
    except (ValueError, IntegrityError) as error:
        db.rollback()
        return supplier_form(request, db, db.get(Supplier, supplier_id) if supplier_id else None, values,
            str(error) if isinstance(error, ValueError) else "Ya existe ese nombre de proveedor. Seleccionalo desde el listado.")
    return RedirectResponse(f"/business/suppliers?stored={row.id}", status_code=303)


@router.post("/suppliers/new")
async def create_supplier(request: Request, db: Session = Depends(get_db)):
    return await store_supplier(request, db)


@router.post("/suppliers/{supplier_id}")
async def update_supplier(supplier_id: int, request: Request, db: Session = Depends(get_db)):
    return await store_supplier(request, db, supplier_id)


@router.post("/suppliers/{supplier_id}/delete")
async def delete_supplier(supplier_id: int, request: Request, db: Session = Depends(get_db)):
    from app.services.business import check_version
    values = dict(await request.form())
    row = db.scalar(select(Supplier).where(Supplier.id == supplier_id).with_for_update())
    if row is None:
        raise HTTPException(404, "Proveedor no encontrado")
    try:
        check_version(row, values.get("version"))
        linked = db.scalar(select(BusinessEntry.id).where(BusinessEntry.supplier_id == supplier_id).limit(1))
        if linked:
            raise ValueError("Este proveedor tiene egresos registrados. Podés editarlo o marcarlo como inactivo.")
        db.delete(row)
        db.commit()
    except (ValueError, IntegrityError) as error:
        db.rollback()
        return supplier_form(request, db, db.get(Supplier, supplier_id), error=str(error) if isinstance(error, ValueError)
            else "El proveedor tiene registros vinculados y no se puede eliminar. Podés marcarlo como inactivo.")
    return RedirectResponse("/business/suppliers?deleted=1", status_code=303)
