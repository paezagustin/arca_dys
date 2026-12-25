"""Ejemplos ejecutables del contrato, sin un servidor POS."""

import json
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from pydantic import ValidationError

from contracts.mostral_pos.v1.models import (
    REQUESTS, CashShift, CreditAccount, CreditAccounts, CreditMovements, CreditPaymentCommand, Error, ExpiryList, ExpirySummary, Receipt, SaleCommand,
    QrOrder, QrStatus, SaleRecord, WeightLine, contract_schema,
)


CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "mostral_pos" / "v1"
EXAMPLES = json.loads((CONTRACT / "examples.json").read_text(encoding="utf-8"))
SALES = ("sale_cash", "sale_combined", "sale_on_account")
COMMAND_TYPES = {**dict.fromkeys(SALES, "sale")}


def parse(model, data):
    return model.model_validate_json(json.dumps(data))


def command(name):
    return parse(REQUESTS[COMMAND_TYPES.get(name, name)], EXAMPLES["commands"][name])


class ExampleSaleReceiver:
    """Doble de transporte y almacenamiento. Conserva el recibo tras perder el ACK."""

    def __init__(self):
        self.accepted = {}

    def submit(self, payload, *, lose_response=False):
        sale = parse(SaleCommand, payload)
        previous = self.accepted.get(sale.operation_id)
        if previous:
            accepted, receipt = previous
            if accepted != sale:
                return 409, parse(Error, EXAMPLES["recovery"]["conflict"])
            return 200, receipt
        receipt = parse(Receipt, EXAMPLES["recovery"]["receipt"])
        assert receipt.operation_id == sale.operation_id
        self.accepted[sale.operation_id] = (sale, receipt)
        if lose_response:
            raise TimeoutError("Respuesta perdida después de aceptar la venta")
        return 201, receipt

    def query(self, operation_id):
        record = self.accepted.get(operation_id)
        return (200, record[1]) if record else (404, None)


