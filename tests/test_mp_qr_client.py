"""Contrato de MP y simulador sin base ni conexiones."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import requests

from app.core import config
from app.core.safety import IntegrationSafetyError
from app.models.billing import utcnow
from app.services import mostral_pos_qr as qr, mp
from app.services.payments import normalize_payment


def order():
    return SimpleNamespace(request_id=uuid4(), amount=Decimal("100.00"), collector_id="SIM-OWNER",
                           created_at=utcnow(), external_pos_id="POS1", mp_order_id=None,
                           state="creating", reference=None, next_refresh=None)


class QrClientTests(TestCase):
    def test_config(self):
        self.assertFalse(config.qr_settings({})[0])
        for value in ("", "A=", "A=X,A=Y", "A=X,B=X", "ñ=X", "A=X.", "A=X,", "A=" + "X" * 41):
            enabled, mapping, reason = config.qr_settings(dict(MP_QR_ENABLED="true", MP_QR_POS=value))
            self.assertFalse(enabled)
            self.assertFalse(mapping)
            self.assertTrue(reason)
        self.assertEqual(config.qr_settings(dict(MP_QR_ENABLED="true", MP_QR_POS="P1=A,P2=B")),
                         (True, {"P1": "A", "P2": "B"}, None))

    @patch.object(mp.requests, "post")
    def test_safety_guard(self, post):
        with self.assertRaises(IntegrationSafetyError):
            mp.MPQrGateway().create(order())
        post.assert_not_called()

    @patch.multiple(config, MP_ACCESS_TOKEN="SIM", MP_COLLECTOR_ID="SIM-OWNER", MP_QR_ENABLED=True)
    @patch.object(mp, "require_live_integrations", return_value=None)
    @patch.object(mp.requests, "post")
    def test_retry_and_cancel_keys(self, post, guard):
        gateway, row = mp.MPQrGateway(), order()
        response = Mock(status_code=201)
        response.json.return_value = mp.MockQrGateway()._result(row, "created")
        post.side_effect = [requests.Timeout, response, Mock(status_code=409)]
        with self.assertRaises(requests.Timeout):
            gateway.create(row)
        qr._observe(row, gateway.create(row))
        with self.assertRaises(mp.QrConflict):
            gateway.cancel(row)
        first, second, cancel = post.call_args_list
        self.assertEqual(first, second)
        self.assertEqual(first.args[0], "https://api.mercadopago.com/v1/orders")
        self.assertTrue(cancel.args[0].endswith("/" + row.mp_order_id + "/cancel"))
        self.assertIsNone(cancel.kwargs["json"])
        self.assertEqual(first.kwargs["headers"]["X-Idempotency-Key"], str(row.request_id))
        self.assertNotEqual(cancel.kwargs["headers"]["X-Idempotency-Key"], str(row.request_id))
        for call in post.call_args_list:
            self.assertEqual(call.kwargs["timeout"], (5, 10))
            self.assertFalse(call.kwargs["allow_redirects"])
        body = first.kwargs["json"]
        self.assertEqual(body["config"]["qr"], {"external_pos_id": "POS1", "mode": "static"})
        self.assertEqual(body["expiration_time"], "PT5M")
        self.assertEqual(body["external_reference"], str(row.request_id))
        self.assertEqual(body["transactions"]["payments"], [{"amount": "100.00"}])
        self.assertEqual(len(body["items"]), 1)
        self.assertEqual(guard.call_count, 3)

    @patch.multiple(config, MP_ACCESS_TOKEN="SIM", MP_COLLECTOR_ID="SIM-OWNER", MP_QR_ENABLED=True)
    @patch.object(mp, "require_live_integrations", return_value=None)
    @patch.object(mp.requests, "post")
    def test_uncertain_and_definitive_errors(self, post, guard):
        for status in (302, 401, 403, 408, 409, 423, 429, 500, 503):
            post.return_value.status_code = status
            with self.assertRaises(requests.RequestException):
                mp.MPQrGateway().create(order())
        for status in (400, 404, 422):
            post.return_value.status_code = status
            with self.assertRaises(mp.QrRejected):
                mp.MPQrGateway().create(order())

    def test_validate_every_order(self):
        row = order()
        gateway = mp.MockQrGateway()
        original = gateway._result(row, "created")
        qr._observe(row, original)
        for change in (dict(id="otro"), dict(user_id="otro"), dict(type="point"), dict(currency="USD"),
                       dict(total_amount="1.00"), dict(external_reference="otro"),
                       dict(config={"qr": {"external_pos_id": "X"}}), dict(status="refunded")):
            with self.assertRaises(ValueError):
                qr._observe(row, original | change)
        self.assertEqual(mp.payment_reference({"reference": {"id": 123}}), "123")
        with self.assertRaises(ValueError):
            mp.payment_reference({"reference_id": "123", "reference": {"id": "456"}})

    def test_no_recreation_after_idempotency_window(self):
        row, gateway = order(), Mock()
        row.created_at -= timedelta(days=1)
        with self.assertRaises(ValueError):
            qr._contact(row, gateway, False)
        gateway.create.assert_not_called()

    def test_payment_checks(self):
        row, gateway, inbox = order(), mp.MockQrGateway(), Mock()
        qr._observe(row, gateway._result(row, "processed"))
        payment = gateway.qr_payment(row, row.reference)
        for change in (dict(collector_id="OTHER"), dict(transaction_amount="9"), dict(currency_id="USD")):
            with patch.object(gateway, "qr_payment", return_value=payment | change), self.assertRaises(ValueError):
                qr._verify(row, gateway, inbox)
        inbox.record_order_payment.assert_not_called()
        payment["transaction_amount_refunded"] = "1.00"
        with patch.object(gateway, "qr_payment", return_value=payment), self.assertRaises(ValueError):
            qr._verify(row, gateway, inbox)
        inbox.record_order_payment.assert_called_once()

    def test_mock_scenarios(self):
        for scenario, cancel, expected in (("paid", False, "verifying"), ("waiting", True, "canceled"),
                                           ("expired", False, "expired"), ("race", True, "verifying"),
                                           ("timeout", False, "verifying")):
            with patch.object(config, "MP_QR_MOCK", scenario):
                row, inbox = order(), Mock()
                if scenario == "timeout":
                    with self.assertRaises(requests.Timeout):
                        qr._contact(row, mp.get_qr_gateway(), False)
                    row.next_refresh = utcnow()
                qr._contact(row, mp.get_qr_gateway(), False)
                self.assertEqual(row.state, "waiting")
                qr._contact(row, mp.get_qr_gateway(), cancel)
                self.assertEqual(row.state, expected)
                if expected == "verifying":
                    qr._verify(row, mp.get_qr_gateway(), inbox)
                    data = normalize_payment(inbox.record_order_payment.call_args.args[1])
                    self.assertEqual(data["status"], "approved")
                    self.assertEqual(data["mont"], row.amount)
                    self.assertTrue(data["id_payment_mp"].startswith("SIM-"))
                else:
                    inbox.record_order_payment.assert_not_called()
