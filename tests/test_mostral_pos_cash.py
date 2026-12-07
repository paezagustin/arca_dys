from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.models.business import BusinessEntry
from app.models.mostral_pos import PosCashMovement, PosCashShift, PosCashShiftStation, PosOperation
from app.services import mostral_pos_cash
from app.services.mostral_pos_access import Permission, provision_operator, provision_station
from test_mostral_pos_access import PASSWORD, SESSION, credentials, identities, login, pos, token


SHIFTS = PREFIX + "/cash-shifts"
OPERATIONS = PREFIX + "/operations"


@dataclass
class Desk:
    station: tuple
    register: UUID
    operator: UUID
    headers: dict

    def command(self, **fields):
        return {"operation_id": str(uuid4()), "station_id": str(self.station[0]), "operator_id": str(self.operator),
                "occurred_at": "2026-12-07T15:30:00-03:00", **fields}

    def opening(self, amount="1000.00"):
        return self.command(cash_register_id=str(self.register), opening_cash=amount)

    def movement(self, shift, **fields):
        return self.command(**{"shift_id": shift, "kind": "deposit", "amount": "100.00",
                               "reason": "Prueba de caja", **fields})


@pytest.fixture
def desks(pos, identities):
    front, back, operators = identities
    with SessionLocal() as db:
        side = provision_station(db, name="Puesto del otro cajón")
        shared = mostral_pos_cash.create_cash_register(db, "Cajón común")
        separate = mostral_pos_cash.create_cash_register(db, "Cajón separado")
        for station, register in ((front, shared), (back, shared), (side, separate)):
            mostral_pos_cash.assign_station(db, station[0], register)
    return [Desk(station, register, operators["supervisor"], credentials(station, token(pos, station, "supervisor")))
            for station, register in ((front, shared), (back, shared), (side, separate))]


def open_desk(pos, desk, amount="1000.00"):
    response = pos.post(SHIFTS, headers=desk.headers, json=desk.opening(amount))
    assert response.status_code == 201, response.json()
    return response.json()["resource_id"]


def post_movement(pos, desk, command):
    return pos.post(f"{SHIFTS}/{command['shift_id']}/movements", headers=desk.headers, json=command)


def simultaneous(*actions):
    barrier = Barrier(len(actions), timeout=10)

    def run(action):
        barrier.wait()
        return action()

    with ThreadPoolExecutor(max_workers=len(actions)) as executor:
        results = [executor.submit(run, action) for action in actions]
        return [result.result(timeout=15) for result in results]


def test_concurrent_opening_shares_one_fund_and_a_separate_drawer_stays_isolated(pos, desks):
    front, back, side = desks
    first = front.opening("1000.00")
    second = back.opening("2000.00")
    before = pos.get(SESSION, headers=front.headers).json()
    assert before["cash_register_id"] == str(front.register) and before["active_cash_shift"] is None
    results = simultaneous(lambda: pos.post(SHIFTS, headers=front.headers, json=first),
                           lambda: pos.post(SHIFTS, headers=back.headers, json=second))
    assert sorted(response.status_code for response in results) == [201, 409]
    winner = next(i for i, response in enumerate(results) if response.status_code == 201)
    assert results[1 - winner].json()["code"] == "shift_conflict"
    receipt = results[winner].json()
    shift = receipt["resource_id"]
    side_shift = open_desk(pos, side, "3000.50")
    for desk in (front, back):
        session = pos.get(SESSION, headers=desk.headers).json()
        detail = pos.get(f"{SHIFTS}/{shift}", headers=desk.headers).json()
        assert detail["opening_cash"] == detail["expected_cash"] == (first, second)[winner]["opening_cash"]
        assert detail["counted_cash"] is None and detail["difference"] is None
        assert session["active_cash_shift"] == {field: detail[field] for field in ("shift_id", "opened_at", "business_date")}
    assert post_movement(pos, back, back.movement(shift, amount="0.01")).status_code == 201
    assert pos.get(f"{SHIFTS}/{side_shift}", headers=side.headers).json()["expected_cash"] == "3000.50"
    assert pos.get(f"{SHIFTS}/{side_shift}", headers=back.headers).status_code == 404
    assert post_movement(pos, side, side.movement(shift)).status_code == 404
    wrong_register = pos.post(SHIFTS, headers=side.headers, json=side.opening() | {"cash_register_id": str(front.register)})
    assert wrong_register.status_code == 403
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(PosCashShift)) == 2
        assert db.get(PosOperation, UUID(shift)).station_id == (front, back)[winner].station[0]
        assert db.get(PosOperation, UUID(shift)).operator_id == front.operator
        assert set(db.scalars(select(PosCashShiftStation.station_id).where(PosCashShiftStation.shift_id == UUID(shift)))) == {
            front.station[0], back.station[0],
        }
        assert db.get(PosOperation, UUID((first, second)[1 - winner]["operation_id"])) is None
        with pytest.raises(ValueError, match="sin turno abierto"):
            mostral_pos_cash.assign_station(db, back.station[0], side.register)


