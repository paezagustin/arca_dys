from datetime import timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.main import app
from app.models.billing import utcnow
from app.models.credits import CreditMovement
from app.models.mostral_pos import PosCashMovement, PosCreditPayment, PosOperation, PosSale
from app.services import mostral_pos_cash, mostral_pos_credits
from app.services.mostral_pos_access import Permission, provision_operator, update_operator
from test_credit_accounts import add, balance, person
from test_credit_updates import change_values
from test_mostral_pos_access import PASSWORD, credentials, identities, pos, token
from test_mostral_pos_cash import OPERATIONS, desks, open_desk, simultaneous
from test_mostral_pos_credits import CUSTOMERS
from test_mostral_pos_sales import SALES, expected_cash, sale, seller_desk


def cash(amount, *, tendered=None, change="0.00"):
    return {"method": "cash", "amount": amount, "tendered": tendered or amount, "change": change}


def fiado(desk, shift, account, *, amount="8000.00", payments=None):
    return sale(desk, shift, customer_id=account, total=amount,
                lines=[{"kind": "open", "description": "Compra ficticia", "category": "Cotillón", "amount": amount}],
                payments=payments or [{"method": "on_account", "amount": amount}])


def collection(desk, shift, account, *, amount="5000.00", payments=None):
    return desk.command(shift_id=shift, customer_id=account, occurred_at=utcnow().isoformat(),
                        amount=amount, payments=payments or [cash(amount)])


def test_purchase_and_partial_payment_are_shared_and_idempotent(pos, desks, identities, client):
    front, back, _ = desks
    shift = open_desk(pos, front)
    seller, collector = [seller_desk(pos, desk, identities[2], "fiados") for desk in (front, back)]
    account = person("Cuenta Pos Ficticia")
    account_path = f"{CUSTOMERS}/{account}"
    payment_path = account_path + "/payments"
    original = add(account, amount="15.000")
    purchase, payment = fiado(seller, shift, account), collection(collector, shift, account)
    posts = [(SALES, seller, purchase), (payment_path, collector, payment)]
    created = simultaneous(*(lambda path=path, desk=desk, command=command:
                             pos.post(path, headers=desk.headers, json=command) for path, desk, command in posts))
    assert [r.status_code for r in created] == [201, 201]
    for (path, desk, command), response in zip(posts, created, strict=True):
        renewed = seller_desk(pos, desk, identities[2], "fiados")
        recovered = pos.get(f"{OPERATIONS}/{command['operation_id']}", headers=renewed.headers)
        assert recovered.status_code == 200 and recovered.json() == response.json()
        retry = pos.post(path, headers=renewed.headers, json=command)
        assert retry.status_code == 200 and retry.json() == recovered.json()

    for desk in (seller, collector):
        assert pos.get(account_path, headers=desk.headers).json()["balance"] == "18000.00"
        assert expected_cash(pos, desk, shift) == "6000.00"
    payment_id = created[1].json()["resource_id"]
    assert type(payment_id) is int
    sale_id = purchase["operation_id"]
    movement_id = pos.get(f"{SALES}/{sale_id}", headers=seller.headers).json()["credit_movement_id"]
    moves = pos.get(account_path + "/movements", headers=collector.headers).json()["items"]
    assert {m["movement_id"]: (m["delta"], m["operation_id"], m["sale_id"]) for m in moves} == {
        original: ("15000.00", None, None),
        movement_id: ("8000.00", sale_id, sale_id),
        payment_id: ("-5000.00", payment["operation_id"], None),
    }
    web = client.get(f"/fiados/{account}")
    assert web.context["balance"] == 18000 and "$ 18.000" in web.text
    assert web.text.count("Mostral POS") == 2
    assert f"/fiados/movimientos/{original}/editar" in web.text
    for linked_id in (payment_id, movement_id):
        values = change_values(linked_id) | {"reason": "Corrección ficticia"}
        for action in ("editar", "eliminar", "anular"):
            path = f"/fiados/movimientos/{linked_id}/{action}"
            assert path not in web.text
            assert client.get(path).status_code == 409
            assert client.post(path, data=values).status_code == 409
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(PosSale)) == 1
        assert db.scalar(select(func.count()).select_from(PosCreditPayment)) == 1
        assert db.scalar(select(func.count()).select_from(PosCashMovement)) == 0
        with pytest.raises(IntegrityError, match="Conservar el movimiento original"):
            db.execute(text("""UPDATE credit_movements SET observation='cambio', version=version+1,
                change_key='correccion-ficticia', change_hash='huella', changed_by='Prueba'
                WHERE id=:id"""), {"id": movement_id})
        db.rollback()
        with pytest.raises(IntegrityError, match="anulación debe registrarse"):
            db.execute(text("""INSERT INTO credit_movements
                (customer_id, account_seq, entry_key, payload_hash, kind, delta, entry_date, reversal_of, actor)
                SELECT customer_id, 99, 'test', payload_hash, 'reversal', -delta, entry_date, id, 'Prueba'
                FROM credit_movements WHERE id=:id"""), {"id": movement_id})


