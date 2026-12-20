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
        with pytest.raises(ValueError, match="cerrada"):
            delete_entry(db, e.id, e.version)
    void = desk.command(shift_id=shift, payment_id=cmd["operation_id"], occurred_at=utcnow().isoformat())
    assert pos.post(PAY + "/void", headers=desk.headers, json=void).status_code == 409
