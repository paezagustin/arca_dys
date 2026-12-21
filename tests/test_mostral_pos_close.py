from decimal import Decimal
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.main import app
from app.models.billing import utcnow
from app.models.business import BusinessEntry
from app.models.mostral_pos import PosCashClosure, PosLateSale, PosOperation, PosSale
from test_credit_accounts import person
from test_mostral_pos_access import identities, pos
from test_mostral_pos_cash import OPERATIONS, SHIFTS, desks, open_desk, post_movement, simultaneous
from test_mostral_pos_credit_payments import cash, collection, fiado
from test_mostral_pos_credits import CUSTOMERS
from test_mostral_pos_sales import SALES, expected_cash, sale, seller_desk


def checkpoint(pos, desk, shift, last=0, pending=0):
    command = desk.command(shift_id=shift, occurred_at=utcnow().isoformat(), last_sale_seq=last,
                           pending_operations=pending)
    response = pos.post(f"{SHIFTS}/{shift}/checkpoints", headers=desk.headers, json=command)
    assert response.status_code == 201, response.json()
    return command, response.json()


def close_command(desk, shift, stations, amount="234500.00"):
    return desk.command(shift_id=shift, occurred_at=utcnow().isoformat(), counted_cash=amount,
                        stations=[{"station_id": str(member.station[0]), "last_sale_seq": last}
                                  for member, last in stations])


def post_close(pos, desk, command):
    return pos.post(f"{SHIFTS}/{command['shift_id']}/close", headers=desk.headers, json=command)


def get_report(pos, desk, shift):
    result = pos.get(f"{SHIFTS}/{shift}/report", headers=desk.headers)
    assert result.status_code == 200, result.json()
    return result.json()


