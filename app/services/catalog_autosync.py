"""Sincronización periódica del catálogo de Dulce y Salado desde el worker.

Antes la copia local sólo se actualizaba con «Sincronizar catálogo». Si quedaba
vieja, Vencimientos, Faltantes y los pedidos no encontraban fichas nuevas o
renombradas. El worker repite la misma sincronización incremental (y la
completa semanal que ya decide `restock_catalog.synchronize`) cada cierto
tiempo. Un fallo conserva la copia anterior y se reintenta en la próxima vuelta.
"""
import logging
import os
from time import monotonic

from app.services import dys_catalog
from app.services.restock import Conflict
from app.services.restock_catalog import SyncFailed, synchronize

logger = logging.getLogger(__name__)

DEFAULT_MINUTES = 15
# Espera inicial para no competir con el arranque de la aplicación.
STARTUP_DELAY = 60


def interval_seconds():
    """Minutos entre lecturas según `DYS_CATALOG_SYNC_MINUTES`; 0 la apaga."""
    raw = os.getenv("DYS_CATALOG_SYNC_MINUTES", "").strip()
    if not raw:
        return DEFAULT_MINUTES * 60
    try:
        minutes = int(raw)
    except ValueError:
        logger.warning("DYS_CATALOG_SYNC_MINUTES inválido; se usan %s minutos", DEFAULT_MINUTES)
        return DEFAULT_MINUTES * 60
    return max(minutes, 0) * 60


def run_once(session_factory=None, fetch=None):
    """Una sincronización. Devuelve la cantidad de cambios o None si no corrió."""
    fetch = fetch if fetch is not None else dys_catalog.configured_fetch()
    if fetch is None:
        return None
    if session_factory is None:
        from app.core.database import SessionLocal as session_factory
    with session_factory() as db:
        try:
            changed = synchronize(db, fetch)
        except Conflict:
            # Otra sincronización (manual o de otro proceso) ya está en curso.
            db.rollback()
            return None
        except SyncFailed:
            # synchronize ya guardó el error visible en Faltantes → Productos.
            return None
    if changed:
        logger.info("Catálogo sincronizado automáticamente | cambios=%s", changed)
    return changed


class Scheduler:
    """Decide cuándo toca la próxima lectura dentro del bucle del worker."""

    def __init__(self, *, interval=None, clock=monotonic, runner=run_once):
        self.interval = interval_seconds() if interval is None else interval
        self.clock = clock
        self.runner = runner
        self.next_run = clock() + STARTUP_DELAY

    def __call__(self):
        if self.interval <= 0 or self.clock() < self.next_run:
            return False
        self.next_run = self.clock() + self.interval
        self.runner()
        # No cuenta como trabajo procesado: el worker puede esperar igual.
        return False
