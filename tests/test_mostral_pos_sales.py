from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.api import mostral_pos
from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.main import app
from app.models.billing import utcnow
from app.models.mostral_pos import PosCashMovement, PosCashShift, PosOperation, PosSale
from app.services import mostral_pos_cash
from test_mostral_pos_access import credentials, identities, pos, token
from test_mostral_pos_cash import OPERATIONS, SHIFTS, desks, open_desk, simultaneous

SALES = PREFIX + "/sales"


def seller_desk(pos, desk, operators, username="vendedor"):
    return replace(desk, operator=operators[username], headers=credentials(desk.station, token(pos, desk.station, username)))


def sale(seller, shift, **changes):
    return seller.command(**{
        "shift_id": shift, "occurred_at": utcnow().isoformat(), "station_sale_seq": 1,
        "catalog_revision": "0007", "currency": "ARS", "total": "400.03",
        "lines": [
            {"kind": "weight", "presentation_id": "00012", "description": "Chocolate suelto",
             "net_grams": 150, "price_basis_grams": 100, "reference_price": "100.01", "amount": "150.02"},
            {"kind": "unit", "presentation_id": "00030", "description": "Bolsas, paquete",
             "units": 2, "reference_price": "100.00", "amount": "200.00"},
            {"kind": "open", "category": "Cotillón", "description": "Venta rápida", "amount": "50.01"},
        ],
        "payments": [{"method": "cash", "amount": "400.03", "tendered": "500.00", "change": "99.97"}],
        **changes,
    })


def expected_cash(pos, desk, shift):
    response = pos.get(f"{SHIFTS}/{shift}", headers=desk.headers)
    assert response.status_code == 200, response.json()
    return response.json()["expected_cash"]


def test_simultaneous_sale_and_recovery_after_lost_response(pos, desks, identities):
    front, back, side = desks
    shift = open_desk(pos, front)
    separate_shift = open_desk(pos, side)
    seller = seller_desk(pos, front, identities[2])
    command = sale(seller, shift)
    path = f"{OPERATIONS}/{command['operation_id']}"
    first, second = simultaneous(*(lambda: pos.post(SALES, headers=seller.headers, json=command) for _ in range(2)))
    assert {first.status_code, second.status_code} == {200, 201}
    # Ignore the POST bodies until the accepted response has been recovered with a new session.
    renewed = seller_desk(pos, front, identities[2])
    recovered = pos.get(path, headers=renewed.headers)
    assert recovered.status_code == 200
    assert recovered.json() == first.json() == second.json()
    recovered_id = recovered.json()["resource_id"]
    assert recovered_id == command["operation_id"]
    different = deepcopy(command)
    different["lines"][0]["description"] = "Otro producto"
    conflict = pos.post(SALES, headers=renewed.headers, json=different)
    assert conflict.status_code == 409 and conflict.json()["code"] == "operation_id_conflict"
    record = pos.get(f"{SALES}/{recovered_id}", headers=renewed.headers).json()
    assert record["received_at"] == recovered.json()["received_at"]
    assert record["credit_movement_id"] is None
    assert record["sale"] == command | {"customer_id": None, "occurred_at": command["occurred_at"].replace("+00:00", "Z")}
    assert expected_cash(pos, back, shift) == "1400.03"
    assert expected_cash(pos, side, separate_shift) == "1000.00"
    with SessionLocal() as db:
        stored = db.scalars(select(PosSale)).one()
        assert stored.id == UUID(recovered_id) and stored.total == stored.cash_amount == Decimal("400.03")
        assert db.scalar(select(func.count()).select_from(PosCashMovement)) == 0


def test_sale_sequence_is_unique_per_station_and_preserves_catalog_snapshots(pos, desks, identities):
    front, back, _ = desks
    shift = open_desk(pos, front)
    first = seller_desk(pos, front, identities[2])
    second = seller_desk(pos, back, identities[2])
    original = sale(first, shift)
    repeated_seq = original | {"operation_id": str(uuid4())}
    results = simultaneous(lambda: pos.post(SALES, headers=first.headers, json=original),
                           lambda: pos.post(SALES, headers=first.headers, json=repeated_seq))
    assert sorted(result.status_code for result in results) == [201, 409]
    negative = next(result for result in results if result.status_code == 409)
    assert negative.json()["code"] == "reconciliation_required"
    sale_id = next(result for result in results if result.status_code == 201).json()["resource_id"]

    # The client now has a newer catalog price for the same presentation.
    updated = sale(second, shift, catalog_revision="0008", total="425.03")
    updated["lines"][1].update(description="Paquete actualizado", reference_price="112.50", amount="225.00")
    updated["payments"][0].update(amount="425.03", change="74.97")
    assert pos.post(SALES, headers=second.headers, json=updated).status_code == 201
    historical = pos.get(f"{SALES}/{sale_id}", headers=first.headers).json()["sale"]
    assert historical["catalog_revision"] == "0007"
    assert historical["lines"] == original["lines"] and historical["payments"] == original["payments"]
    assert expected_cash(pos, second, shift) == "1825.06"


def test_sale_rolls_back_receipt_snapshot_and_cash_on_database_failure(pos, desks, identities, monkeypatch):
    front = desks[0]
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2])
    command = sale(seller, shift)
    apply = mostral_pos.record_sale

    def fail_after_insert(db, *args):
        apply(db, *args)
        db.flush()
        db.execute(text("SELECT 1 / 0"))

    with monkeypatch.context() as failure:
        failure.setattr(mostral_pos, "record_sale", fail_after_insert)
        with TestClient(app, base_url="https://pos.test", client=("192.168.50.20", 31000),
                        raise_server_exceptions=False) as failing:
            response = failing.post(SALES, headers=seller.headers, json=command)
    assert response.status_code == 503 and response.json()["code"] == "temporarily_unavailable"
    with SessionLocal() as db:
        operation_id = UUID(command["operation_id"])
        assert db.get(PosOperation, operation_id) is None and db.get(PosSale, operation_id) is None
    assert expected_cash(pos, front, shift) == "1000.00"
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 201
    assert expected_cash(pos, front, shift) == "1400.03"


