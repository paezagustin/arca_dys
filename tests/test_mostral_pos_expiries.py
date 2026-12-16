from datetime import timedelta

import pytest

from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.services import expiries
from app.services.mostral_pos_access import Permission, provision_operator
from app.services.restock_catalog import CatalogProduct
from test_expiries import DAY, payload, post
from test_mostral_pos_access import PASSWORD, credentials, identities, pos, token
from test_mostral_pos_cash import desks, open_desk
from test_mostral_pos_corrections import allocation, correction, correction_path
from test_mostral_pos_restock import seed
from test_mostral_pos_sales import SALES, sale, seller_desk


URL = PREFIX + "/expiries/"


def test_sale_permission_does_not_grant_expiries(pos, identities):
    station, _, _ = identities
    headers = credentials(station, token(pos, station, "vendedor"))
    assert pos.get(URL[:-1], headers=headers).status_code == 403
    assert pos.get(URL + "42", headers=headers).status_code == 403


@pytest.mark.parametrize("offsets,count,days", [
    ([], 0, None), ([8], 0, None), ([7], 1, 7), ([0], 1, 0), ([-1], 1, -1),
    ([8, 7, 0, -2, -2], 4, -2), ([16, 15], 0, None),
])
def test_expiry_summary(pos, identities, client, monkeypatch, offsets, count, days):
    monkeypatch.setattr(expiries, "today", lambda: DAY)
    station, _, _ = identities
    with SessionLocal() as db:
        provision_operator(db, username="fechas", password=PASSWORD, permissions=[Permission.READ_EXPIRIES])
    headers = credentials(station, token(pos, station, "fechas"))
    ids = seed(CatalogProduct("42", "Azúcar"), CatalogProduct("43", "Harina"))
    post(client, payload(ids["43"]))
    closed = post(client, payload(ids["42"], lot="cerrado"))["item"]
    post(client, {"version": 1, "reason": "sold"}, f"/{closed['id']}/cerrar")
    for index, offset in enumerate(offsets):
        post(client, payload(ids["42"], lot=str(index), expires_on=(DAY + timedelta(days=offset)).isoformat()))

    result = pos.get(URL[:-1], headers=headers).json()
    due = [n for n in offsets if n <= 15]
    assert result["days_limit"] == 15 and result["total"] == len(due) + 1
    assert [i["days"] for i in result["items"]] == sorted([0, *due])
    assert all(set(i) == {"name", "presentation", "expires_on", "days", "lot"} for i in result["items"])
    response = pos.get(URL + "42", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"presentation_id": "42", "count": count, "days": days,
                               "expires_on": (DAY + timedelta(days=days)).isoformat() if days is not None else None}
    missing = pos.get(URL + "99", headers=headers)
    assert missing.status_code == 200
    assert missing.json() == {"presentation_id": "99", "count": 0, "days": None, "expires_on": None}


def test_notice_sales_by_presentation_and_unit(pos, desks, identities, monkeypatch):
    front, back, _ = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2])
    original = sale(seller, shift)
    assert pos.post(SALES, headers=seller.headers, json=original).status_code == 201
    ids = seed(CatalogProduct("00012", "Granel"), CatalogProduct("00030", "Paquetes"))
    day = expiries.today()
    expiry = day + timedelta(days=200)
    with SessionLocal() as db:
        by_unit = expiries.suggest_notice(db, ids["00030"], 1, "unidades", expiry)
        assert by_unit["dias"] == 45 and by_unit["dias_para_vender"] == 30
        assert by_unit["venta_diaria"] == pytest.approx(2 / 60)
        weight = expiries.suggest_notice(db, ids["00012"], 0.051, "kg", expiry)
        assert weight["venta_diaria"] == 0.0025 and weight["dias_para_vender"] == 20.4
        assert weight["dias"] == 45
        assert expiries.suggest_notice(db, ids["00012"], 5, "g", expiry)["dias"] == 15
        assert expiries.suggest_notice(db, ids["00012"], 5, "kg", expiry)["dias"] == 120
        mismatch = expiries.suggest_notice(db, ids["00030"], 5, "kg", expiry)
        assert mismatch["dias"] == 90 and "no es comparable" in mismatch["motivo"]
        with monkeypatch.context() as patch:
            patch.setattr(expiries, "today", lambda: day + timedelta(days=60))
            assert expiries.suggest_notice(db, ids["00030"], 1, "u", expiry)["dias"] == 30
    refund = correction(back, shift, original, [(1, 50)], [allocation(1, "50.01")])
    assert pos.post(correction_path(original), headers=back.headers, json=refund).status_code == 201
    with SessionLocal() as db:
        assert expiries.suggest_notice(db, ids["00012"], 5, "kg", expiry)["dias"] == 90
