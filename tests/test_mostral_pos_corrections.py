from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.billing import BillingRequest, SimulatedVoucher, utcnow
from app.models.credits import CreditMovement
from app.models.invoice import Invoice
from app.models.mostral_pos import PosCashShift, PosOperation, PosSale, PosSaleCorrection, PosSaleCreditRefund
from app.models.payment import Payment
from app.services.billing import BillingService
from app.services.day_closing import mostral_day
from test_credit_accounts import balance, person
from test_mostral_pos_access import identities, pos
from test_mostral_pos_billing import SimulatedMP, counter, counts, mixed_sale
from test_mostral_pos_cash import OPERATIONS, desks, open_desk, simultaneous
from test_mostral_pos_close import checkpoint, close_command, get_report, post_close
from test_mostral_pos_credit_payments import collection, fiado
from test_mostral_pos_credits import CUSTOMERS
from test_mostral_pos_sales import SALES, expected_cash, sale, seller_desk


def correction(desk, shift, original, lines, allocations, *, kind="return"):
    return desk.command(shift_id=shift, occurred_at=utcnow().isoformat(), sale_id=original["operation_id"],
                        kind=kind, reason="Prueba de devolución",
                        lines=[{"line_no": number, "quantity": quantity} for number, quantity in lines],
                        allocations=allocations)


def allocation(component, amount, credit_payment_id=None):
    return {"payment_no": component, "amount": amount, "credit_payment_id": credit_payment_id}


def correction_path(original):
    return f"{SALES}/{original['operation_id']}/corrections"


def test_weighted_return_rounding_concurrency_and_closed_turn(pos, desks, identities, client):
    front, back, side = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2])
    original = sale(seller, shift)
    assert pos.post(SALES, headers=seller.headers, json=original).status_code == 201
    checkpoint(pos, front, shift, 1)
    checkpoint(pos, back, shift)
    assert post_close(pos, front, close_command(front, shift, [(front, 1), (back, 0)], "1400.03")).status_code == 201
    frozen = get_report(pos, front, shift)

    new_shift = open_desk(pos, side)
    path = correction_path(original)
    initial = correction(side, new_shift, original, [(1, 50)], [allocation(1, "50.01")])
    assert pos.post(path, headers=seller.headers, json=initial).status_code == 403
    assert pos.get(path + "/options", headers=seller.headers).json()["can_void"] is False
    unrelated = seller_desk(pos, back, identities[2])
    assert pos.get(path, headers=unrelated.headers).status_code == 404
    assert pos.post(path, headers=side.headers, json=initial | {"shift_id": shift}).status_code == 404
    assert pos.post(path, headers=side.headers, json=initial).status_code == 201
    second = correction(side, new_shift, original, [(1, 50)], [allocation(1, "50.00")])
    assert pos.post(path, headers=side.headers, json=second).status_code == 201
    last = correction(side, new_shift, original, [(1, 50)], [allocation(1, "50.01")])
    responses = simultaneous(lambda: pos.post(path, headers=side.headers, json=last),
                             lambda: pos.post(path, headers=side.headers, json=last | {"operation_id": str(uuid4())}))
    assert sorted(response.status_code for response in responses) == [201, 409]
    accepted = next(response.json() for response in responses if response.status_code == 201)
    retry = last | {"operation_id": accepted["operation_id"]}
    assert pos.post(path, headers=side.headers, json=retry).json() == accepted
    assert pos.get(f"{OPERATIONS}/{accepted['operation_id']}", headers=side.headers).json() == accepted
    changed = pos.post(path, headers=side.headers, json=retry | {"reason": "Otra razón"})
    assert changed.status_code == 409 and changed.json()["code"] == "operation_id_conflict"
    assert get_report(pos, front, shift) == frozen
    report = get_report(pos, side, new_shift)
    assert report["totals"]["returns"] == report["totals"]["cash_refunds"] == "150.02"
    assert report["totals"]["sales_net"] == "-150.02" and report["shift"]["expected_cash"] == "849.98"
    assert pos.get(path + "/options", headers=side.headers).json()["remaining_lines"] == [
        {"line_no": 2, "quantity": 2}, {"line_no": 3, "quantity": 1}]
    assert len(pos.get(path, headers=seller.headers).json()["items"]) == 3

    # MOST-37: Ventas del día suma los turnos cerrados de la fecha comercial, netos de reintegros.
    day = date.fromisoformat(frozen["shift"]["business_date"])
    with SessionLocal() as db:
        summary = mostral_day(db, day)
        assert (summary.closed_shifts, summary.open_shifts) == (1, 1)
        assert summary.cash == Decimal(frozen["totals"]["cash_sales"]) and summary.cash_refunds == 0
    with SessionLocal.begin() as db:
        closing = db.get(PosCashShift, UUID(new_shift))
        closing.closed_at, closing.counted_cash = utcnow(), Decimal("849.98")
    with SessionLocal() as db:
        summary = mostral_day(db, day)
        assert (summary.closed_shifts, summary.open_shifts) == (2, 0)
        assert summary.cash == Decimal(frozen["totals"]["cash_sales"]) - Decimal("150.02")
        assert mostral_day(db, day + timedelta(days=1)).closed_shifts == 0
    form = client.get(f"/business/entries/new?kind=sale&entry_date={day}")
    assert "ventas en efectivo $ 400 menos devoluciones en efectivo $ 150)." in form.text
    assert "Mostral registr? en electr?nico" not in form.text
    assert pos.get(f"{SALES}/{original['operation_id']}", headers=seller.headers).json()["sale"]["lines"] == original["lines"]


