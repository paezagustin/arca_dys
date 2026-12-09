import json
from copy import deepcopy
from datetime import datetime, time, timedelta
from threading import Barrier
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.models.billing import utcnow
from app.models.credits import CreditMovement
from app.models.mostral_pos import PosCashShift, PosOperation, PosRecoveryImport, PosSale
from app.services import mostral_pos_recovery
from app.services.mostral_pos_cash import BUENOS_AIRES
from app.services.mostral_pos_recovery import PLAN_FORMAT, RecoveryError, import_plan, parse_plan
from test_mostral_pos_access import identities, pos  # noqa: F401
from test_mostral_pos_cash import OPERATIONS, desks, open_desk, simultaneous  # noqa: F401
from test_mostral_pos_credits import CUSTOMERS, person
from test_mostral_pos_sales import SALES, sale, seller_desk

WHO = dict(imported_by="Encargada de prueba", note="Copia restaurada ficticia")


def plan(desk, operations, *, shift_id, opened_at=None):
    return json.dumps({
        "format": PLAN_FORMAT, "cutoff": (utcnow() - timedelta(hours=3)).isoformat(),
        "shifts": {shift_id: {"cash_register_id": str(desk.register), "business_date": None,
                              "opened_at": opened_at}},
        "operations": [{"kind": "sale", "operation_id": op["operation_id"], "command": op} for op in operations],
    })


def counts():
    with SessionLocal() as db:
        return tuple(db.scalar(select(func.count()).select_from(model))
                     for model in (PosOperation, PosCashShift, PosSale, PosRecoveryImport))


def test_import_reopens_missing_shift_with_original_hours_and_is_idempotent(pos, desks, identities):
    front = desks[0]
    seller = seller_desk(pos, front, identities[2])
    shift_id = str(uuid4())
    hour_ago = utcnow() - timedelta(hours=1)
    first = sale(seller, shift_id, occurred_at=hour_ago.isoformat())
    second = sale(seller, shift_id, occurred_at=(hour_ago + timedelta(minutes=5)).isoformat(), station_sale_seq=2)
    raw = plan(front, [second, first], shift_id=shift_id)

    # The seller's current session started after both sales: the API rejects them.
    rejected = pos.post(SALES, headers=seller.headers, json=first)
    assert rejected.status_code == 404
    with SessionLocal() as db, pytest.raises(RecoveryError, match=shift_id):
        import_plan(db, raw, **WHO)
    assert counts() == (0, 0, 0, 0)

    with SessionLocal() as db:
        result = import_plan(db, raw, opening_cash={shift_id: "750"}, **WHO)
    assert result.as_dict() == {"shifts_reopened": 1, "imported": 2, "present": 0}
    with SessionLocal() as db:
        shift = db.get(PosCashShift, UUID(shift_id))
        assert shift.opening_cash == Decimal("750.00") and shift.opened_at <= hour_ago and shift.closed_at is None
        assert [row.kind for row in db.scalars(select(PosRecoveryImport).order_by(PosRecoveryImport.kind))] == [
            "open_shift", "sale", "sale"]
        assert {row.imported_by for row in db.scalars(select(PosRecoveryImport))} == {WHO["imported_by"]}
    assert counts() == (3, 1, 2, 3)

    # The netbook's normal queue gets the imported receipt; a new import changes nothing.
    replay = pos.post(SALES, headers=seller.headers, json=first)
    assert replay.status_code == 200 and replay.json()["resource_id"] == first["operation_id"]
    assert pos.get(f"{OPERATIONS}/{second['operation_id']}", headers=seller.headers).status_code == 200
    with SessionLocal() as db:
        assert import_plan(db, raw, opening_cash={shift_id: "750"}, **WHO).as_dict() == {
            "shifts_reopened": 0, "imported": 0, "present": 2}
    assert counts() == (3, 1, 2, 3)


def test_import_rejects_other_fingerprints_unknown_identities_and_missing_permissions(pos, desks, identities):
    front = desks[0]
    seller = seller_desk(pos, front, identities[2])
    shift_id = str(uuid4())
    original = sale(seller, shift_id, occurred_at=(utcnow() - timedelta(minutes=30)).isoformat())
    with SessionLocal() as db:
        import_plan(db, plan(front, [original], shift_id=shift_id), opening_cash={shift_id: "0"}, **WHO)
    before = counts()

    changed = deepcopy(original)
    changed["lines"][2]["description"] = "Otra venta"
    unknown = sale(seller, shift_id, station_sale_seq=2, operator_id=str(uuid4()),
                   occurred_at=(utcnow() - timedelta(minutes=20)).isoformat())
    supervisor = sale(seller, shift_id, station_sale_seq=3, operator_id=str(identities[2]["supervisor"]),
                      occurred_at=(utcnow() - timedelta(minutes=10)).isoformat())
    for command, message in ((changed, "otros datos"), (unknown, "no existen"), (supervisor, "permiso")):
        with SessionLocal() as db, pytest.raises(RecoveryError, match=message):
            import_plan(db, plan(front, [command], shift_id=shift_id), **WHO)
    for raw, message in (("{", "JSON"), (json.dumps({"format": "otro"}), "formato"),
                         (plan(front, [original], shift_id=str(uuid4())), "falta el turno")):
        with SessionLocal() as db, pytest.raises(RecoveryError, match=message):
            import_plan(db, raw, **WHO)
    with SessionLocal() as db, pytest.raises(RecoveryError, match="motivo"):
        import_plan(db, plan(front, [original], shift_id=shift_id), imported_by="Encargada", note=" ")
    assert counts() == before



