"""Descarga por HTTP de una lista privada, con registro por proveedor."""
import os
import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlsplit

import requests
from sqlalchemy import func, select

from app.core.config import ENV
from app.core.database import SessionLocal
from app.models.billing import utcnow
from app.models.business import Supplier
from app.models.settings import User
from app.models.supplier_prices import SupplierPriceBatch, SupplierPriceDownload
from app.services.supplier_price_format import DownloadProblem, MAX_FILE_BYTES
from app.services.supplier_prices import record_price_list

SUCCESS = ("imported", "unchanged")
CSV_TYPES = {"", "text/csv", "text/plain", "application/csv", "application/octet-stream"}
LOGIN = re.compile(rb"<input\b[^>]*\btype\s*=\s*['\"]?password\b", re.I)
SESSION_REQUIRED = "La sesión del proveedor venció o requiere autenticación."


class DownloadConfiguration(ValueError):
    pass


@dataclass(frozen=True)
class DownloadSettings:
    supplier_id: int
    user_id: int
    url: str = field(repr=False)
    cookie: str = field(default="", repr=False)

    @classmethod
    def from_env(cls):
        url = os.getenv("SUPPLIER_CSV_URL", "").strip()
        if not url:
            return None
        try:
            endpoint = urlsplit(url)
            # Consultar .port valida también los puertos fuera de rango.
            endpoint.port
            supplier_id = int(os.getenv("SUPPLIER_CSV_SUPPLIER_ID", ""))
            user_id = int(os.getenv("SUPPLIER_CSV_USER_ID", ""))
        except ValueError:
            raise DownloadConfiguration("Revisá la URL y los identificadores de descarga CSV.") from None
        usable_endpoint = (endpoint.scheme == "https" and ENV == "production") or (
            ENV != "production" and endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1"
        )
        if (not usable_endpoint or not endpoint.hostname or endpoint.username is not None or endpoint.fragment
                or any(ord(char) < 33 for char in url)):
            raise DownloadConfiguration("La descarga CSV requiere HTTPS en producción o HTTP local en pruebas.")
        if not all(0 < value <= 2147483647 for value in (supplier_id, user_id)):
            raise DownloadConfiguration("Revisá los identificadores de proveedor y cuenta de descarga CSV.")
        cookie = os.getenv("SUPPLIER_CSV_COOKIE", "")
        if any(not 32 <= ord(char) <= 126 for char in cookie):
            raise DownloadConfiguration("Revisá la credencial de sesión para la descarga CSV.")
        return cls(supplier_id, user_id, url, cookie)


def fetch_csv(settings):
    headers = {"Accept": "text/csv", "Accept-Encoding": "identity"}
    if settings.cookie:
        headers["Cookie"] = settings.cookie
    try:
        with requests.Session() as client:
            client.trust_env = False
            # Usar send evita hasta la lectura del cuerpo que requests hace al preparar una redirección.
            request = client.prepare_request(requests.Request("GET", settings.url, headers=headers))
            adapter = client.get_adapter(request.url)
            with adapter.send(request, stream=True, timeout=(3, 5)) as response:
                return _read_response(response)
    except requests.RequestException:
        raise DownloadProblem("download_error", "No se pudo descargar el CSV. Revisá la conexión con el proveedor.") from None


def read_csv_body(response):
    status = response.status_code
    location = response.headers.get("Location", "").lower().split("?", 1)[0]
    if status in (401, 403) or (300 <= status < 400 and "login" in location):
        raise DownloadProblem("authentication_required", SESSION_REQUIRED)
    if status == 204:
        return None
    if status != 200:
        raise DownloadProblem("download_error", f"El proveedor respondió HTTP {status} al pedir el CSV.")
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise DownloadProblem("format_changed", "El proveedor envió un archivo comprimido. Se esperaba un CSV plano.")
    content_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    html = content_type in {"text/html", "application/xhtml+xml"}
    if content_type not in CSV_TYPES and not html:
        raise DownloadProblem("format_changed", "El proveedor respondió con otro tipo de archivo. Se esperaba un CSV.")
    content = bytearray()
    for chunk in response.iter_content(16384):
        content.extend(chunk)
        if len(content) > MAX_FILE_BYTES:
            raise DownloadProblem("format_changed", "La descarga superó el límite de 2 MiB para listas CSV.")
    prefix = content.removeprefix(b"\xef\xbb\xbf").lstrip()
    if html or prefix.startswith(b"<"):
        if LOGIN.search(content):
            raise DownloadProblem("authentication_required", SESSION_REQUIRED)
        raise DownloadProblem("format_changed", "El proveedor respondió con una página en lugar del CSV.")
    if not content:
        raise DownloadProblem("format_changed", "El proveedor devolvió un archivo vacío.")
    return bytes(content)


def _read_response(response):
    content = read_csv_body(response)
    if content is None:
        return None
    raw_date = response.headers.get("X-List-Date", "")
    try:
        list_date = date.fromisoformat(raw_date)
        if list_date.isoformat() != raw_date:
            raise ValueError
    except ValueError:
        raise DownloadProblem("format_changed", "Falta la fecha de la lista o su formato cambió. Se espera AAAA-MM-DD.") from None
    return list_date, bytes(content)


def run_download(settings, *, fetch=fetch_csv, register=None):
    with SessionLocal.begin() as db:
        locked = db.scalar(select(func.pg_try_advisory_xact_lock(
            func.hashtextextended(f"supplier-price-download:{settings.supplier_id}", 0),
        )))
        if not locked:
            return "busy"
        supplier = db.get(Supplier, settings.supplier_id)
        if supplier is None:
            raise DownloadConfiguration("El proveedor configurado para la descarga CSV no existe.")
        attempt = SupplierPriceDownload(supplier_id=supplier.id, attempted_at=utcnow())
        try:
            user = db.get(User, settings.user_id)
            if not supplier.active or user is None or user.role != "admin":
                raise DownloadProblem("configuration_error", "Verificá que el proveedor esté activo y la cuenta sea administradora.")
            (register or _import_download)(db, settings, attempt, fetch(settings))
        except DownloadProblem as error:
            attempt.state, attempt.message = error.state, str(error)
        attempt.finished_at = utcnow()
        db.add(attempt)
        return attempt.state


def _import_download(db, settings, attempt, downloaded):
    if downloaded is None:
        attempt.state, attempt.message = "unchanged", "El proveedor informó que no hay una lista nueva."
        return
    list_date, content = downloaded
    try:
        attempt.batch_id, duplicate = record_price_list(
            db, supplier_id=settings.supplier_id, list_date=list_date, uploaded_by=settings.user_id,
            origin="Descarga programada", filename="lista-proveedor.csv", content=content, commit=False,
        )
    except ValueError as exc:
        raise DownloadProblem("configuration_error", str(exc)) from None
    batch = db.get(SupplierPriceBatch, attempt.batch_id)
    if batch.state == "rejected":
        raise DownloadProblem("format_changed", "El CSV cambió de formato o no contiene filas válidas. Revisá el lote rechazado.")
    if duplicate:
        attempt.state, attempt.message = "unchanged", "El archivo ya estaba guardado."
    else:
        attempt.state, attempt.message = "imported", "Lista guardada para revisión."