def test_mp_partial_refund_and_existing_fiscal_invoice_are_traced(pos, counter, desks):
    seller, _, shift, _ = counter
    supervisor = desks[0]
    mp = SimulatedMP()
    mp.deliver(mp.event("9001", "approved"))
    original = mixed_sale(seller, shift)
    original["lines"] = [
        {"kind": "open", "category": "Repostería", "description": "Parte devuelta", "amount": "400.05"},
        {"kind": "open", "category": "Repostería", "description": "Parte conservada", "amount": "1100.00"},
    ]
    assert pos.post(SALES, headers=seller.headers, json=original).status_code == 201
    invoice_path = f"{SALES}/{original['operation_id']}/invoice"
    queued = pos.post(invoice_path, headers=seller.headers).json()
    assert queued["state"] == "queued"
    path = correction_path(original)
    command = correction(supervisor, shift, original, [(1, 1)], [allocation(1, "100.05"), allocation(2, "300.00")])
    assert "solicitud fiscal" in pos.post(path, headers=supervisor.headers, json=command).json()["message"]
    assert BillingService().process_one_queued()
    assert pos.get(invoice_path, headers=seller.headers).json()["state"] == "authorized"
    missing_refund = pos.post(path, headers=supervisor.headers, json=command)
    assert missing_refund.status_code == 409 and "Mercado Pago" in missing_refund.json()["message"]
    event = mp.event("9001", "approved")
    mp.payments["9001"]["transaction_amount_refunded"] = "300.00"
    event_id, processed = mp.deliver(event)
    assert processed and mp.deliver(event) == (event_id, False)
    assert pos.post(path, headers=supervisor.headers, json=command).status_code == 201
    [item] = pos.get(path, headers=seller.headers).json()["items"]
    assert item["fiscal_review_required"] and item["fiscal_request_id"] == queued["request_id"]
    assert item["related_invoice_ids"] == [item["fiscal_invoice_id"]]
    assert (item["total"], item["cash_refund"], item["mp_refund"]) == ("400.05", "100.05", "300.00")
    excessive = correction(supervisor, shift, original, [(2, 1)], [allocation(1, "200.00"), allocation(2, "900.00")])
    assert pos.post(path, headers=supervisor.headers, json=excessive).status_code == 409
    totals = get_report(pos, supervisor, shift)["totals"]
    assert (totals["sales_net"], totals["mp_refunds"], totals["cash_refunds"]) == ("1100.00", "300.00", "100.05")
    assert pos.get(invoice_path + "/pdf", headers=seller.headers).status_code == 200
    with SessionLocal() as db:
        assert counts(db, PosSale, PosSaleCorrection, BillingRequest, SimulatedVoucher, Invoice, Payment) == (1, 1, 1, 1, 1, 1)
        assert db.scalar(select(Payment.registered_arca)) is True