def test_close_shared_drawer_and_report_cash_debt_and_exact_count(pos, desks, identities, client):
    front, back, side = desks
    shift = open_desk(pos, front, "50000.00")
    other = open_desk(pos, side, "123.45")
    seller, collector = [seller_desk(pos, desk, identities[2], "fiados") for desk in (front, back)]
    account = person("Cuenta ficticia")
    first = sale(seller, shift, total="250000.00",
                 lines=[{"kind": "open", "description": "Venta ficticia", "category": "Cotillón", "amount": "250000.00"}],
                 payments=[cash("250000.00", tendered="260000.00", change="10000.00")])
    assert pos.post(SALES, headers=seller.headers, json=first).status_code == 201
    with SessionLocal.begin() as db:
        expense = BusinessEntry(entry_key="proveedor-ficticio", kind="expense", expense_type="white",
                                entry_date=utcnow().date(), amount=Decimal("45000.00"), description="Proveedor ficticio")
        db.add(expense)
        db.flush()
        expense_id = expense.id
    assert post_movement(pos, front, front.movement(shift, kind="withdrawal", amount="45000.00",
                                                   expense_id=expense_id)).status_code == 201
    assert post_movement(pos, back, back.movement(shift, kind="withdrawal", amount="20000.00")).status_code == 201
    assert expected_cash(pos, back, shift) == "235000.00"
    assert pos.post(SALES, headers=collector.headers, json=fiado(collector, shift, account)).status_code == 201
    assert expected_cash(pos, back, shift) == "235000.00"

    payment = collection(collector, shift, account, payments=[
        cash("1000.00"),
        {"method": "transfer", "status": "confirmed", "confirmation_reference": "ficticia", "amount": "4000.00"},
    ])
    assert pos.post(f"{CUSTOMERS}/{account}/payments", headers=collector.headers, json=payment).status_code == 201
    assert expected_cash(pos, front, shift) == "236000.00"
    assert post_movement(pos, front, front.movement(shift, kind="withdrawal", amount="1000.02")).status_code == 201
    assert post_movement(pos, back, back.movement(shift, amount="0.02")).status_code == 201
    checkpoint(pos, seller, shift, 1)
    checkpoint(pos, collector, shift, 1)
    command = close_command(front, shift, [(front, 1), (back, 1)])
    created = post_close(pos, front, command)
    assert created.status_code == 201, created.json()
    retry = post_close(pos, front, command)
    assert retry.status_code == 200 and retry.json() == created.json()
    assert pos.get(f"{OPERATIONS}/{command['operation_id']}", headers=front.headers).json() == created.json()
    assert created.json()["resource_id"] == shift
    report = get_report(pos, back, shift)
    assert report["shift"]["status"] == "closed"
    assert (report["shift"]["expected_cash"], report["shift"]["counted_cash"], report["shift"]["difference"]) == (
        "235000.00", "234500.00", "-500.00")
    assert report["totals"] == {
        "sales_net": "258000.00", "voids": "0.00", "returns": "0.00", "cash_refunds": "0.00",
        "mp_refunds": "0.00", "debt_reductions": "0.00", "cash_sales": "250000.00", "electronic_sales": "0.00",
        "new_debt": "8000.00", "debt_collections": "5000.00", "cash_collections": "1000.00",
        "electronic_collections": "4000.00", "deposits": "0.02", "withdrawals": "66000.02",
        "supplier_withdrawals": "45000.00", "late_sales": "0.00", "late_cash": "0.00",
    }
    by_station = {row["station_id"]: row for row in report["stations"]}
    assert by_station[str(front.station[0])]["totals"]["cash_sales"] == "250000.00"
    assert by_station[str(back.station[0])]["totals"]["new_debt"] == "8000.00"
    assert by_station[str(back.station[0])]["confirmed_sale_seq"] == 1
    by_operator = {row["operator_id"]: row for row in report["operators"]}
    assert by_operator[str(collector.operator)]["totals"]["debt_collections"] == "5000.00"
    assert by_operator[str(front.operator)]["totals"]["withdrawals"] == "66000.02"
    assert get_report(pos, side, other)["shift"]["expected_cash"] == "123.45"
    assert pos.get(f"{SHIFTS}/{shift}/report", headers=side.headers).status_code == 404
    assert pos.get(f"{SHIFTS}/{shift}/report", headers=seller.headers).status_code == 403
    assert client.get("/caja-mostral").status_code == 200
    view = client.get(f"/caja-mostral/{shift}")
    assert view.status_code == 200 and "−$ 500,00" in view.text and "Por operador" in view.text
    # MOST-37: el turno cerrado sugiere el efectivo vendido y deja el fiado y el contado aparte.
    day = report["shift"]["business_date"]
    assert f"/business/entries/new?kind=sale&amp;entry_date={day}" in view.text
    suggestion = client.get(f"/business/sales/suggestion?date={day}").json()
    assert suggestion["mostral"] == {"closed_shifts": 1, "open_shifts": 1, "cash": "250000", "net_cash": "250000",
                                     "cash_sales": "250000", "cash_refunds": "0", "new_debt": "8000",
                                     "counted_cash": "234500",
                                     "electronic_detail": "Transferencia $ 4.000 (total $ 4.000)"}
    form = client.get(f"/business/entries/new?kind=sale&entry_date={day}")
    assert 'name="cash_amount" type="text" inputmode="numeric" autocomplete="off" maxlength="21" value="250.000"' in form.text
    assert f'value="{day}"' in form.text and "Fiado del día $ 8.000: Mostral $ 8.000 y cargado en Fiados $ 0" in form.text and "1 turno abierto" in form.text
    assert "ventas en efectivo $ 250.000)." in form.text
    assert "devoluciones en efectivo" not in form.text
    assert suggestion["mostral"]["electronic_detail"] in form.text
    assert suggestion["total"] == "" and suggestion["credit"] == "8000"
    assert 'name="credit_amount" type="number" inputmode="numeric" step="1" min="0" value="8000"' in form.text
    assert any("Otros cobros de fiado $ 4.000" in line for line in suggestion["credit_lines"])
    stored = client.post("/business/entries/new", data={
        "csrf_token": client.headers["x-csrf-token"], "kind": "sale", "entry_date": day, "entry_key": str(uuid4()),
        "cash_amount": "250000", "mp_amount": "0"}, follow_redirects=False)
    assert stored.status_code == 303
    with SessionLocal() as db:
        entry = db.scalar(select(BusinessEntry).where(BusinessEntry.kind == "sale"))
        assert (entry.cash_amount, entry.amount) == (Decimal("250000.00"), Decimal("250000.00"))
    assert f"/business/entries/{entry.id}" in client.get(f"/caja-mostral/{shift}").text
    with TestClient(app) as anonymous:
        assert anonymous.get(f"/caja-mostral/{shift}", follow_redirects=False).status_code == 303


def test_offline_station_pending_queue_gap_and_new_activity_block_close(pos, desks, identities):
    front, back, side = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, back, identities[2])
    absent = close_command(front, shift, [(front, 0)])
    assert post_close(pos, front, absent).json()["code"] == "reconciliation_required"
    checkpoint(pos, front, shift)
    close = close_command(front, shift, [(front, 0), (back, 2)])
    assert post_close(pos, front, close).status_code == 409
    assert post_close(pos, side, close_command(side, shift, [(front, 0), (back, 2)])).status_code == 404
    assert post_close(pos, seller, close_command(seller, shift, [(front, 0), (back, 2)])).status_code == 403
    pending, receipt = checkpoint(pos, seller, shift, last=2, pending=1)
    assert pos.get(f"{OPERATIONS}/{pending['operation_id']}", headers=seller.headers).json() == receipt
    assert post_close(pos, front, close).status_code == 409
    assert pos.post(SALES, headers=seller.headers, json=sale(seller, shift, station_sale_seq=2)).status_code == 201
    checkpoint(pos, seller, shift, 2)
    by_station = {row["station_id"]: row for row in get_report(pos, front, shift)["stations"]}
    assert by_station[str(back.station[0])]["sequence_has_gaps"]
    assert post_close(pos, front, close).status_code == 409
    assert pos.post(SALES, headers=seller.headers, json=sale(seller, shift)).status_code == 201
    assert post_close(pos, front, close).status_code == 409
    checkpoint(pos, seller, shift, 2)
    assert post_movement(pos, back, back.movement(shift)).status_code == 201
    assert post_close(pos, front, close).status_code == 409
    checkpoint(pos, seller, shift, 2)
    # Replaying an older report cannot replace the current attestation.
    assert pos.post(f"{SHIFTS}/{shift}/checkpoints", headers=seller.headers, json=pending).status_code == 200
    assert post_close(pos, front, close).status_code == 201


