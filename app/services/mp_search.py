"""Conciliación de avisos ausentes. Sólo descubre versiones y las entrega al inbox."""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core import config
from app.core.database import engine as default_engine
from app.models.billing import utcnow
from app.models.mp_event import MPSearchState
from app.services.mp import get_mp_gateway
from app.services.mp_inbox import MPInbox

INTERVAL = 600
# Una respuesta de MP puede omitir cobros recientes o no: releer siempre la última semana.
OVERLAP = timedelta(days=7)


def inactive_reason():
    if not config.MP_SEARCH_ENABLED:
        return "Desactivada en la instalación."
    if config.INTEGRATIONS_MODE != "production":
        return "En simulación no se consulta Mercado Pago."
    if not config.MP_ACCESS_TOKEN or not config.MP_COLLECTOR_ID:
        return "Falta configurar el acceso o la cuenta de Mercado Pago."
    return None


def run_once(engine=default_engine, gateway_factory=get_mp_gateway):
    if inactive_reason():
        return
    now = utcnow()
    end = now.replace(microsecond=now.microsecond // 1000 * 1000)
    inbox = MPInbox(engine)
    with Session(engine) as db:
        # Fijar el inicio incluso si se interrumpe la primera búsqueda.
        db.execute(insert(MPSearchState).values(id=1, initial_start=end - OVERLAP)
                   .on_conflict_do_nothing())
        db.commit()
        state = db.scalar(select(MPSearchState).where(MPSearchState.id == 1).with_for_update(skip_locked=True))
        if state is None or (state.cursor_at and state.cursor_at >= end):
            return
        start = max(state.initial_start, state.cursor_at - OVERLAP) if state.cursor_at else state.initial_start
        new = updated = 0
        try:
            for page in gateway_factory().search_pages(start, end):
                added, changed = inbox.receive_search_page(page)
                new += added
                updated += changed
        except Exception:
            state.result = "error"
            state.last_run_at = end
            state.new_count, state.updated_count = new, updated
            db.commit()
            raise
        state.cursor_at = state.last_run_at = end
        state.result = "ok"
        state.new_count, state.updated_count = new, updated
        db.commit()