def test_concurrent_movements_replay_receipt_and_keep_exact_decimal_balance(pos, desks):
    front, back, _ = desks
    opening = front.opening("9999999999999999.99")
    created = pos.post(SHIFTS, headers=front.headers, json=opening)
    same_opening = pos.post(SHIFTS, headers=front.headers, json=opening)
    assert (created.status_code, same_opening.status_code) == (201, 200)
    assert same_opening.json() == created.json()
    shift = opening["operation_id"]
    command = back.movement(shift, amount="9999999999999999.99", reason="Fondo de cambio")
    results = simultaneous(lambda: post_movement(pos, back, command), lambda: post_movement(pos, back, command))
    assert sorted(response.status_code for response in results) == [200, 201]
    receipt_path = f"{OPERATIONS}/{command['operation_id']}"
    recovered = pos.get(receipt_path, headers=back.headers)
    assert recovered.status_code == 200
    assert recovered.json() == results[0].json() == results[1].json()
    equivalent = {**command, "occurred_at": "2026-12-07T18:30:00Z", "expense_id": None}
    assert post_movement(pos, back, equivalent).json() == recovered.json()
    assert pos.get(receipt_path, headers=front.headers).status_code == 404
    changed = post_movement(pos, back, command | {"amount": "2.00"})
    assert changed.status_code == 409 and changed.json()["code"] == "operation_id_conflict"
    cross_operation = pos.post(SHIFTS, headers=back.headers, json=back.opening() | {"operation_id": command["operation_id"]})
    assert cross_operation.status_code == 409 and cross_operation.json()["code"] == "operation_id_conflict"
    assert post_movement(pos, front, front.movement(shift, kind="withdrawal", amount="0.10")).status_code == 201
    assert pos.get(f"{SHIFTS}/{shift}", headers=front.headers).json()["expected_cash"] == "19999999999999999.88"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(PosCashMovement)) == 2
        deposit = db.get(PosCashMovement, UUID(command["operation_id"]))
        assert (deposit.amount, deposit.reason) == (Decimal(command["amount"]), "Fondo de cambio")


def test_cash_permissions_and_invalid_commands_leave_no_effect(pos, desks, identities):
    front, back, _ = desks
    _, _, operators = identities
    shift = open_desk(pos, front, "0.00")
    seller_headers = credentials(back.station, token(pos, back.station, "vendedor"))
    seller = Desk(back.station, back.register, operators["vendedor"], seller_headers)
    assert pos.post(SHIFTS, headers=seller.headers, json=seller.opening()).status_code == 403
    denied = post_movement(pos, seller, seller.movement(shift, kind="withdrawal"))
    assert denied.status_code == 403 and denied.json()["code"] == "forbidden"
    assert pos.get(f"{SHIFTS}/{shift}", headers=seller.headers).status_code == 200
    assert post_movement(pos, front, back.movement(shift)).status_code == 403
    assert post_movement(pos, Desk(front.station, front.register, front.operator, {}), front.movement(shift)).status_code == 401
    with SessionLocal() as db:
        provision_operator(db, username="consulta", password=PASSWORD, permissions=[Permission.READ_CREDIT])
    credit_only = login(pos, back.station, "consulta").json()
    assert credit_only["active_cash_shift"] is None and credit_only["cash_register_id"] is None
    denied_read = pos.get(f"{SHIFTS}/{shift}", headers=credentials(back.station, credit_only["operator_token"]))
    assert denied_read.status_code == 403
    valid = front.movement(shift)
    for changes, code in (({"amount": "0.00"}, "invalid_cash_movement"), ({"reason": "   "}, "invalid_cash_movement"),
                          ({"expense_id": 1}, "invalid_cash_movement"), ({"amount": 12.1}, "invalid_request"),
                          ({"occurred_at": "2026-12-07T15:30:00"}, "invalid_request"),
                          ({"occurred_at": "2026-12-07T23:55:00+24:00"}, "invalid_request"),
                          ({"extra": "dato"}, "invalid_request")):
        invalid = post_movement(pos, front, valid | changes)
        assert invalid.status_code == 422 and invalid.json()["code"] == code
    mismatch = pos.post(f"{SHIFTS}/{shift}/movements", headers=front.headers, json=valid | {"shift_id": str(uuid4())})
    assert mismatch.status_code == 422 and mismatch.json()["code"] == "invalid_request"
    assert pos.get(f"{OPERATIONS}/{valid['operation_id']}", headers=front.headers).status_code == 404
    assert pos.get(f"{SHIFTS}/{shift}", headers=front.headers).json()["expected_cash"] == "0.00"