class MostralPosContractTests(TestCase):
    def test_qr(self):
        self.assertTrue(parse(QrStatus, EXAMPLES["qr_status"]).enabled)
        order = parse(QrOrder, EXAMPLES["qr_order"])
        self.assertEqual(order.request_id, command("qr").request_id)
        self.assertEqual(order.amount, command("qr").amount)
        for amount in ("0.00", "1", "1.001", 1.0):
            with self.assertRaises(ValidationError):
                parse(REQUESTS["qr"], EXAMPLES["commands"]["qr"] | {"amount": amount})

    def test_declarations_and_mp_are_distinct(self):
        data = deepcopy(EXAMPLES["commands"]["sale_combined"])
        payment = next(p for p in data["payments"] if "confirmation_reference" in p)
        payment.update(method="transfer", status="declared")
        del payment["confirmation_reference"]
        sale = parse(SaleCommand, data)
        self.assertTrue(next(p for p in sale.payments if p.method == "transfer").declared_by_cashier)
        payment.update(method="mercado_pago", confirmation_reference="1234")
        with self.assertRaises(ValidationError):
            parse(SaleCommand, data)
        payment.update(status="confirmed", confirmation_reference="")
        with self.assertRaises(ValidationError):
            parse(SaleCommand, data)

    def test_published_schema_matches_models(self):
        published = json.loads((CONTRACT / "schema.json").read_text(encoding="utf-8"))
        self.assertEqual(published, contract_schema())

    def test_examples_match_command_and_response_shapes(self):
        self.assertEqual(parse(ExpiryList, EXAMPLES["expiry_list"]).total, 1)
        self.assertEqual(parse(ExpirySummary, EXAMPLES["expiries"]).count, 2)
        for name in EXAMPLES["commands"]:
            with self.subTest(name=name):
                command(name)
        for name in ("invalid_split", "conflict"):
            self.assertEqual(parse(Error, EXAMPLES["recovery"][name]).code,
                             EXAMPLES["recovery"][name]["code"])
        receipt = parse(Receipt, EXAMPLES["recovery"]["receipt"])
        record = parse(SaleRecord, {
            "sale": EXAMPLES["commands"]["sale_combined"],
            "received_at": EXAMPLES["recovery"]["receipt"]["received_at"],
            "business_date": "2026-12-07",
            "credit_movement_id": 57,
        })
        self.assertEqual(record.sale.operation_id, receipt.resource_id)
        self.assertEqual(record.received_at, receipt.received_at)
        self.assertLess(record.sale.occurred_at, record.received_at)

    def test_offline_is_opt_in_and_preserves_legacy_fingerprints(self):
        for name in ("sale_on_account", "create_customer", "credit_payment"):
            model = REQUESTS[COMMAND_TYPES.get(name, name)]
            payload = EXAMPLES["commands"][name]
            legacy = parse(model, payload).model_dump(mode="json")
            self.assertNotIn("offline", legacy)
            self.assertEqual(parse(model, payload | {"offline": False}).model_dump(mode="json"), legacy)
            self.assertEqual(parse(model, payload | {"offline": True}).model_dump(mode="json"),
                             legacy | {"offline": True})
        for name in ("sale_cash", "sale_combined"):
            with self.assertRaises(ValidationError):
                parse(SaleCommand, EXAMPLES["commands"][name] | {"offline": True})
        with self.assertRaises(ValidationError):
            parse(CreditPaymentCommand, EXAMPLES["commands"]["credit_payment"] | {
                "offline": True, "payments": [{"method": "debit", "status": "confirmed",
                                               "amount": "2000.00", "confirmation_reference": "ref"}]})

    def test_cash_and_change(self):
        sale = command("sale_cash")
        [payment] = sale.payments
        self.assertEqual(payment.amount, "34800.00")
        self.assertEqual(payment.tendered, "40000.00")
        self.assertEqual(payment.change, "5200.00")

    def test_credit_lookup_movements_creation_and_errors(self):
        lookup = parse(CreditAccounts, EXAMPLES["credit_lookup"])
        movements = parse(CreditMovements, EXAMPLES["credit_movements"])
        first, second = lookup.items
        self.assertEqual(first.name, second.name)
        self.assertNotEqual(first.customer_id, second.customer_id)
        self.assertEqual(sum(Decimal(movement.delta) for movement in movements.items), Decimal(first.balance))
        responses = EXAMPLES["credit_customer_creation"]
        receipt = parse(Receipt, responses["receipt"])
        self.assertEqual(receipt.operation_id, command("create_customer").operation_id)
        self.assertEqual(receipt.resource_id, first.customer_id)
        self.assertEqual(parse(Error, responses["forbidden"]).code, "forbidden")
        self.assertEqual(parse(Error, responses["conflict"]).code, "customer_conflict")

    def test_split_cash_electronic_and_credit(self):
        sale = command("sale_combined")
        self.assertEqual(sale.total, "30000.00")
        self.assertEqual({p.method: p.amount for p in sale.payments}, {
            "cash": "10000.00", "transfer": "15000.00", "on_account": "5000.00",
        })

    def test_credit_sales_and_partial_debt_collection(self):
        combined = command("sale_combined")
        on_account = command("sale_on_account")
        payment = command("credit_payment")
        account = parse(CreditAccount, EXAMPLES["credit_account"])
        self.assertEqual(combined.customer_id, account.customer_id)
        self.assertEqual(on_account.customer_id, account.customer_id)
        self.assertEqual(payment.customer_id, account.customer_id)
        self.assertTrue(all(p.method == "on_account" for p in on_account.payments))
        debt = sum(Decimal(p.amount) for sale in (combined, on_account) for p in sale.payments
                   if p.method == "on_account")
        self.assertEqual(debt - Decimal(payment.amount), Decimal(account.balance))

    def test_two_stations_share_one_cash_shift(self):
        sales = [command(name) for name in SALES]
        opening = command("open_shift")
        withdrawal = command("cash_movement")
        debt_payment = command("credit_payment")
        close = command("close_shift")
        shift = parse(CashShift, EXAMPLES["closed_shift"])
        self.assertEqual({event.shift_id for event in [*sales, withdrawal, debt_payment, close]},
                         {opening.operation_id})
        self.assertEqual(Counter(sale.station_id for sale in sales),
                         {station.station_id: station.last_sale_seq for station in close.stations})
        till_cash = sum(Decimal(p.amount) for event in [*sales, debt_payment] for p in event.payments
                       if p.method == "cash")
        expected_cash = Decimal(opening.opening_cash) + till_cash - Decimal(withdrawal.amount)
        self.assertEqual(expected_cash, Decimal(shift.expected_cash))
        self.assertEqual(Decimal(close.counted_cash) - expected_cash, Decimal(shift.difference))

    def test_half_cent_rounds_up_once_per_weight_line(self):
        line, _ = deepcopy(EXAMPLES["commands"]["sale_combined"]["lines"])
        line.update(net_grams=150, reference_price="100.01", amount="150.02")
        self.assertEqual(parse(WeightLine, line).amount, "150.02")
        line["amount"] = "150.01"
        with self.assertRaisesRegex(ValidationError, "line_amount_mismatch"):
            parse(WeightLine, line)

    def test_weight_line_also_accepts_the_nearest_whole_peso(self):
        line, _ = deepcopy(EXAMPLES["commands"]["sale_combined"]["lines"])
        line.update(net_grams=150, reference_price="100.01", amount="150.00")
        self.assertEqual(parse(WeightLine, line).amount, "150.00")
        line.update(net_grams=155, amount="155.00")
        self.assertEqual(parse(WeightLine, line).amount, "155.00")
        line["amount"] = "156.00"
        with self.assertRaisesRegex(ValidationError, "line_amount_mismatch"):
            parse(WeightLine, line)

    def test_invalid_payment_sum(self):
        sale = deepcopy(EXAMPLES["commands"]["sale_combined"])
        sale["payments"][0].update(amount="9999.00", tendered="9999.00")
        with self.assertRaisesRegex(ValidationError, EXAMPLES["recovery"]["invalid_split"]["code"]):
            parse(SaleCommand, sale)

    def test_credit_requires_existing_id_and_whole_pesos_at_the_boundary(self):
        sale = deepcopy(EXAMPLES["commands"]["sale_combined"])
        del sale["customer_id"]
        with self.assertRaisesRegex(ValidationError, "customer_required"):
            parse(SaleCommand, sale)
        sale["customer_id"] = 42
        sale["payments"][2]["amount"] = "5000.01"
        with self.assertRaises(ValidationError):
            parse(SaleCommand, sale)
        payment = deepcopy(EXAMPLES["commands"]["credit_payment"])
        payment["amount"] = "2000.01"
        with self.assertRaises(ValidationError):
            parse(CreditPaymentCommand, payment)

    def test_rejects_external_pending_and_inexact_wire_types(self):
        for field, invalid in (
            ("total", 30000.0),
            ("total", "3e4"),
            ("total", "30.000,00"),
            ("station_sale_seq", True),
            ("occurred_at", "2026-12-07T14:10:00"),
        ):
            with self.subTest(field=field, invalid=invalid):
                sale = {**EXAMPLES["commands"]["sale_combined"], field: invalid}
                with self.assertRaises(ValidationError):
                    parse(SaleCommand, sale)
        sale = deepcopy(EXAMPLES["commands"]["sale_combined"])
        sale["payments"][1]["status"] = "pending"
        with self.assertRaises(ValidationError):
            parse(SaleCommand, sale)

    def test_lost_response_query_and_replay_without_duplicate(self):
        receiver = ExampleSaleReceiver()
        payload = EXAMPLES["commands"]["sale_combined"]
        operation_id = payload["operation_id"]
        self.assertEqual(receiver.query(operation_id), (404, None))
        with self.assertRaises(TimeoutError):
            receiver.submit(payload, lose_response=True)
        status, receipt = receiver.query(operation_id)
        self.assertEqual(status, 200)
        self.assertEqual(receipt, parse(Receipt, EXAMPLES["recovery"]["receipt"]))
        for _ in range(10):
            self.assertEqual(receiver.submit(payload), (200, receipt))
        self.assertEqual(len(receiver.accepted), 1)

    def test_reused_id_with_changed_content_is_conflict(self):
        receiver = ExampleSaleReceiver()
        payload = EXAMPLES["commands"]["sale_combined"]
        status, receipt = receiver.submit(payload)
        self.assertEqual(status, 201)
        revised = {**payload, "catalog_revision": "revision-prueba-02"}
        status, error = receiver.submit(revised)
        self.assertEqual(status, 409)
        self.assertEqual(error.code, "operation_id_conflict")
        self.assertEqual(receiver.query(payload["operation_id"]), (200, receipt))
        self.assertEqual(len(receiver.accepted), 1)
