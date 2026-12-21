from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.models.billing import utcnow
from app.models.business import BusinessEntry, Supplier
from app.models.mostral_pos import PosCashMovement, PosCashShift
from app.services.business import delete_entry, save_entry, snapshot
from test_mostral_pos_access import identities, pos
from test_mostral_pos_cash import desks, open_desk, simultaneous
from test_mostral_pos_close import checkpoint, close_command, get_report, post_close
from test_mostral_pos_sales import expected_cash, seller_desk

PAY = PREFIX + "/supplier-payments"
SUPPLIERS = PREFIX + "/suppliers"


def payment(desk, shift, method="cash", supplier=None):
    return desk.command(shift_id=shift, supplier_id=supplier, amount="30000.00", expense_type="black",
                        occurred_at=utcnow().isoformat(), payment_method=method, receipt_number="R-01")


def test_cash_payment_offline_supplier_replay_and_void(pos, desks, identities, client):
    front, back, _ = desks
    shift = open_desk(pos, front, "50000.00")
    seller = seller_desk(pos, back, identities[2], "vendedor")
    new = seller.command(name="Kairos")
    first = pos.post(SUPPLIERS, headers=seller.headers, json=new)
    again = pos.post(SUPPLIERS, headers=seller.headers, json=seller.command(name="  KAIROS  "))
    assert first.json()["resource_id"] == again.json()["resource_id"]
    assert pos.get(SUPPLIERS, headers=seller.headers).json()["items"][0]["name"] == "Kairos"
    cmd = payment(seller, shift, supplier=new["operation_id"])
    send = lambda: pos.post(PAY, headers=seller.headers, json=cmd)
    assert sorted(r.status_code for r in simultaneous(send, send)) == [200, 201]
    assert expected_cash(pos, front, shift) == "20000.00"
    current = pos.get(PAY, headers=seller.headers).json()
    assert current["expected_cash"] == "20000.00" and current["items"][0]["payment_id"] == cmd["operation_id"]
    assert current["items"][0]["name"] == "Kairos"
    assert pos.post(PAY, headers=seller.headers, json=cmd | {"amount": "1.00"}).status_code == 409
    with SessionLocal() as db:
        entry = db.scalars(select(BusinessEntry).where(BusinessEntry.origin == "mostral")).one()
        assert entry.entry_date == db.get(PosCashShift, UUID(shift)).business_date
        assert entry.payment_method == "cash" and entry.expense_type == "black"
        assert db.get(Supplier, entry.supplier_id).name == "Kairos"
        assert db.get(PosCashMovement, UUID(cmd["operation_id"])).expense_id == entry.id
    assert "Pagado desde la caja" in client.get("/business?kind=expense").text
    void = seller.command(shift_id=shift, payment_id=cmd["operation_id"], occurred_at=utcnow().isoformat())
    assert pos.post(PAY + "/void", headers=seller.headers, json=void).status_code == 201
    assert send().status_code == 200
    assert expected_cash(pos, front, shift) == "50000.00"
    assert get_report(pos, front, shift)["totals"]["withdrawals"] == "0.00"
    with SessionLocal() as db:
        assert not db.scalar(select(BusinessEntry).where(BusinessEntry.origin == "mostral")).active


@pytest.mark.parametrize("method", ["cash", "debit", "mercado_pago", "transfer"])
def test_expense_update_delete_and_closed_shift(pos, desks, method):
    desk = desks[2]
    shift = open_desk(pos, desk)
    cmd = payment(desk, shift, method)
    assert pos.post(PAY, headers=desk.headers, json=cmd | {"expense_type": None}).status_code == 422
    assert pos.post(PAY, headers=desk.headers, json=cmd).status_code == 201
    with SessionLocal() as db:
        e = db.scalar(select(BusinessEntry).where(BusinessEntry.pos_shift_id == UUID(shift)))
        assert e.supplier_id is None and e.description == "Gasto del local"
        assert db.scalar(select(func.count()).select_from(PosCashMovement)) == int(method == "cash")
        e = save_entry(db, snapshot(e) | {"amount": "200"}, "admin", e.id)
        assert expected_cash(pos, desk, shift) == ("800.00" if method == "cash" else "1000.00")
        delete_entry(db, e.id, e.version)
    assert expected_cash(pos, desk, shift) == "1000.00"
    cmd = payment(desk, shift, method)
    assert pos.post(PAY, headers=desk.headers, json=cmd).status_code == 201
    checkpoint(pos, desk, shift)
    assert post_close(pos, desk, close_command(desk, shift, [(desk, 0)])).status_code == 201
    with SessionLocal() as db:
        e = db.scalar(select(BusinessEntry).where(BusinessEntry.pos_operation_id == UUID(cmd["operation_id"])))
        assert e.active
    void = desk.command(shift_id=shift, payment_id=cmd["operation_id"], occurred_at=utcnow().isoformat())
    assert pos.post(PAY + "/void", headers=desk.headers, json=void).status_code == 201
    # El arqueo confirmado no cambia aunque el egreso quede anulado.
    assert expected_cash(pos, desk, shift) == CLOSED[method]


CLOSED = {"cash": "-29000.00", "debit": "1000.00", "mercado_pago": "1000.00", "transfer": "1000.00"}


