"""Lecturas MP y escrituras limitadas al alta y cancelación de órdenes QR."""
import re
from datetime import timedelta
from decimal import Decimal
import requests
from app.core import config
from app.core.safety import require_live_integrations
from app.services.payments import provider_date

PAGE_SIZE = 50


class MPGateway:
    def _get(self, path, *, params=None):
        require_live_integrations()
        if not config.MP_ACCESS_TOKEN or not config.MP_COLLECTOR_ID:
            raise ValueError("Falta configurar token/cuenta de Mercado Pago")
        response = requests.get("https://api.mercadopago.com/" + path, params=params,
            headers={"Authorization": "Bearer " + config.MP_ACCESS_TOKEN}, timeout=(5, 10), allow_redirects=False)
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Respuesta inesperada de Mercado Pago")
        return response.json()

    def _owner(self, value):
        if str(value) != config.MP_COLLECTOR_ID:
            raise ValueError("El recurso pertenece a otra cuenta MP")

    def search_pages(self, start, end):
        """Dividir hasta que cada tramo entre en una sola respuesta.

        MP responde desde réplicas con distinto contenido: el total y el orden cambian
        entre pedidos, así que recorrer con offset saltea cobros. Cada tramo puede venir
        incompleto; lo cubre repetir el período en cada búsqueda (ver mp_search).
        """
        page = self._get("v1/payments/search", params={
            "range": "date_last_updated", "sort": "date_last_updated", "criteria": "asc",
            "begin_date": start.isoformat(timespec="milliseconds"),
            "end_date": end.isoformat(timespec="milliseconds"), "limit": PAGE_SIZE, "offset": 0,
        })
        total, rows = page["paging"]["total"], page["results"]
        if type(total) is not int or total < 0 or not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise ValueError("Respuesta de búsqueda MP inválida")
        if total > PAGE_SIZE:
            # Repetir el límite entre tramos. El inbox deduplica por versión.
            middle = start + timedelta(milliseconds=(end - start) // timedelta(milliseconds=1) // 2)
            if middle <= start or middle >= end:
                raise ValueError("Demasiados pagos en el mismo instante")
            yield from self.search_pages(start, middle)
            yield from self.search_pages(middle, end)
            return
        if len(rows) != total:
            raise ValueError("Respuesta de búsqueda MP incompleta")
        own = []
        for row in rows:
            if (not re.fullmatch(r"[0-9]{1,50}", str(row["id"]))
                    or not start <= provider_date(row["date_last_updated"]) <= end):
                raise ValueError("Resultado de búsqueda MP inválido")
            # La búsqueda puede traer pagos hechos por la cuenta o de prueba:
            # se omiten sin frenar la recuperación de los cobros propios.
            collector = row.get("collector_id") or (row.get("collector") or {}).get("id")
            if str(collector) == config.MP_COLLECTOR_ID and row.get("live_mode") is True:
                own.append(row)
        yield own

    def payment(self, payment_id):
        if not re.fullmatch(r"[0-9]{1,50}", str(payment_id)):
            raise ValueError("ID de pago inválido")
        raw = self._get("v1/payments/" + str(payment_id))
        self._owner(raw.get("collector_id"))
        if str(raw.get("id")) != str(payment_id) or raw.get("live_mode") is not True:
            raise ValueError("Pago o entorno diferente al solicitado")
        return raw

    def fetch(self, topic, resource):
        if topic == "payment":
            return [self.payment(resource)]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", resource):
            raise ValueError("ID de recurso inválido")
        if topic == "merchant_order":
            order = self._get("merchant_orders/" + resource)
            if str(order.get("id")) != resource:
                raise ValueError("Orden distinta a la solicitada")
            self._owner(order.get("collector", {}).get("id"))
            return [self.payment(p["id"]) for p in order["payments"]]
        if topic == "order":
            order = self._get("v1/orders/" + resource)
            if str(order.get("id")) != resource:
                raise ValueError("Orden distinta a la solicitada")
            self._owner(order.get("user_id"))
            payments = []
            qr = (order.get("type") == "qr"
                  and (order.get("config") or {}).get("qr", {}).get("mode") == "static"
                  and re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}",
                                   str(order.get("external_reference"))))
            items = ((order.get("transactions") or {}).get("payments") or []) if qr else order["transactions"]["payments"]
            for item in items:
                # Usar la identidad canónica; evita duplicar payment + order.
                # Un formato sin referencia permanece pendiente de revisión.
                reference = payment_reference(item) if qr else item.get("reference_id")
                if not reference:
                    if qr and (order.get("status") in {"expired", "canceled"}
                               or item.get("status") in {"expired", "canceled"}):
                        continue
                    if item.get("status") in {"created", "processing", "action_required"}:
                        continue
                    raise ValueError("Orden sin referencia de pago canónica; revisar contrato")
                raw = self.payment(reference)
                if Decimal(str(raw["transaction_amount"])) != Decimal(str(item["amount"])):
                    raise ValueError("Importe de orden/pago inconsistente")
                payments.append(raw)
            return payments
        if topic == "point_integration_wh":
            intent = self._get("point/integration-api/payment-intents/" + resource)
            reference = intent.get("payment", {}).get("id")
            if reference is None:
                return []
            return [self.payment(reference)]
        return []