def test_cash_session_and_business_date_survive_local_midnight(pos, desks, monkeypatch):
    front, back, side = desks
    opening = datetime(2026, 12, 8, 2, 59, 59, tzinfo=UTC)
    after_midnight = datetime(2026, 12, 8, 3, 0, tzinfo=UTC)
    monkeypatch.setattr(mostral_pos_cash, "utcnow", lambda: opening)
    shift = open_desk(pos, front)
    detail = pos.get(f"{SHIFTS}/{shift}", headers=back.headers).json()
    assert detail["opened_at"] == "2026-12-08T02:59:59Z"
    assert detail["business_date"] == "2026-12-07"
    monkeypatch.setattr(mostral_pos_cash, "utcnow", lambda: after_midnight)
    movement = back.movement(shift, occurred_at="2026-12-08T00:00:00-03:00")
    assert post_movement(pos, back, movement).status_code == 201
    conflict = pos.post(SHIFTS, headers=back.headers, json=back.opening())
    assert conflict.status_code == 409 and conflict.json()["code"] == "shift_conflict"
    seller = login(pos, back.station, "vendedor").json()
    assert seller["offline_cash"] is not None
    assert seller["active_cash_shift"]["shift_id"] == shift
    assert seller["active_cash_shift"]["business_date"] == "2026-12-07"
    assert pos.get(f"{SHIFTS}/{shift}", headers=front.headers).json()["expected_cash"] == "1100.00"
    other_shift = open_desk(pos, side)
    assert pos.get(f"{SHIFTS}/{other_shift}", headers=side.headers).json()["business_date"] == "2026-12-08"
    with SessionLocal.begin() as db:
        closed = db.get(PosCashShift, UUID(shift))
        closed.closed_at = after_midnight
        closed.counted_cash = Decimal("1100.00")
    assert post_movement(pos, back, movement).status_code == 200
    assert post_movement(pos, back, back.movement(shift)).json()["code"] == "shift_conflict"
    assert pos.get(SESSION, headers=back.headers).json()["active_cash_shift"] is None


def test_existing_expense_is_reconciled_at_most_once_across_drawers(pos, desks):
    front, _, side = desks
    first_shift, second_shift = open_desk(pos, front), open_desk(pos, side)
    with SessionLocal.begin() as db:
        expense = BusinessEntry(entry_key="simulated-gasto", kind="expense", expense_type="black",
                                entry_date=date(2026, 12, 7), amount=Decimal("200.17"), description="Flete ficticio")
        db.add(expense)
        db.flush()
        expense_id = expense.id
    command = front.movement(first_shift, kind="withdrawal", amount="200.17", expense_id=expense_id)
    wrong = post_movement(pos, front, command | {"amount": "200.16"})
    assert wrong.status_code == 409 and wrong.json()["code"] == "reconciliation_required"
    assert pos.get(f"{OPERATIONS}/{command['operation_id']}", headers=front.headers).status_code == 404
    duplicate = side.movement(second_shift, kind="withdrawal", amount="200.17", expense_id=expense_id)
    responses = simultaneous(lambda: post_movement(pos, front, command), lambda: post_movement(pos, side, duplicate))
    assert sorted(response.status_code for response in responses) == [201, 409]
    winner = next(i for i, response in enumerate(responses) if response.status_code == 201)
    assert responses[1 - winner].json()["code"] == "reconciliation_required"
    winning_desk, winning_command = ((front, command), (side, duplicate))[winner]
    assert post_movement(pos, winning_desk, winning_command).json() == responses[winner].json()
    for index, (desk, shift) in enumerate(((front, first_shift), (side, second_shift))):
        assert pos.get(f"{SHIFTS}/{shift}", headers=desk.headers).json()["expected_cash"] == (
            "799.83" if index == winner else "1000.00"
        )
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(BusinessEntry)) == 1
        original = db.get(BusinessEntry, expense_id)
        assert (original.amount, original.description, original.version, original.active) == (
            Decimal("200.17"), "Flete ficticio", 1, True,
        )
        logged = db.scalars(select(PosCashMovement).where(PosCashMovement.expense_id == expense_id)).one()
        assert str(logged.id) == winning_command["operation_id"]