def test_double_close_different_ids_keeps_exactly_one_closure(pos, desks):
    front, back, _ = desks
    shift = open_desk(pos, front)
    for desk in (front, back):
        checkpoint(pos, desk, shift)
    commands = [close_command(desk, shift, [(front, 0), (back, 0)]) for desk in (front, back)]
    results = simultaneous(lambda: post_close(pos, front, commands[0]), lambda: post_close(pos, back, commands[1]))
    assert sorted(result.status_code for result in results) == [201, 409]
    winner = next(i for i, result in enumerate(results) if result.status_code == 201)
    assert results[1 - winner].json()["code"] == "shift_conflict"
    with SessionLocal() as db:
        assert db.get(PosCashClosure, UUID(shift)).operation_id == UUID(commands[winner]["operation_id"])
        assert db.get(PosOperation, UUID(commands[1 - winner]["operation_id"])) is None


def test_late_sale_is_preserved_and_explicitly_reconciled_with_frozen_count(pos, desks, identities, client):
    front, back, _ = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, back, identities[2])
    late = sale(seller, shift)
    checkpoint(pos, front, shift)
    checkpoint(pos, seller, shift)
    assert post_close(pos, front, close_command(front, shift, [(front, 0), (back, 0)], "1000.00")).status_code == 201
    newer_shift = open_desk(pos, front, "25.00")
    for _ in range(2):
        accepted = pos.post(SALES, headers=seller.headers, json=late)
        assert accepted.status_code == 409 and accepted.json()["code"] == "reconciliation_required"
    assert pos.post(SALES, headers=seller.headers, json=late | {"catalog_revision": "other"}).json()[
        "code"] == "operation_id_conflict"
    operation_id = late["operation_id"]
    assert pos.get(f"{OPERATIONS}/{operation_id}", headers=seller.headers).status_code == 404
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(PosLateSale)) == 1
        assert db.get(PosSale, UUID(operation_id)) is None
    web = f"/caja-mostral/{shift}"
    path = web + f"/ventas-tardias/{operation_id}"
    assert operation_id in client.get(web).text
    csrf = client.headers.pop("x-csrf-token")
    assert client.post(path, data={"note": "Revisé el ticket"}).status_code == 403
    client.headers["x-csrf-token"] = csrf
    assert client.post(path, data={"note": "   "}).status_code == 422
    for _ in range(2):
        assert client.post(path, data={"note": "Revisé el ticket"}, follow_redirects=False).status_code == 303
    confirmed = pos.get(f"{OPERATIONS}/{operation_id}", headers=seller.headers)
    assert confirmed.status_code == 200
    assert pos.post(SALES, headers=seller.headers, json=late).json() == confirmed.json()
    report = get_report(pos, front, shift)
    assert report["pending_late_sales"] == 0
    assert report["totals"]["sales_net"] == report["totals"]["late_cash"] == "400.03"
    assert report["shift"]["expected_cash"] == report["shift"]["counted_cash"] == "1000.00"
    assert report["shift"]["status"] == "closed" and report["shift"]["difference"] == "0.00"
    assert expected_cash(pos, front, newer_shift) == "25.00"
    with SessionLocal() as db:
        stored = db.get(PosLateSale, UUID(operation_id))
        assert stored.resolved_by is not None and stored.resolution_note == "Revisé el ticket"
        assert db.scalar(select(func.count()).select_from(PosSale)) == 1


def test_electronic_detail_by_method():
    from app.api.business import electronic_detail
    from app.services.day_closing import MostralDay

    summary = MostralDay(2, 0, Decimal(0), Decimal(0), Decimal(0), Decimal(0), (
        ("Transferencia", Decimal(100)), ("Débito", Decimal(200)),
        ("Crédito", Decimal(300)), ("Mercado Pago", Decimal(400)),
    ))
    assert electronic_detail(summary) == (
        "Transferencia $ 100 · Débito $ 200 · Crédito $ 300 · Mercado Pago $ 400 (total $ 1.000)"
    )