class QrRejected(Exception):
    """MP rechazó el alta de forma definitiva."""


class QrDenied(requests.RequestException):
    """MP no atendió el pedido: sin permiso o con límite de uso. No creó nada en este intento."""


class QrConflict(Exception):
    """La orden pudo haberse pagado mientras se cancelaba."""


def payment_reference(item):
    direct = item.get("reference_id")
    nested = (item.get("reference") or {}).get("id")
    if direct and nested and str(direct) != str(nested):
        raise ValueError("Referencias de pago distintas")
    return str(direct or nested) if direct or nested else None


def qr_payload(order):
    amount = format(order.amount, ".2f")
    return {
        "type": "qr", "external_reference": str(order.request_id),
        "description": "Venta de mostrador", "total_amount": amount, "expiration_time": "PT5M",
        "config": {"qr": {"external_pos_id": order.external_pos_id, "mode": "static"}},
        "transactions": {"payments": [{"amount": amount}]},
        "items": [{"title": "Venta de mostrador", "unit_price": amount, "quantity": 1, "unit_measure": "unit"}],
    }


def validate_qr(order, raw):
    qr = raw["config"]["qr"]
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", raw["id"])
            or order.mp_order_id and raw["id"] != order.mp_order_id
            or str(raw["user_id"]) != order.collector_id or raw["type"] != "qr"
            or raw["external_reference"] != str(order.request_id)
            or Decimal(str(raw["total_amount"])) != order.amount or raw["currency"] != "ARS"
            or qr["external_pos_id"] != order.external_pos_id or qr.get("mode", "static") != "static"):
        raise ValueError("Orden QR inconsistente")


class MPQrGateway(MPGateway):
    def _post(self, order, *, cancel=False):
        require_live_integrations()
        if not config.MP_QR_ENABLED or not config.MP_ACCESS_TOKEN or order.collector_id != config.MP_COLLECTOR_ID:
            raise ValueError("Revisá la configuración MP")
        key = str(order.request_id)
        path = "v1/orders"
        if cancel:
            path += "/" + order.mp_order_id + "/cancel"
            key = "cancel-" + key
        response = requests.post("https://api.mercadopago.com/" + path,
            headers={"Authorization": "Bearer " + config.MP_ACCESS_TOKEN, "X-Idempotency-Key": key,
                     "Content-Type": "application/json"},
            json=None if cancel else qr_payload(order), timeout=(5, 10), allow_redirects=False)
        if cancel and response.status_code == 409:
            raise QrConflict
        if not cancel and response.status_code in {400, 402, 404, 410, 422}:
            raise QrRejected
        if response.status_code in {401, 403, 429}:
            raise QrDenied("MP no atendió el pedido")
        if response.status_code not in {200, 201}:
            raise requests.RequestException("Respuesta MP sin confirmar")
        return response.json()

    def create(self, order):
        return self._post(order)

    def consult(self, order):
        return self._get("v1/orders/" + order.mp_order_id)

    def cancel(self, order):
        return self._post(order, cancel=True)

    def qr_payment(self, order, reference):
        return self.payment(reference)


class MockQrGateway:
    paid_during_cancel = False

    def _result(self, order, status):
        raw = qr_payload(order)
        raw.update(id="SIM-ORD-" + order.request_id.hex, user_id=order.collector_id,
                   currency="ARS", created_date=order.created_at.isoformat(), status=status)
        item = raw["transactions"]["payments"][0]
        item["status"] = status
        if status == "processed":
            item["reference_id"] = "SIM-QR-" + order.request_id.hex
        return raw

    def create(self, order):
        if config.MP_QR_MOCK == "timeout" and order.next_refresh is None:
            raise requests.Timeout
        return self._result(order, "created")

    def consult(self, order):
        status = {"paid": "processed", "timeout": "processed", "expired": "expired"}.get(config.MP_QR_MOCK, "created")
        return self._result(order, "processed" if self.paid_during_cancel else status)

    def cancel(self, order):
        if config.MP_QR_MOCK == "race":
            self.paid_during_cancel = True
            raise QrConflict
        return self._result(order, "canceled")

    def qr_payment(self, order, reference):
        from app.services.simulation import simulated_payment
        raw = simulated_payment(f"sim:approved:{order.amount}:{reference.removeprefix('SIM-')}")
        timestamp = order.created_at.isoformat()
        raw.update(collector_id=order.collector_id, date_approved=timestamp, date_last_updated=timestamp)
        return raw


def get_qr_gateway():
    return MockQrGateway() if config.INTEGRATIONS_MODE == "mock" else MPQrGateway()


class MockMPGateway:
    def fetch(self, topic, resource):
        from app.services.simulation import simulated_payment
        payment = simulated_payment(resource)
        if payment is None:
            raise ValueError("Falla simulada al consultar MP")
        return [payment]


def get_mp_gateway():
    return MockMPGateway() if config.INTEGRATIONS_MODE == "mock" else MPGateway()


def call_api_mp(resource):
    # Compatibilidad con el cargador local; el webhook usa el inbox durable.
    try:
        return get_mp_gateway().fetch("payment", str(resource))[0]
    except (ValueError, IndexError):
        return None
