"""Estado público de la solicitud fiscal vinculada a una venta Mostral."""
from uuid import UUID

from sqlalchemy import select

from app.core.mostral_pos import PREFIX
from app.models.billing import BillingRequest
from app.services.mostral_pos_cash import PosCashError
from contracts.mostral_pos.v1.models import SaleInvoice


def invoice_request(db, sale_id, *, required=False):
    row = db.scalar(select(BillingRequest).where(BillingRequest.pos_sale_id == UUID(sale_id)))
    if row is None and required:
        raise PosCashError(404, "not_found", "La venta todavía no tiene una solicitud fiscal.")
    return row


def invoice_status(sale_id, total, row):
    pdf_path = None
    if row is not None and row.invoice_id is not None and row.state == "authorized":
        pdf_path = f"{PREFIX}/sales/{sale_id}/invoice/pdf"
    return SaleInvoice(sale_id=sale_id, total=total, state=row.state if row else "not_requested",
                       request_id=row.id if row else None, pdf_path=pdf_path, message=row.error if row else None)
