"""Plan producido por test_recovery_roundtrip.py de Mostral, sin adaptar los comandos."""
import json
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.models.credits import CreditMovement
from app.models.mostral_pos import PosCashShift, PosOperation, PosRecoveryImport, PosSale
from app.services.mostral_pos_access import Permission, provision_operator
from app.services.mostral_pos_recovery import RecoveryError, import_plan
from test_credit_accounts import balance, person
from test_migrations import migrate, scratch_database
from test_mostral_pos_access import PASSWORD, credentials, identities, pos, token
from test_mostral_pos_cash import desks
from test_mostral_pos_sales import SALES


def uid(number):
    return f"00000000-0000-4000-8000-{number:012d}"


WHO = dict(imported_by="Encargada de prueba", note="Copia restaurada ficticia")
SHIFT = uid(4)
FUNDS = {SHIFT: "500"}


@pytest.fixture
def plans(desks):
    with SessionLocal() as db:
        operator = provision_operator(db, username="recuperacion", password=PASSWORD, permissions=list(Permission))
    payload = (Path(__file__).with_name("fixtures") / "mostral-recovery.json").read_text("utf8")
    for number, identifier in [(1, desks[0].station[0]), (2, desks[1].station[0]),
                               (3, operator), (5, desks[0].register)]:
        payload = payload.replace(uid(number), str(identifier))
    return json.loads(payload)


def run(plan, *, apply=True, funds=FUNDS):
    with SessionLocal() as db:
        return import_plan(db, json.dumps(plan), opening_cash=funds, apply=apply, **WHO)


def counts():
    with SessionLocal() as db:
        return tuple(db.scalar(select(func.count()).select_from(model)) for model in
                     (PosOperation, PosCashShift, PosSale, PosRecoveryImport, CreditMovement))


def test_dry_run_then_two_stations_and_api_retry(plans, desks, pos):
    front, back = plans
    with SessionLocal() as db:
        sequences = text("SELECT last_value, is_called FROM credit_movements_id_seq")
        before = db.execute(sequences).one()
        preview = import_plan(db, json.dumps(front), opening_cash=FUNDS, **WHO)
        assert db.execute(sequences).one() == before
    assert preview.dry_run and preview.imported == 5 and preview.shifts_reopened == 1
    assert counts() == (0, 0, 0, 0, 0)
    result = run(front)
    assert result.imported == 5 and result.present == 0
    assert len(result.decisions) == 1 and result.decisions[0]["operation_id"] == uid(9)
    assert "revisión" in result.decisions[0]["reason"]
    assert balance(1) == 500
    assert run(back, funds={}).imported == 1
    assert counts() == (7, 1, 2, 7, 2)
    with SessionLocal() as db:
        assert db.get(PosOperation, UUID(uid(9))) is None
        assert db.get(PosCashShift, UUID(SHIFT)).opened_at == datetime.fromisoformat("2026-10-10T10:05:00-03:00")
        assert db.get(PosOperation, UUID(SHIFT)).occurred_at == datetime.fromisoformat("2026-10-10T10:10:00-03:00")
        assert {a.imported_by for a in db.scalars(select(PosRecoveryImport))} == {WHO["imported_by"]}
    headers = credentials(desks[0].station, token(pos, desks[0].station, "recuperacion"))
    response = pos.post(SALES, headers=headers, json=front["operations"][1]["command"])
    assert response.status_code == 200 and response.json()["resource_id"] == uid(7)
    assert run(front).present == 5 and run(back).present == 1
    assert balance(1) == 500 and counts() == (7, 1, 2, 7, 2)


def test_reused_number_even_with_same_name_and_phone_is_blocked(plans):
    assert person("Ana Prueba", phone="1199999999") == 1
    result = run(plans[0])
    problems = {item["operation_id"]: item["reason"] for item in result.decisions}
    assert all("reutilizado" in problems[uid(n)] for n in (6, 7))
    assert "anterior" in problems[uid(8)]
    assert result.imported == 2  # depósito y gasto independientes
    assert balance(1) == 0 and counts() == (3, 1, 0, 3, 0)


@pytest.mark.parametrize("field,other", [("phone", None), ("name", "Otra Persona"), ("creation_id", str(uuid4()))])
def test_account_mismatch_cannot_book_purchase(plans, field, other):
    front = plans[0]
    front["operations"][1]["customer"][field] = other
    result = run(front)
    assert any("UUID" in d["reason"] for d in result.decisions)
    assert counts()[-1] == 0 and balance(1) == 0