@pytest.mark.parametrize("method,reference", [("transfer", ""), ("debit", "1234"), ("credit_card", "")])
def test_declared_sale(pos, desks, identities, method, reference):
    shift = open_desk(pos, desks[0])
    seller = seller_desk(pos, desks[0], identities[2])
    payment = dict(method=method, amount="200.00", status="declared", confirmation_reference=reference)
    command = sale(seller, shift, payments=[
        payment, dict(method="cash", amount="200.03", tendered="200.03", change="0.00")])
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 201
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 200
    with SessionLocal() as db:
        snapshot = db.get(PosSale, UUID(command["operation_id"])).snapshot
        assert snapshot["operator_id"] == command["operator_id"]
        assert snapshot["payments"][0] == payment


@pytest.mark.parametrize(("payments", "status", "code"), [
    ([{"method": "cash", "amount": "400.02", "tendered": "500.00", "change": "99.98"}], 422, "payment_total_mismatch"),
    ([{"method": "cash", "amount": "400.03", "tendered": "500.00", "change": "99.98"}], 422, "cash_change_mismatch"),
    ([{"method": "cash", "amount": "0.00", "tendered": "0.00", "change": "0.00"}], 422, "payment_total_mismatch"),
    ([{"method": "cash", "amount": "200.03", "tendered": "200.03", "change": "0.00"},
      {"method": "transfer", "amount": "200.00", "status": "pending", "confirmation_reference": "sim-1"}],
     422, "electronic_unverified"),
    ([{"method": "cash", "amount": "200.03", "tendered": "200.03", "change": "0.00"},
      {"method": "mercado_pago", "amount": "200.00", "status": "confirmed", "confirmation_reference": "12345"}],
     422, "electronic_unverified"),
    ([{"method": "cash", "amount": "200.03", "tendered": "200.03", "change": "0.00"},
      {"method": "on_account", "amount": "200.00"}], 404, "not_found"),
])
def test_invalid_or_unavailable_distributions_have_no_effect(pos, desks, identities, payments, status, code):
    front = desks[0]
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2], "fiados")
    command = sale(seller, shift, payments=payments, customer_id=1)
    response = pos.post(SALES, headers=seller.headers, json=command)
    assert response.status_code == status and response.json()["code"] == code
    assert pos.get(f"{OPERATIONS}/{command['operation_id']}", headers=seller.headers).status_code == 404
    assert expected_cash(pos, front, shift) == "1000.00"


def test_sale_permission_scope_time_and_replay_after_shift_closes(pos, desks, identities, monkeypatch):
    front, back, side = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2])
    shared_seller = seller_desk(pos, back, identities[2])
    outside_seller = seller_desk(pos, side, identities[2])
    command = sale(seller, shift)
    assert pos.post(SALES, headers=front.headers, json=command).status_code == 403
    assert pos.post(SALES, headers=shared_seller.headers, json=command).status_code == 403
    assert pos.post(SALES, headers=outside_seller.headers, json=sale(outside_seller, shift)).status_code == 404
    for time in (utcnow() - timedelta(days=1), utcnow() + timedelta(days=1)):
        # Cada rechazo queda registrado. No reutilizar su ID para otra hora.
        invalid = command | {"operation_id": str(uuid4()), "occurred_at": time.isoformat()}
        response = pos.post(SALES, headers=seller.headers, json=invalid)
        assert response.status_code == 409 and response.json()["code"] == "reconciliation_required"
    # A netbook clock a little ahead of the server is accepted.
    command["occurred_at"] = (utcnow() + timedelta(seconds=30)).isoformat()
    success = pos.post(SALES, headers=seller.headers, json=command)
    assert success.status_code == 201
    sale_id = command["operation_id"]
    assert pos.get(f"{SALES}/{sale_id}", headers=shared_seller.headers).status_code == 404
    other_operator = seller_desk(pos, front, identities[2], "fiados")
    assert pos.get(f"{OPERATIONS}/{sale_id}", headers=other_operator.headers).status_code == 404
    assert pos.get(f"{SALES}/{sale_id}", headers=other_operator.headers).status_code == 404

    # Advance across midnight and close the shift in the test DB. Replaying
    # still returns the original receipt. A new sale requires reconciliation.
    next_day = utcnow() + timedelta(days=1)
    with SessionLocal() as db:
        closed = db.get(PosCashShift, UUID(shift))
        business_date = closed.business_date.isoformat()
        closed.closed_at = next_day
        closed.counted_cash = Decimal("1400.03")
        db.commit()
    monkeypatch.setattr(mostral_pos_cash, "utcnow", lambda: next_day)
    local_time = datetime.fromisoformat(command["occurred_at"]).astimezone(mostral_pos_cash.BUENOS_AIRES)
    replay = pos.post(SALES, headers=seller.headers, json=command | {"occurred_at": local_time.isoformat()})
    assert replay.status_code == 200 and replay.json() == success.json()
    assert pos.get(f"{SALES}/{sale_id}", headers=seller.headers).json()["business_date"] == business_date
    late = pos.post(SALES, headers=seller.headers, json=sale(seller, shift, station_sale_seq=2))
    assert late.status_code == 409 and late.json()["code"] == "reconciliation_required"