def test_import_uses_the_api_command_types(pos, desks, identities):
    front = desks[0]
    seller = seller_desk(pos, front, identities[2])
    shift_id = open_desk(pos, front)
    command = sale(seller, shift_id, station_sale_seq="1")
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 422
    with pytest.raises(RecoveryError, match="comando inv"):
        parse_plan(plan(front, [command], shift_id=shift_id))


def test_invalid_first_operation_does_not_leave_an_open_shift(pos, desks, identities):
    front = desks[0]
    seller = seller_desk(pos, front, identities[2])
    shift_id = str(uuid4())
    order = sale(seller, shift_id)
    order["lines"][2]["description"] = "Invalid\x00description"
    with SessionLocal() as db, pytest.raises(RecoveryError, match="textos"):
        import_plan(db, plan(front, [order], shift_id=shift_id), opening_cash={shift_id: "10"}, **WHO)
    assert counts() == (0, 0, 0, 0)


def test_recovered_credit_purchase_and_payment_preserve_business_date(pos, desks, identities):
    front = desks[0]
    seller = seller_desk(pos, front, identities[2])
    collector = seller_desk(pos, front, identities[2], "fiados")
    account = person("Cuenta ficticia de recuperacion")
    shift_id = str(uuid4())
    first = datetime.combine(utcnow().astimezone(BUENOS_AIRES).date() - timedelta(days=1),
                             time(0, 10), BUENOS_AIRES)
    day = first.date() - timedelta(days=1)
    purchase = sale(collector, shift_id, occurred_at=first.isoformat(), customer_id=account,
                    payments=[{"method": "on_account", "amount": "400.00"},
                              {"method": "cash", "amount": "0.03", "tendered": "0.03", "change": "0.00"}])
    raw = json.loads(plan(front, [purchase], shift_id=shift_id, opened_at=first.isoformat()))
    raw["shifts"][shift_id]["business_date"] = day.isoformat()
    denied = deepcopy(raw)
    denied["operations"][0]["command"]["operator_id"] = str(seller.operator)
    with SessionLocal() as db, pytest.raises(RecoveryError, match="permiso"):
        import_plan(db, json.dumps(denied), opening_cash={shift_id: "0"}, **WHO)
    assert counts() == (0, 0, 0, 0)
    payment = collector.command(shift_id=shift_id, occurred_at=(first + timedelta(minutes=5)).isoformat(),
                                customer_id=account, amount="100.00",
                                payments=[{"method": "cash", "amount": "100.00",
                                           "tendered": "100.00", "change": "0.00"}])
    raw["operations"].insert(0, {"kind": "credit_payment", "operation_id": payment["operation_id"],
                                 "command": payment})
    with SessionLocal() as db:
        result = import_plan(db, json.dumps(raw), opening_cash={shift_id: "0"}, **WHO)
        assert result.as_dict() == {"shifts_reopened": 1, "imported": 2, "present": 0}
        shift = db.get(PosCashShift, UUID(shift_id))
        assert shift.opened_at.astimezone(BUENOS_AIRES).date() == shift.business_date == day
        assert shift.cash_register_id == front.register
        ledger = db.scalars(select(CreditMovement).order_by(CreditMovement.account_seq))
        assert [(entry.kind, entry.delta, entry.entry_date) for entry in ledger] == [
            ("purchase", Decimal("400"), day), ("payment", Decimal("-100"), day)]
    response = pos.post(f"{CUSTOMERS}/{account}/payments", headers=collector.headers, json=payment)
    assert response.status_code == 200
    assert pos.get(f"{CUSTOMERS}/{account}", headers=collector.headers).json()["balance"] == "300.00"


def test_concurrent_recovery_of_two_stations_reopens_shift_once(pos, desks, identities, monkeypatch):
    front, back, _ = desks
    sellers = [seller_desk(pos, desk, identities[2]) for desk in (front, back)]
    shift_id = str(uuid4())
    barrier = Barrier(2, timeout=10)
    real_lock = mostral_pos_recovery.lock_operation

    def competing_openings(db, operation_id):
        if str(operation_id) == shift_id:
            barrier.wait()
        real_lock(db, operation_id)

    monkeypatch.setattr(mostral_pos_recovery, "lock_operation", competing_openings)

    def run(desk):
        with SessionLocal() as db:
            return import_plan(db, plan(desk, [sale(desk, shift_id)], shift_id=shift_id),
                               opening_cash={shift_id: "0"}, **WHO)

    first, second = simultaneous(lambda: run(sellers[0]), lambda: run(sellers[1]))
    assert first.shifts_reopened + second.shifts_reopened == 1
    assert first.imported == second.imported == 1
    assert counts() == (3, 1, 2, 3)
