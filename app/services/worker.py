"""Ejecutor local de trabajo durable. Facturación solo de solicitudes confirmadas."""
import logging
from time import monotonic

from app.services import catalog_autosync, expiry_push, supplier_price_publication
from app.services.mp_inbox import MPInbox
from app.services.billing import BillingService

logger = logging.getLogger(__name__)


def worker(stop):
    inbox, billing = MPInbox(), BillingService()
    next_push = 0
    catalog = catalog_autosync.Scheduler()

    def push():
        nonlocal next_push
        if monotonic() >= next_push:
            next_push = monotonic() + 60
            expiry_push.process()

    while not stop.is_set():
        processed = False
        for name, operation in [
            ("mp", inbox.process_one), ("billing", billing.process_one_queued),
            ("dys_prices", supplier_price_publication.process_one), ("expiry_push", push),
            ("dys_catalog", catalog),
        ]:
            if stop.is_set():
                return
            try:
                processed = operation() or processed
            except Exception as error:
                logger.error("Error de procesamiento | módulo=%s | tipo=%s", name, type(error).__name__)
        if not processed:
            stop.wait(3)
