"""Punto de entrada para cron dentro del contenedor Linux de ARCA DYS."""
from concurrent.futures import Future
import signal
from threading import Thread
import sys

from app.services.supplier_price_download import (
    DownloadConfiguration, DownloadProblem, DownloadSettings, SUCCESS, fetch_csv, run_download,
)

DOWNLOAD_SECONDS = 20


def _deadline(signum, frame):
    raise DownloadProblem("download_error", "La descarga superó el tiempo máximo de espera.")


def fetch_with_deadline(settings, fetch=fetch_csv):
    if not hasattr(signal, "SIGALRM"):
        # Windows no ofrece ITIMER_REAL. El hilo sólo descarga, nunca escribe el lote.
        result = Future()

        def worker():
            try:
                result.set_result(fetch(settings))
            except Exception as exc:
                result.set_exception(exc)

        Thread(target=worker, daemon=True).start()
        try:
            return result.result(timeout=DOWNLOAD_SECONDS)
        except TimeoutError:
            _deadline(None, None)
    previous = signal.signal(signal.SIGALRM, _deadline)
    signal.setitimer(signal.ITIMER_REAL, DOWNLOAD_SECONDS)
    try:
        return fetch(settings)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def main():
    try:
        settings = DownloadSettings.from_env()
        if settings is None:
            return 0
        state = run_download(settings, fetch=fetch_with_deadline)
    except DownloadConfiguration as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:
        print("No se pudo registrar la descarga CSV. Revisá la base de datos y la revisión instalada.", file=sys.stderr)
        return 1
    if state not in (*SUCCESS, "busy"):
        print(f"Descarga CSV: {state}. Consultá Listas de proveedores → Descargas.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
