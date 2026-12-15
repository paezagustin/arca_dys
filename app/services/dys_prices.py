"""Cliente del canal privado de precios de Dulce y Salado."""
from dataclasses import dataclass
from datetime import datetime
import json
import os
import re
from time import monotonic

import requests

from app.services import dys_catalog
from app.services.restock_catalog import CatalogReadError

PATH = "/api/internal/v1/price-publications/"
MAX_PRICE = 999_999_999_999
REVISION = re.compile(r"[0-9a-f]{64}")
ACCEPTED = {"applied", "unchanged"}
REJECTED = {"conflict", "product_not_found", "product_inactive", "invalid_row",
            "duplicate_product", "operation_id_reused"}
INVALID_REPLY = "DYS devolvió una respuesta de precios inválida."


class DysPriceError(ValueError):
    pass


class BatchIdReused(DysPriceError):
    pass


@dataclass(frozen=True)
class PriceState:
    product_id: int
    price: int
    revision: str
    active: bool


def _is_int(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _is_revision(value):
    return isinstance(value, str) and bool(REVISION.fullmatch(value))


def _price_state(payload, product_id):
    if (not isinstance(payload, dict) or set(payload) != {"product_id", "price_ars", "revision", "active"}
            or not _is_int(payload["product_id"], 1, dys_catalog.MAX_ID) or payload["product_id"] != product_id
            or not _is_int(payload["price_ars"], 0, MAX_PRICE)
            or not _is_revision(payload["revision"]) or type(payload["active"]) is not bool):
        raise DysPriceError(INVALID_REPLY)
    return PriceState(product_id, payload["price_ars"], payload["revision"], payload["active"])


def _receipt(payload, batch_id, operations):
    try:
        if set(payload) != {"batch_id", "recorded_at", "catalog_revision", "results"} or payload["batch_id"] != batch_id:
            raise ValueError
        if datetime.fromisoformat(payload["recorded_at"]).utcoffset() is None:
            raise ValueError
        pending = {row["operation_id"]: row for row in operations}
        accepted = False
        if not isinstance(payload["results"], list):
            raise ValueError
        for result in payload["results"]:
            row = pending.pop(result["operation_id"])
            status = result["status"]
            if status not in ACCEPTED | REJECTED:
                raise ValueError
            for key in row.keys() & result.keys():
                if type(result[key]) is not type(row[key]) or result[key] != row[key]:
                    raise ValueError
            current = _price_state(result["current"], row["product_id"]) if "current" in result else None
            if status in ACCEPTED:
                accepted = True
                if not row.keys() <= result.keys() or not current or not current.active or current.price != row["new_price_ars"]:
                    raise ValueError
                if status == "unchanged" and (current.price, current.revision) != (
                    row["expected_price_ars"], row["expected_revision"],
                ):
                    raise ValueError
        revision = payload["catalog_revision"]
        if pending or (not _is_revision(revision) if accepted else revision is not None):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise DysPriceError(INVALID_REPLY) from None
    return payload


class DysPrices:
    def __init__(self, base_url, token):
        try:
            self.url = dys_catalog._products_url(base_url).removesuffix(dys_catalog.PRODUCTS_PATH) + PATH
        except CatalogReadError as error:
            raise DysPriceError(str(error)) from None
        self.token = token

    def exchange(self, url, *, body=None):
        method = "GET" if body is None else "POST"
        read_timeout = 8 if body is None else 52
        deadline = monotonic() + read_timeout + 3
        try:
            with dys_catalog._session(self.token) as session, session.request(
                method, url, json=body, timeout=(3, read_timeout), allow_redirects=False, stream=True,
            ) as response:
                code = response.status_code
                if code == 401:
                    raise DysPriceError("DYS rechazó la credencial privada de precios.")
                if code not in {200, 201, 404, 409}:
                    raise DysPriceError(f"DYS devolvió HTTP {code} al consultar precios o publicar.")
                if response.headers.get("Content-Type", "").partition(";")[0].strip().lower() != "application/json":
                    raise DysPriceError(INVALID_REPLY)
                content = bytearray()
                for chunk in response.iter_content(8192):
                    content.extend(chunk)
                    if len(content) > 128 * 1024 or monotonic() >= deadline:
                        raise DysPriceError(INVALID_REPLY)
        except requests.RequestException:
            raise DysPriceError("No se pudo confirmar la respuesta de DYS.") from None
        try:
            payload = json.loads(content)
        except (ValueError, RecursionError):
            raise DysPriceError(INVALID_REPLY) from None
        if not isinstance(payload, dict):
            raise DysPriceError(INVALID_REPLY)
        return code, payload

    def _request(self, suffix, *, body=None):
        method = "GET" if body is None else "POST"
        code, payload = self.exchange(self.url + suffix, body=body)
        if code == 404 and method == "GET" and payload == {"error": {"code": "not_found"}}:
            return None
        if code == 409 and method == "POST" and payload == {"error": {"code": "batch_id_reused"}}:
            raise BatchIdReused("DYS registró este identificador de lote con otro contenido o emisor.")
        if code != 200 and (method, code) != ("POST", 201):
            raise DysPriceError(INVALID_REPLY)
        return payload

    def product(self, product_id):
        payload = self._request(f"products/{product_id}/")
        if payload is None:
            raise DysPriceError("La ficha ya no está disponible en DYS.")
        state = _price_state(payload, product_id)
        if not state.active:
            raise DysPriceError("La ficha está inactiva en DYS.")
        return state

    def reconcile(self, batch_id, operations):
        payload = self._request(f"{batch_id}/")
        if payload is None:
            payload = self._request("", body={"batch_id": batch_id, "operations": operations})
        return _receipt(payload, batch_id, operations)


def configured_client():
    url = os.getenv("DYS_ARCA_CATALOG_URL", "").strip()
    token = os.getenv("DYS_ARCA_PRICE_TOKEN", "").strip()
    return DysPrices(url, token) if url and token else None


def require_client():
    client = configured_client()
    if client is None:
        raise DysPriceError("Configurá la conexión privada a DYS para aprobar precios.")
    return client