def test_pending_local_uuid_resolves_once_and_returns_same_receipt(plans):
    front = plans[0]
    front["operations"] = front["operations"][:3]
    creation, sale, payment = front["operations"]
    del creation["customer_id"]
    for item in (creation, sale, payment):
        item.pop("received_at", None)
        item["state"] = "pending"
    for item in (sale, payment):
        item["command"].update(customer_id=uid(6), offline=True)
    assert run(front).imported == 3
    assert run(front).present == 3
    with SessionLocal() as db:
        customer = db.get(PosOperation, UUID(uid(6))).receipt["resource_id"]
        assert db.get(PosSale, UUID(uid(7))).snapshot["customer_id"] == customer
    assert balance(customer) == 500


def test_legacy_plan_and_repeated_id_different_content(plans):
    front, back = plans
    for plan in (front, back):
        for item in plan["operations"]:
            item.pop("customer", None)
            item.pop("state", None)
    front["operations"] = front["operations"][1:3]
    assert len(run(front).decisions) == 2
    assert "--opening-cash" in run(back, funds={}).decisions[0]["reason"]
    assert run(back).imported == 1
    back["operations"][0]["command"]["lines"][0]["description"] = "Otra venta"
    assert "otros datos" in run(back).decisions[0]["reason"]
    assert counts() == (2, 1, 1, 2, 0)
    with pytest.raises(RecoveryError, match="Fondo"):
        run(back, funds={SHIFT: "NaN"})


def test_failed_sale_rolls_back_receipt_and_opening(plans):
    back = plans[1]
    sale = back["operations"][0]["command"]
    sale["payments"] = [dict(method="mercado_pago", amount="700.00", status="confirmed",
                             confirmation_reference="SIM-no-existe")]
    assert len(run(back).decisions) == 1
    assert counts() == (0, 0, 0, 0, 0)


def test_migration_0058_round_trip(scratch_database):
    before, after = "0057_background_recovery", "0058_pos_recovery_imports"
    migrate(scratch_database, before)
    migrate(scratch_database, after)
    with scratch_database.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM pos_recovery_imports")) == 0
    migrate(scratch_database, before, downgrade=True)
    migrate(scratch_database, after)


def test_original_opening_correction_and_count_require_both_stations(plans, desks):
    plan = plans[1]
    actor = plan["operations"][0]["command"]

    def add(kind, key, minute, station=1, **fields):
        occurred = f"2026-10-10T10:{minute:02d}:00-03:00"
        command = dict(operation_id=key, occurred_at=occurred, station_id=str(desks[station].station[0]),
                       operator_id=actor["operator_id"], **fields)
        plan["operations"].append(dict(kind=kind, operation_id=key, command=command, state="confirmed",
                                       received_at=occurred))

    add("open_shift", SHIFT, 1, cash_register_id=str(desks[0].register), opening_cash="500.00")
    add("sale_correction", uid(20), 6, shift_id=SHIFT, sale_id=uid(12), reason="Devolución",
        lines=[dict(line_no=1, quantity=1)], allocations=[dict(payment_no=1, amount="700.00")])
    plan["operations"][-1]["command"]["kind"] = "void"
    add("cash_checkpoint", uid(21), 7, shift_id=SHIFT, last_sale_seq=1, pending_operations=0)
    add("close_shift", uid(22), 9, shift_id=SHIFT, counted_cash="500.00",
        stations=[dict(station_id=str(d.station[0]), last_sale_seq=i) for i, d in enumerate(desks[:2])])
    first = run(plan, funds={})
    assert first.imported == 4 and [d["operation_id"] for d in first.decisions] == [uid(22)]
    add("cash_checkpoint", uid(23), 8, station=0, shift_id=SHIFT, last_sale_seq=0, pending_operations=0)
    second = run(plan, funds={})
    assert not second.decisions and second.present == 4 and second.imported == 2
    with SessionLocal() as db:
        shift = db.get(PosCashShift, UUID(SHIFT))
        assert shift.counted_cash == 500
        assert shift.closed_at == datetime.fromisoformat("2026-10-10T10:09:00-03:00")
