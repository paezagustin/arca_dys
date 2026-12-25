from datetime import timedelta

from sqlalchemy import select

from app.models.business import BusinessEntry
from app.services import metrics
from .common import Period, money


def sale(row):
    return dict(id=row.id, version=row.version, fecha=row.entry_date, total=money(row.amount),
                efectivo=money(row.cash_amount), mercado_pago=money(row.mp_amount), fiado=money(row.credit_amount))


def listing(db, ctx, args):
    start, end = args.dates()
    rows = db.scalars(select(BusinessEntry).where(BusinessEntry.active, BusinessEntry.kind == "sale",
        BusinessEntry.entry_date.between(start, end)).order_by(BusinessEntry.entry_date.desc()))
    sales = [sale(r) for r in rows]
    return dict(ventas=sales, total=len(sales))


def summary(db, ctx, args):
    start, end = args.dates(366)
    prior_end = start - timedelta(days=1)
    prior_start = prior_end - (end - start)
    row = metrics.period_metrics(db, start, end)
    prior = metrics.period_metrics(db, prior_start, prior_end)
    groups = db.execute(metrics.expense_groups(start, end, suppliers=True).limit(10))
    keys = dict(ventas="sale", egresos="expense", sueldos="salary", ganancia="result")
    return dict(desde=start, hasta=end,
        ventas=dict(total=money(row["sale"]), efectivo=money(row["sale_cash"]), mercado_pago=money(row["sale_mp"]),
                    fiado=money(row["sale_credit"]), dias=row["days"], promedio=money(row["average"])),
        egresos=dict(total=money(row["expense"]), blanco=money(row["expense_white"]), negro=money(row["expense_black"])),
        sueldos=dict(total=money(row["salary"]), por_empleado={k: money(v) for k, v in row["employees"].items()}),
        ganancia=money(row["result"]), cobros_mp=money(row["mp"]), facturado=money(row["invoices"]),
        proveedores=[dict(nombre=name, total=money(amount), cantidad=count) for name, amount, count in groups],
        anterior=dict(desde=prior_start, hasta=prior_end, **{k: money(prior[v]) for k, v in keys.items()}),
        variacion_pct={k: money(metrics.change(row[v], prior[v])["percent"]) for k, v in keys.items()})


OPERATIONS = {"resumen_negocio": (Period, summary), "listar_ventas_dia": (Period, listing)}