def test_credit_reduction_and_refund_of_identified_cash_collection(pos, desks, identities, client):
    front, back, _ = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2], "fiados")
    collector = seller_desk(pos, back, identities[2], "fiados")
    account = person("Cuenta para devolución")
    original = fiado(seller, shift, account, amount="5000.00")
    assert pos.post(SALES, headers=seller.headers, json=original).status_code == 201
    payment = collection(collector, shift, account, amount="2000.00")
    assert pos.post(f"{CUSTOMERS}/{account}/payments", headers=collector.headers, json=payment).status_code == 201
    assert balance(account) == 3000 and expected_cash(pos, front, shift) == "3000.00"
    path = correction_path(original)
    excessive = correction(front, shift, original, [(1, 1)], [allocation(1, "5000.00")], kind="void")
    assert pos.post(path, headers=front.headers, json=excessive).status_code == 409
    cash_from = allocation(1, "2000.00", payment["operation_id"])
    request = correction(front, shift, original, [(1, 1)], [allocation(1, "3000.00"), cash_from], kind="void")
    assert pos.post(path, headers=front.headers, json=request).status_code == 201
    assert balance(account) == 0 and expected_cash(pos, front, shift) == "1000.00"
    report = get_report(pos, front, shift)["totals"]
    assert (report["voids"], report["debt_reductions"], report["sales_net"]) == ("5000.00", "3000.00", "0.00")
    assert "Devolución Mostral" in client.get(f"/fiados/{account}?history=1&cycle_end=3").text
    reversal = pos.get(f"{CUSTOMERS}/{account}/movements", headers=collector.headers).json()["items"][0]
    assert reversal["kind"] == "reversal" and reversal["sale_id"] == original["operation_id"]
    with SessionLocal() as db:
        adjustment = db.get(CreditMovement, reversal["movement_id"])
        assert adjustment.kind == "pos_return" and adjustment.pos_operation_id == UUID(request["operation_id"])
        [refund] = db.scalars(select(PosSaleCreditRefund)).all()
        assert str(refund.credit_payment_id) == payment["operation_id"] and refund.amount == 2000
        assert db.get(PosOperation, UUID(excessive["operation_id"])) is None

    another = fiado(seller, shift, account, amount="2000.00") | {"station_sale_seq": 2}
    assert pos.post(SALES, headers=seller.headers, json=another).status_code == 201
    duplicate_refund = correction(front, shift, another, [(1, 1)], [cash_from], kind="void")
    assert pos.post(correction_path(another), headers=front.headers, json=duplicate_refund).status_code == 409
    assert balance(account) == 2000 and expected_cash(pos, front, shift) == "1000.00"


def test_a_corrected_sale_cannot_start_a_fiscal_request_for_original_total(pos, counter, desks):
    seller, _, shift, _ = counter
    supervisor = desks[0]
    original = mixed_sale(seller, shift) | {
        "payments": [{"method": "cash", "amount": "1500.05", "tendered": "1500.05", "change": "0.00"}],
    }
    assert pos.post(SALES, headers=seller.headers, json=original).status_code == 201
    command = correction(supervisor, shift, original, [(1, 1)], [allocation(1, "1500.05")], kind="void")
    assert pos.post(correction_path(original), headers=supervisor.headers, json=command).status_code == 201
    response = pos.post(f"{SALES}/{original['operation_id']}/invoice", headers=seller.headers)
    assert response.status_code == 409 and response.json()["code"] == "billing_conflict"
    assert not BillingService().process_one_queued()
