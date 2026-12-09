import json
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.models.billing import utcnow
from app.models.mostral_pos import PosCashShift, PosOperation, PosRecoveryImport, PosSale
from app.services.mostral_pos_recovery import PLAN_FORMAT, RecoveryError, import_plan
from test_mostral_pos_access import identities, pos  # noqa: F401
from test_mostral_pos_cash import OPERATIONS, desks  # noqa: F401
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
