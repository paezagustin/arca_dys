"""Consultas locales. La proyección de cobros excluye los datos del pagador."""
from typing import Literal

from sqlalchemy import func, select

from app.models.billing import BillingRequest
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.services import listings
from app.services.billing import UNCERTAIN_STATES
from .common import Page, Period, money, pages


class Invoices(Period, Page):
    pass


class Payments(Invoices):
    facturado: Literal["no", "si", "todo"] = "todo"


def payments(db, ctx, args):
    start, end = args.dates(today_only=True)
    query = listings.payment_statement(listings.parse_filters(args.facturado, start, end)).with_only_columns(
        Payment.id, Payment.id_payment_mp, Payment.date_approved, Payment.mont, Payment.registered_arca)
    count, total = listings.payment_totals(db, query)
    page = listings.paginate(db, query, args.pagina, scalars=False)
    return dict(**pages(page), cantidad=count, importe_total=money(total),
                cobros=[dict(id=r.id, pago_mp=r.id_payment_mp, fecha=r.date_approved.date(),
                             importe=money(r.mont), facturado=r.registered_arca) for r in page.items])


def invoices(db, ctx, args):
    start, end = args.dates(today_only=True)
    req = BillingRequest
    query = (select(Invoice.invoice_number, Invoice.invoice_date, Invoice.total_amount, Invoice.status,
                    req.voucher_type, req.point, req.voucher_number)
             .outerjoin(req, req.invoice_id == Invoice.id).where(Invoice.invoice_date.between(start, end))
             .order_by(Invoice.invoice_date.desc(), Invoice.id.desc()))
    page = listings.paginate(db, query, args.pagina, scalars=False)
    unresolved = db.scalar(select(func.count()).select_from(req).where(
        req.invoice_date.between(start, end), req.state.in_([*UNCERTAIN_STATES, "queued", "prepared"])))
    return dict(**pages(page), solicitudes_sin_resolver=unresolved, facturas=[
        dict(tipo=r.voucher_type, punto=r.point, numero=r.voucher_number or r.invoice_number, fecha=r.invoice_date,
             importe=money(r.total_amount), estado=r.status) for r in page.items])


OPERATIONS = {"listar_cobros_mp": (Payments, payments), "listar_facturas": (Invoices, invoices)}
