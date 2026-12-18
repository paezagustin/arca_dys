"""Descarga explícita de Be Natural para el cron de ARCA DYS."""
import os
import sys
from urllib.parse import urljoin, urlsplit

import requests
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.business import Supplier
from app.models.supplier_prices import SupplierPriceBatch
from app.services.listings import business_today
from app.services.supplier_costs import is_be_natural
from app.services.supplier_price_download import (
    DownloadConfiguration, DownloadProblem, DownloadSettings, SUCCESS, read_csv_body, run_download,
)
from app.services.supplier_prices import record_price_list
from scripts.download_supplier_price_csv import fetch_with_deadline
from scripts.suppliers.be_natural import convert

URL = ("https://docs.google.com/spreadsheets/d/e/"
       "2PACX-1vR6yE4bYOP1vn5BQ5oTH4rH3mOC46NzYddsimGWUwojbt2LQRdqt_OWocIyCy5PMMTHvWdlFbbVhr3_/"
       "pub?gid=1393422853&single=true&output=csv")


def identifier(name):
    value = os.getenv(name, "").strip()
    return int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 and int(value) <= 2147483647 else 0


def settings():
    supplier_id = identifier("BE_NATURAL_SUPPLIER_ID")
    if not os.getenv("BE_NATURAL_SUPPLIER_ID", "").strip():
        with SessionLocal() as db:
            ids = [s.id for s in db.scalars(select(Supplier).where(Supplier.active)) if is_be_natural(s)]
        if len(ids) != 1:
            raise DownloadConfiguration("Se requiere un único proveedor activo Be Natural.")
        supplier_id = ids[0]
    elif not supplier_id:
        raise DownloadConfiguration("Revisá BE_NATURAL_SUPPLIER_ID.")
    return DownloadSettings(supplier_id, identifier("SUPPLIER_CSV_USER_ID"),
                            os.getenv("BE_NATURAL_SHEET_URL", "").strip() or URL)


def download(config):
    url = config.url
    headers = {"Accept": "text/csv", "Accept-Encoding": "identity"}
    try:
        with requests.Session() as client:
            client.trust_env = False
            for _ in range(6):
                request = client.prepare_request(requests.Request("GET", url, headers=headers))
                target = urlsplit(request.url)
                if (target.scheme != "https" or target.username is not None or target.port not in (None, 443)
                        or not (target.hostname or "").endswith((".google.com", ".googleusercontent.com"))):
                    raise DownloadProblem("download_error", "Destino de Google no permitido.")
                with client.get_adapter(request.url).send(request, stream=True, timeout=(3, 5)) as response:
                    if response.is_redirect:
                        url = urljoin(request.url, response.headers["Location"])
                        continue
                    content = read_csv_body(response)
                    if content is None:
                        raise DownloadProblem("format_changed", "Planilla vacía.")
                    return content
    except (requests.RequestException, ValueError):
        raise DownloadProblem("download_error", "No se pudo descargar la planilla de Be Natural.") from None
    raise DownloadProblem("download_error", "Demasiadas redirecciones de Google.")


def register(db, config, attempt, raw):
    day, content = convert(raw)
    attempt.list_date = day
    repeated = db.scalar(select(SupplierPriceBatch.id).where(
        SupplierPriceBatch.supplier_id == config.supplier_id, SupplierPriceBatch.list_date == day,
    ).limit(1))
    effective = business_today() if repeated else day
    attempt.batch_id, duplicate = record_price_list(
        db, supplier_id=config.supplier_id, uploaded_by=config.user_id, list_date=effective,
        origin="Google Sheets Be Natural", filename="be-natural.csv", content=content, commit=False,
    )
    if db.get(SupplierPriceBatch, attempt.batch_id).state == "rejected":
        raise DownloadProblem("format_changed", "Revisá el lote rechazado de Be Natural.")
    attempt.state = "unchanged" if duplicate else "imported"
    attempt.message = "Sin novedades." if duplicate else "Lista para revisión."
    if repeated and not duplicate:
        attempt.message += f" Vigente al {day:%d/%m/%Y} con cambios. Se usó {effective:%d/%m/%Y}."


def notify(batch_id):
    from app.services import expiry_push, supplier_price_review

    with SessionLocal() as db:
        batch = db.get(SupplierPriceBatch, batch_id)
        count = len(supplier_price_review.changed_lines(db, batch))
    if count:
        expiry_push.notify_admins({
            "title": "Be Natural",
            "body": f"Be Natural cambió {count} precios. Revisalos en ARCA." if count > 1 else
                    "Be Natural cambió 1 precio. Revisalo en ARCA.",
            "batch": str(batch_id),
        })


def main():
    new_batch = None

    def save(db, config, attempt, raw):
        nonlocal new_batch
        register(db, config, attempt, raw)
        if attempt.state == "imported":
            new_batch = attempt.batch_id

    try:
        state = run_download(settings(), fetch=lambda config: fetch_with_deadline(config, download), register=save)
    except DownloadConfiguration as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("No se pudo registrar la lista de Be Natural.", file=sys.stderr)
        return 1
    # Sólo quien insertó el SHA nuevo llega acá, después del commit.
    if new_batch:
        try:
            notify(new_batch)
        except Exception:
            print("Lote guardado. No se pudo completar el aviso.", file=sys.stderr)
    print(f"Be Natural · {state}", file=sys.stderr)
    return 0 if state in (*SUCCESS, "busy") else 1


if __name__ == "__main__":
    raise SystemExit(main())
