"""MOST-54: el fiado cuenta como venta del día y su cobro no se cuenta otra vez."""
from datetime import datetime, time
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.models.business import BusinessEntry
from app.models.mostral_pos import PosCreditMPPayment
from app.models.payment import Payment
from app.services import credits
from app.services.day_closing import approved_mp_total
from app.services.listings import business_today
from tests.test_business import values
from test_credit_accounts import add, balance, person
from test_migrations import migrate, scratch_database
from test_mostral_pos_access import identities, pos
from test_mostral_pos_cash import desks, open_desk, simultaneous
from test_mostral_pos_close import checkpoint, close_command, post_close
from test_mostral_pos_credit_payments import collection, fiado
from test_mostral_pos_credits import CUSTOMERS
from test_mostral_pos_sales import SALES, seller_desk


def mp_payment(reference, amount):
    with SessionLocal() as db:
        db.add(Payment(id_payment_mp=reference, status="approved", registered_arca=False, mont=Decimal(amount),
                       date_approved=datetime.combine(business_today(), time(12)), raw_json={"currency_id": "ARS"}))
        db.commit()


def by_mp(desk, shift, account, reference, amount):
    return collection(desk, shift, account, amount=amount, payments=[
        {"method": "mercado_pago", "status": "confirmed", "amount": amount, "confirmation_reference": reference}])


def test_credit_counts_once_when_sold_and_not_when_collected(pos, desks, identities, client):
    desk = desks[2]
    shift = open_desk(pos, desk)
    seller = seller_desk(pos, desk, identities[2], "fiados")
    account = person("Cuenta Venta Ficticia")
    add(account, amount="700")
    removed = add(account, amount="300")
    with SessionLocal() as db:
        version = credits.customer(db, account).version
        credits.reverse_movement(db, removed, {"entry_key": "10000000-0000-4000-8000-0000000000aa",
                                               "version": version, "reason": "Error"})
    assert pos.post(SALES, headers=seller.headers, json=fiado(seller, shift, account)).status_code == 201
    mp_payment("1001", "5000")
    mp_payment("1002", "2500")
    path = f"{CUSTOMERS}/{account}/payments"
    command = by_mp(seller, shift, account, "1001", "5000.00")
    send = lambda: pos.post(path, headers=seller.headers, json=command)
    assert sorted(r.status_code for r in simultaneous(send, send)) == [200, 201]
    assert balance(account) == 3700
    # La misma acreditación no paga dos veces, ni con otro importe.
    for reference, amount, status in (("1001", "3000.00", 422), ("1002", "2000.00", 422), ("9999", "2500.00", 422)):
        assert pos.post(path, headers=seller.headers,
                        json=by_mp(seller, shift, account, reference, amount)).status_code == status
    mp_payment("1003", "1000")
    second = by_mp(seller, shift, account, "1003", "1000.00")
    assert pos.post(path, headers=seller.headers, json=second).status_code == 201
    repeated = by_mp(seller, shift, account, "1003", "1000.00")
    assert pos.post(path, headers=seller.headers, json=repeated).status_code == 409
    checkpoint(pos, desk, shift, last=1)
    assert post_close(pos, desk, close_command(desk, shift, [(desk, 1)])).status_code == 201

    today = business_today()
    with SessionLocal() as db:
        assert len(db.scalars(select(PosCreditMPPayment)).all()) == 2
        assert approved_mp_total(db, today) == 2500
    data = client.get(f"/business/sales/suggestion?date={today}").json()
    assert (data["total"], data["credit"], data["mostral"]["cash"]) == ("2500", "8700", "0")
    assert "Mostral $ 8.000 y cargado en Fiados $ 700" in data["credit_lines"][0]
    assert "$ 6.000: ya descontados" in data["credit_lines"][1]
    form = client.get(f"/business/entries/new?kind=sale&entry_date={today}")
    assert "ya descontados" in form.text and 'value="8700"' in form.text


def test_daily_sale_stores_credit_and_old_forms_keep_it(client):
    data = values(cash_amount="100", mp_amount="20", credit_amount="30")
    assert client.post("/business/entries/new", data=data).status_code == 200
    with SessionLocal() as db:
        row = db.scalar(select(BusinessEntry))
        assert (row.amount, row.credit_amount) == (150, 30)
        identifier = row.id
    old = {key: value for key, value in data.items() if key != "credit_amount"} | {"version": "1", "cash_amount": "200"}
    assert client.post(f"/business/entries/{identifier}", data=old).status_code == 200
    with SessionLocal() as db:
        assert (db.get(BusinessEntry, identifier).amount, db.get(BusinessEntry, identifier).credit_amount) == (250, 30)
    only_credit = values(cash_amount="", mp_amount="", credit_amount="40", entry_date="2026-02-03")
    assert client.post("/business/entries/new", data=only_credit).status_code == 200
    assert "<th>Fiado</th>" in client.get("/business?kind=sale").text
    assert 'data-metric="sale_credit"' in client.get("/dashboard").text


def test_migration_keeps_sales_and_refuses_to_lose_credit(scratch_database):
    before, after = "0053_offline_credit", "0054_credit_daily_sale"
    migrate(scratch_database, before)
    with scratch_database.begin() as db:
        db.execute(text("""INSERT INTO business_entries(entry_key,kind,entry_date,amount,cash_amount,mp_amount,
            description,origin,active,version,created_at)
            VALUES ('SIM-54','sale','2026-01-01',120,100,20,'','manual',true,1,now())"""))
    migrate(scratch_database, after)
    migrate(scratch_database, before, downgrade=True)
    migrate(scratch_database, after)
    with scratch_database.begin() as db:
        assert db.execute(text("SELECT amount, credit_amount FROM business_entries")).one() == (120, None)
        db.execute(text("UPDATE business_entries SET credit_amount=30, amount=150"))
    with pytest.raises(RuntimeError, match="fiado"):
        migrate(scratch_database, before, downgrade=True)
