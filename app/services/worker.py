"""Una sola ejecución simultánea por tarea. El monitor nunca reinicia procesos."""
from datetime import datetime
import logging
from threading import Event, Lock, Thread
from time import monotonic
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)
LOCAL_ZONE = ZoneInfo("America/Argentina/Buenos_Aires")
MAX_STALL = 300


def operations():
    from app.services import catalog_autosync, expiry_push, mp_search, supplier_price_publication
    from app.services.mp_inbox import MPInbox
    from app.services.billing import BillingService

    # Cero indica una cola que se drena de a un elemento por vuelta.
    return {
        "mp": (MPInbox().process_one, 0),
        "billing": (BillingService().process_one_queued, 0),
        "dys_prices": (supplier_price_publication.process_one, 0),
        "expiry_push": (expiry_push.process, 60),
        "dys_catalog": (catalog_autosync.Scheduler(), 0),
        "mp_search": (mp_search.run_once, mp_search.INTERVAL),
    }


class Workers:
    def __init__(self, tasks=None, clock=monotonic):
        self.tasks = operations() if tasks is None else tasks
        self.clock = clock
        self.stop = Event()
        self.lock = Lock()
        self.progress = {name: (clock(), None) for name in self.tasks}
        self.threads = {name: Thread(target=self._run, args=(name, operation, interval),
                                     name="worker-" + name, daemon=True)
                        for name, (operation, interval) in self.tasks.items()}

    def start(self):
        for thread in self.threads.values():
            thread.start()

    def _run(self, name, operation, interval):
        if name == "mp_search" and self.stop.wait(60):
            return
        while not self.stop.is_set():
            delay = interval or 3
            try:
                processed = operation()
            except Exception as error:
                logger.error("Error de procesamiento | módulo=%s | tipo=%s", name, type(error).__name__)
            else:
                with self.lock:
                    self.progress[name] = (self.clock(), datetime.now(LOCAL_ZONE).isoformat(timespec="seconds"))
                if processed and not interval:
                    delay = 0
            self.stop.wait(delay)

    def status(self):
        tasks = {}
        with self.lock:
            for name, (tick, timestamp) in self.progress.items():
                overdue = self.clock() - tick > self.tasks[name][1] + MAX_STALL
                tasks[name] = {"last_progress": timestamp, "ok": self.threads[name].is_alive() and not overdue}
        healthy = all(item["ok"] for item in tasks.values())
        return {"status": "ok" if healthy else "stalled", "tasks": tasks}

    def close(self):
        self.stop.set()
        # Consulta, último número y emisión pueden requerir autenticación propia.
        # No abandonar una operación fiscal activa al apagar normalmente.
        if "billing" in self.threads:
            self.threads["billing"].join(timeout=310)
        deadline = monotonic() + 5
        for name, thread in self.threads.items():
            thread.join(timeout=max(0, deadline - monotonic()))
            if thread.is_alive():
                logger.warning("Tarea aún activa al apagar | módulo=%s", name)