def test_mixed_sale_and_collection_require_exact_independent_evidence(pos, desks, identities, monkeypatch):
    front = desks[0]
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2], "fiados")
    account = person()
    electronic = {"method": "transfer", "amount": "15000.00", "status": "confirmed",
                  "confirmation_reference": "evidencia-venta-ficticia"}
    purchase = fiado(seller, shift, account, amount="30000.00",
                     payments=[cash("10000.00", tendered="12000.00", change="2000.00"), electronic,
                               {"method": "on_account", "amount": "5000.00"}])
    absent = pos.post(SALES, headers=seller.headers, json=purchase)
    assert (absent.status_code, absent.json()["code"]) == (422, "electronic_unverified")
    evidence = {("transfer", "evidencia-venta-ficticia"): Decimal("14999.00"),
                ("debit", "evidencia-abono-ficticio"): Decimal("3500.00")}
    monkeypatch.setattr(mostral_pos_cash, "verified_electronic_amount", lambda _db, method, ref: evidence.get((method, ref)))
    assert pos.post(SALES, headers=seller.headers, json=purchase).json()["code"] == "electronic_unverified"
    assert expected_cash(pos, seller, shift) == "1000.00" and balance(account) == 0
    evidence[("transfer", "evidencia-venta-ficticia")] = Decimal("15000.00")
    accepted = pos.post(SALES, headers=seller.headers, json=purchase)
    assert accepted.status_code == 201, accepted.json()
    assert expected_cash(pos, seller, shift) == "11000.00" and balance(account) == 5000

    collection_parts = [cash("500.00", tendered="800.00", change="300.00"),
                        {"method": "debit", "amount": "3500.00", "status": "confirmed",
                         "confirmation_reference": "evidencia-abono-ficticio"}]
    payment = collection(seller, shift, account, amount="4000.00", payments=collection_parts)
    path = f"{CUSTOMERS}/{account}/payments"
    assert pos.post(path, headers=seller.headers, json=payment).status_code == 201
    assert expected_cash(pos, seller, shift) == "11500.00" and balance(account) == 1000
    with SessionLocal() as db:
        sold = db.scalars(select(PosSale)).one()
        assert (sold.total, sold.cash_amount) == (30000, 10000)
        assert sold.snapshot["payments"] == purchase["payments"]
        paid = db.scalars(select(PosCreditPayment)).one()
        assert (paid.amount, paid.cash_amount) == (4000, 500)
        assert paid.snapshot["payments"] == collection_parts


def test_account_lock_serializes_collections_across_drawers(pos, desks, identities):
    front, _, side = desks
    account = person()
    add(account, amount="8000")
    path = f"{CUSTOMERS}/{account}/payments"
    shifts = [open_desk(pos, desk) for desk in (front, side)]
    collectors = [seller_desk(pos, desk, identities[2], "fiados") for desk in (front, side)]
    commands = [collection(desk, shift, account) for desk, shift in zip(collectors, shifts, strict=True)]
    responses = simultaneous(*(lambda desk=desk, command=command: pos.post(path, headers=desk.headers, json=command)
                               for desk, command in zip(collectors, commands, strict=True)))
    assert {response.status_code for response in responses} == {201, 422}
    loser = next(i for i, response in enumerate(responses) if response.status_code == 422)
    assert responses[loser].json()["code"] == "insufficient_balance"
    assert balance(account) == 3000
    assert expected_cash(pos, collectors[loser], shifts[loser]) == "1000.00"
    assert expected_cash(pos, collectors[1 - loser], shifts[1 - loser]) == "6000.00"
    assert pos.get(f"{OPERATIONS}/{commands[loser]['operation_id']}", headers=collectors[loser].headers).status_code == 404