def corrected(desk, original, **changes):
    return desk.command(**{key: original[key] for key in ("shift_id", "supplier_id", "amount", "expense_type",
                                                           "payment_method", "receipt_number")}
                        | {"payment_id": original["operation_id"], "occurred_at": utcnow().isoformat()} | changes)


def test_correct_open_payment_from_any_station_moves_the_cash(pos, desks, identities):
    front, back, other = desks
    shift = open_desk(pos, front, "50000.00")
    seller = seller_desk(pos, back, identities[2], "vendedor")
    supplier = pos.post(SUPPLIERS, headers=seller.headers, json=seller.command(name="Kairos")).json()["resource_id"]
    cmd = payment(front, shift)
    assert pos.post(PAY, headers=front.headers, json=cmd).status_code == 201
    fix = corrected(seller, cmd, supplier_id=supplier, amount="13000.00", expense_type="white")
    send = lambda: pos.post(PAY + "/correct", headers=seller.headers, json=fix)
    assert sorted(r.status_code for r in simultaneous(send, send)) == [200, 201]
    assert expected_cash(pos, front, shift) == "37000.00"
    [item] = pos.get(PAY + "/history", headers=other.headers).json()["items"]
    assert (item["name"], item["amount"], item["expense_type"], item["shift_id"]) == ("Kairos", "13000.00", "white", shift)
    for method, cash in (("transfer", "50000.00"), ("cash", "37000.00")):
        change = corrected(seller, cmd, supplier_id=supplier, amount="13000.00", payment_method=method)
        assert pos.post(PAY + "/correct", headers=seller.headers, json=change).status_code == 201
        assert expected_cash(pos, front, shift) == cash
    # El reenvío del pago original no pisa la corrección.
    assert pos.post(PAY, headers=front.headers, json=cmd).status_code == 200
    assert expected_cash(pos, front, shift) == "37000.00"
    late = payment(front, shift, "transfer")
    assert pos.post(PAY, headers=front.headers, json=late).status_code == 201
    change = corrected(seller, late, payment_method="cash", amount="1000.00")
    assert pos.post(PAY + "/correct", headers=seller.headers, json=change).status_code == 201
    assert expected_cash(pos, front, shift) == "36000.00"
    void = seller.command(shift_id=shift, payment_id=cmd["operation_id"], occurred_at=utcnow().isoformat())
    assert pos.post(PAY + "/void", headers=seller.headers, json=void).status_code == 201
    again = corrected(seller, cmd)
    assert pos.post(PAY + "/correct", headers=seller.headers, json=again).status_code == 409


def test_correct_closed_payment_keeps_the_confirmed_count(pos, desks, client):
    desk, stranger = desks[2], desks[0]
    shift = open_desk(pos, desk, "50000.00")
    cmd = payment(desk, shift)
    assert pos.post(PAY, headers=desk.headers, json=cmd).status_code == 201
    checkpoint(pos, desk, shift)
    assert post_close(pos, desk, close_command(desk, shift, [(desk, 0)])).status_code == 201
    before = get_report(pos, desk, shift)
    page = f"/caja-mostral/{shift}"
    assert "Pagos corregidos después del cierre" not in client.get(page).text
    # Otro puesto, sin acceso a ese cajón, también puede corregir.
    fix = corrected(stranger, cmd, amount="13000.00")
    assert pos.post(PAY + "/correct", headers=stranger.headers, json=fix).status_code == 201
    assert get_report(pos, desk, shift) == before
    html = client.get(page).text
    assert "Pagos corregidos después del cierre" in html and "$ 17.000" in html
    with SessionLocal() as db:
        entry = db.scalar(select(BusinessEntry).where(BusinessEntry.pos_operation_id == UUID(cmd["operation_id"])))
        assert (entry.amount, entry.version) == (13000, 2)
        assert db.get(PosCashMovement, UUID(cmd["operation_id"])).amount == 30000
        identifier, values = entry.id, snapshot(entry)
    form = client.get(f"/business/entries/{identifier}")
    assert 'name="payment_method"' in form.text
    saved = client.post(f"/business/entries/{identifier}", data=values | {"amount": "14000", "supplier_id": "", "payment_method": "transfer"})
    assert saved.status_code == 200 and "Registro guardado" in saved.text
    html = client.get(page).text
    assert html.count("Gasto del local") == 2 and "$ 14.000" not in html
    with SessionLocal() as db:
        entry = db.get(BusinessEntry, identifier)
        assert (entry.amount, entry.payment_method) == (14000, "transfer")
        delete_entry(db, entry.id, entry.version)
    assert "Anulado" in client.get(page).text
    assert get_report(pos, desk, shift) == before


def test_payment_history_is_paginated(pos, desks):
    from app.services.mostral_pos_expenses import payment_history

    desk = desks[2]
    shift = open_desk(pos, desk)
    sent = [payment(desk, shift, "debit") for _ in range(3)]
    for cmd in sent:
        assert pos.post(PAY, headers=desk.headers, json=cmd).status_code == 201
    with SessionLocal() as db:
        first = payment_history(db, size=2)
        rest = payment_history(db, first["next_cursor"], size=2)
    assert [i["payment_id"] for i in first["items"] + rest["items"]] == [c["operation_id"] for c in reversed(sent)]
    assert rest["next_cursor"] is None
