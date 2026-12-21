from datetime import timedelta
from uuid import UUID

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.billing import utcnow
from app.models.credits import CreditCustomer, CreditMovement
from app.models.mostral_pos import PosCashShift, PosOperation
from test_credit_accounts import balance, person
from test_mostral_pos_access import identities, pos
from test_mostral_pos_cash import desks, open_desk, simultaneous
from test_mostral_pos_close import checkpoint, close_command, get_report, post_close
from test_mostral_pos_credit_payments import collection, fiado
from test_mostral_pos_credits import CUSTOMERS, create_command, creator
from test_mostral_pos_sales import SALES, seller_desk


def test_offline_creation_replayed_by_uuid_without_merging_phone(pos, identities, client):
    station = identities[0]
    operator, headers = creator(pos, station)
    original = person("Claudia", phone="1198765432")
    command = create_command(station, operator, phone="1198765432", offline=True)
    responses = simultaneous(*(lambda: pos.post(CUSTOMERS, headers=headers, json=command) for _ in range(2)))
    assert sorted(r.status_code for r in responses) == [200, 201]
    assert responses[0].json() == responses[1].json()
    new = responses[0].json()["resource_id"]
    assert new != original
    with SessionLocal() as db:
        assert db.get(CreditCustomer, new).possible_duplicate
        assert not db.get(CreditCustomer, original).possible_duplicate
    assert "Posible duplicado" in client.get(f"/fiados/{new}").text
    assert pos.post(CUSTOMERS, headers=headers, json=command | {"offline": False}).status_code == 409


def test_two_stations_add_debt_under_lock_and_flag_excess(pos, desks, identities, client):
    shift = open_desk(pos, desks[0])
    account = person(credit_limit="10000")
    sellers = [seller_desk(pos, desk, identities[2], "fiados") for desk in desks[:2]]
    purchases = [fiado(s, shift, account) | {"offline": True} for s in sellers]
    results = simultaneous(*(lambda s=s, c=c: pos.post(SALES, headers=s.headers, json=c)
                             for s, c in zip(sellers, purchases, strict=True)))
    assert [r.status_code for r in results] == [201, 201]
    assert pos.post(SALES, headers=sellers[0].headers, json=purchases[0]).status_code == 200
    assert balance(account) == 16000
    with SessionLocal() as db:
        rows = db.scalars(select(CreditMovement).where(CreditMovement.customer_id == account)
                          .order_by(CreditMovement.account_seq)).all()
        assert [(m.offline, m.over_limit) for m in rows] == [(True, False), (True, True)]
    page = client.get(f"/fiados/{account}").text
    assert "Supera el límite" in page and page.count("Cargado sin conexión") == 2
    online = fiado(sellers[0], shift, account) | {"station_sale_seq": 2}
    rejected = pos.post(SALES, headers=sellers[0].headers, json=online)
    assert rejected.status_code == 422 and rejected.json()["code"] == "invalid_request"
    assert balance(account) == 16000


def test_late_offline_sale_and_payment_keep_original_time_and_frozen_close(pos, desks, identities):
    front, back, _ = desks
    shift = open_desk(pos, front)
    account = person()
    seller = seller_desk(pos, back, identities[2], "fiados")
    earlier = utcnow() - timedelta(hours=1)
    with SessionLocal.begin() as db:
        db.get(PosCashShift, UUID(shift)).opened_at = earlier - timedelta(minutes=5)
    sale = fiado(seller, shift, account) | {"occurred_at": earlier.isoformat(), "offline": True}
    payment = collection(seller, shift, account) | {"offline": True}
    for desk in (front, back):
        checkpoint(pos, desk, shift)
    close = close_command(front, shift, [(front, 0), (back, 0)], "1000.00")
    assert post_close(pos, front, close).status_code == 201
    assert pos.post(SALES, headers=seller.headers, json=sale).status_code == 201
    path = f"{CUSTOMERS}/{account}/payments"
    assert pos.post(path, headers=seller.headers, json=payment).status_code == 201
    assert pos.post(path, headers=seller.headers, json=payment).status_code == 200
    assert balance(account) == 3000
    report = get_report(pos, front, shift)
    assert report["shift"]["expected_cash"] == "1000.00"
    assert report["totals"]["late_sales"] == "8000.00"
    with SessionLocal() as db:
        assert db.get(PosOperation, UUID(sale["operation_id"])).occurred_at == earlier
        moves = db.scalars(select(CreditMovement).where(CreditMovement.customer_id == account)).all()
        assert len(moves) == 2 and all(m.offline and m.after_close for m in moves)


def test_offline_does_not_bypass_shift_or_future_check(pos, desks, identities):
    shift = open_desk(pos, desks[0])
    account = person()
    for desk, status in ((desks[2], 404), (desks[0], 409)):
        seller = seller_desk(pos, desk, identities[2], "fiados")
        command = fiado(seller, shift, account) | {"offline": True, "occurred_at": (utcnow() + timedelta(days=1)).isoformat()}
        assert pos.post(SALES, headers=seller.headers, json=command).status_code == status
    assert balance(account) == 0