def test_account_failure_reverts_sale_and_cash_even_after_flush(pos, desks, identities, monkeypatch):
    front = desks[0]
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2], "fiados")
    missing = fiado(seller, shift, 999)
    assert pos.post(SALES, headers=seller.headers, json=missing).status_code == 404
    account = person()
    add(account, amount="15000")
    purchase = fiado(seller, shift, account, amount="9000.00",
                     payments=[cash("1000.00"), {"method": "on_account", "amount": "8000.00"}])
    payment = collection(seller, shift, account)
    record = mostral_pos_credits.credits.record_locked_movement

    def fail_after_account_write(db, *args, **kwargs):
        record(db, *args, **kwargs)
        db.execute(text("SELECT 1 / 0"))

    with monkeypatch.context() as failure:
        failure.setattr(mostral_pos_credits.credits, "record_locked_movement", fail_after_account_write)
        with TestClient(app, base_url="https://pos.test", client=("192.168.50.20", 31000),
                        raise_server_exceptions=False) as failing:
            for path, command in ((SALES, purchase), (f"{CUSTOMERS}/{account}/payments", payment)):
                error = failing.post(path, headers=seller.headers, json=command)
                assert (error.status_code, error.json()["code"]) == (503, "temporarily_unavailable")
    with SessionLocal() as db:
        for command in (missing, purchase, payment):
            assert db.get(PosOperation, UUID(command["operation_id"])) is None
        assert db.scalar(select(func.count()).select_from(PosSale)) == 0
        assert db.scalar(select(func.count()).select_from(PosCreditPayment)) == 0
        assert db.scalar(select(func.count()).select_from(CreditMovement)) == 1
    assert balance(account) == 15000 and expected_cash(pos, seller, shift) == "1000.00"
    assert pos.post(SALES, headers=seller.headers, json=purchase).status_code == 201


def test_credit_write_and_recovery_permissions(pos, desks, identities):
    front, _, outside = desks
    shift = open_desk(pos, front)
    account = person()
    seller = seller_desk(pos, front, identities[2], "fiados")
    cash_seller = seller_desk(pos, front, identities[2])
    assert pos.post(SALES, headers=cash_seller.headers,
                    json=fiado(cash_seller, shift, account)).status_code == 403
    purchase = fiado(seller, shift, account)
    assert pos.post(SALES, headers=seller.headers, json=purchase).status_code == 201
    with SessionLocal() as db:
        update_operator(db, seller.operator, permissions=[Permission.SELL])
        collector_id = provision_operator(db, username="cobranza", password=PASSWORD,
                                          permissions=[Permission.COLLECT_CREDIT])
    seller = seller_desk(pos, front, identities[2], "fiados")
    for path in (f"{SALES}/{purchase['operation_id']}", f"{OPERATIONS}/{purchase['operation_id']}"):
        assert pos.get(path, headers=seller.headers).status_code == 403
    assert pos.post(SALES, headers=seller.headers, json=purchase).status_code == 403
    path = f"{CUSTOMERS}/{account}/payments"
    assert pos.post(path, headers=seller.headers, json=collection(seller, shift, account)).status_code == 403

    front, outside = [seller_desk(pos, desk, {"cobranza": collector_id}, "cobranza") for desk in (front, outside)]
    command = collection(front, shift, account)
    assert pos.post(path, headers=front.headers, json=command | {"customer_id": account + 1}).status_code == 422
    assert pos.post(path, headers=outside.headers, json=collection(outside, shift, account)).status_code == 404
    late = pos.post(path, headers=front.headers, json=command | {"occurred_at": (utcnow() + timedelta(days=1)).isoformat()})
    assert (late.status_code, late.json()["code"]) == (409, "reconciliation_required")
    accepted = pos.post(path, headers=front.headers, json=command)
    assert accepted.status_code == 201, accepted.json()
    assert expected_cash(pos, front, shift) == "6000.00"
    receipt = f"{OPERATIONS}/{command['operation_id']}"
    assert pos.get(receipt, headers=front.headers).json() == accepted.json()
    assert pos.get(receipt, headers=outside.headers).status_code == 404
    assert pos.get(receipt, headers=seller.headers).status_code == 404
