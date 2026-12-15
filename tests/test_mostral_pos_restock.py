from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.main import app
from app.models.billing import utcnow
from app.models.mostral_pos import PosOperation
from app.models.restock import RestockCatalogSync, RestockNeed, RestockProduct, RestockProductSupplier
from app.services.mostral_pos_access import Permission, provision_operator
from app.services.restock_catalog import CatalogCategory, CatalogProduct, CatalogReadError, CatalogSnapshot, apply_snapshot
from test_mostral_pos_access import PASSWORD, credentials, identities, pos, token
from test_mostral_pos_cash import OPERATIONS, simultaneous
from test_restock import draft, guest, key, make_product, order_id, post, vendors


NOTICES = PREFIX + "/restock/needs"


@pytest.fixture
def reporters(pos, identities):
    first, second, _ = identities
    with SessionLocal() as db:
        operator = provision_operator(db, username="reposicion", password=PASSWORD,
                                      permissions=[Permission.REPORT_SHORTAGE])
    return operator, [(station, credentials(station, token(pos, station, "reposicion")))
                      for station in (first, second)]


def command(station, operator, presentation="42", **values):
    return {"operation_id": str(uuid4()), "station_id": str(station[0]), "operator_id": str(operator),
            "occurred_at": utcnow().isoformat(), "presentation_id": presentation, **values}


def seed(*products):
    with SessionLocal.begin() as db:
        apply_snapshot(db, CatalogSnapshot(products))
        return {row.external_id: row.id for row in db.scalars(select(RestockProduct))}


def test_two_stations_share_one_need_and_recover_their_own_receipts(pos, reporters, guest):
    operator, [(first, first_headers), (second, second_headers)] = reporters
    ids = seed(CatalogProduct("42", "Chocolate ficticio", presentation="Bolsa 500 g", barcode="000123"),
               CatalogProduct("43", "Chocolate ficticio", presentation="Caja 2 kg", barcode="000123"))
    requests = [command(first, operator, quantity="1.25", notes="Un aviso"),
                command(second, operator, quantity="9", notes="Otro aviso")]
    results = simultaneous(lambda: pos.post(NOTICES, headers=first_headers, json=requests[0]),
                           lambda: pos.post(NOTICES, headers=second_headers, json=requests[1]))
    assert [result.status_code for result in results] == [201, 201], [result.text for result in results]
    first_reply, second_reply = [result.json() for result in results]
    assert first_reply["receipt"]["resource_id"] == second_reply["receipt"]["resource_id"]
    assert first_reply["receipt"]["operation_id"] != second_reply["receipt"]["operation_id"]
    assert first_reply["status"] == second_reply["status"] == "pending"
    assert first_reply["quantity"] == second_reply["quantity"] in {"1.250", "9.000"}
    assert first_reply["has_supplier"] is False

    resource = f"{NOTICES}/{requests[0]['operation_id']}"
    renewed = credentials(first, token(pos, first, "reposicion"))
    assert pos.get(resource, headers=renewed).json() == first_reply
    assert pos.get(resource, headers=second_headers).status_code == 404
    replay = pos.post(NOTICES, headers=renewed, json=requests[0])
    assert replay.status_code == 200 and replay.json() == first_reply
    change = pos.post(NOTICES, headers=renewed, json=requests[0] | {"notes": "Texto distinto"})
    assert change.status_code == 409 and change.json()["code"] == "operation_id_conflict"
    assert pos.get(f"{OPERATIONS}/{requests[0]['operation_id']}", headers=renewed).json() == first_reply["receipt"]
    assert guest.get("/faltantes?proveedor=none").text.count("Chocolate ficticio") >= 1
    with SessionLocal() as db:
        [row] = db.scalars(select(RestockNeed)).all()
        assert row.id == first_reply["receipt"]["resource_id"] and row.product_id == ids["42"]
        assert str(row.quantity) == first_reply["quantity"]
        assert row.notes == ("Un aviso" if row.quantity < 2 else "Otro aviso")
    distinct = pos.post(NOTICES, headers=first_headers, json=command(first, operator, "43"))
    assert distinct.status_code == 201 and distinct.json()["receipt"]["resource_id"] != row.id
    assert distinct.json()["quantity"] is None


def test_web_and_pos_coalesce_and_report_existing_order(pos, reporters, guest, vendors):
    operator, [(first, headers), (second, second_headers)] = reporters
    product_id = seed(CatalogProduct("42", "Harina de ensayo"))["42"]
    provider, _ = vendors
    with SessionLocal.begin() as db:
        db.add(RestockProductSupplier(product_id=product_id, supplier_id=provider, preferred=True))
    first_notice = command(first, operator, quantity="2.25")
    web, field = simultaneous(
        lambda: guest.post(f"/faltantes/registrar/{product_id}", data={"request_key": key(), "quantity": "3"},
                           headers={"Accept": "application/json"}),
        lambda: pos.post(NOTICES, headers=headers, json=first_notice),
    )
    assert web.status_code in {200, 409} and field.status_code == 201
    notice = field.json()
    need_id = notice["receipt"]["resource_id"]
    assert notice["has_supplier"] and notice["status"] == "pending"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(RestockNeed)) == 1
    order = order_id(post(guest, f"/pedidos/{provider}", draft(provider, need_id)))
    second_notice = command(second, operator)
    created = pos.post(NOTICES, headers=second_headers, json=second_notice)
    assert created.status_code == 201
    pending = created.json()
    pending_id = pending["receipt"]["resource_id"]
    assert pending_id != need_id and pending["status"] == "pending" and pending["order_id"] is None
    assert "Harina de ensayo" in guest.get("/faltantes?estado=ordered").text
    assert "Harina de ensayo" in guest.get("/faltantes").text

    recovered = pos.get(f"{NOTICES}/{first_notice['operation_id']}", headers=headers).json()
    assert recovered["receipt"] == notice["receipt"]
    assert recovered["status"] == "ordered" and recovered["order_id"] == order
    replay = pos.post(NOTICES, headers=headers, json=first_notice)
    assert replay.status_code == 200 and replay.json() == recovered
    new_notice = pos.post(NOTICES, headers=headers, json=command(first, operator))
    assert new_notice.status_code == 201 and new_notice.json()["receipt"]["resource_id"] == pending_id
    with SessionLocal() as db:
        rows = db.execute(select(RestockNeed.id, RestockNeed.status).where(RestockNeed.product_id == product_id))
        assert set(rows) == {(need_id, "ordered"), (pending_id, "pending")}


def test_only_authorized_operators_can_report_active_commercial_presentations(pos, reporters, guest, identities, monkeypatch):
    operator, [(station, headers), _] = reporters
    make_product(guest, "Presentación ficticia", barcode="000123")
    seed(CatalogProduct("42", "Presentación ficticia", active=False),
         CatalogProduct("44", "Categoría retirada", category=CatalogCategory(1, "Prueba", False)))
    unauthorized = credentials(station, token(pos, station, "vendedor"))
    unavailable = command(station, operator)
    assert pos.post(NOTICES, json=unavailable).status_code == 401
    assert pos.post(NOTICES, headers=unauthorized, json=unavailable).status_code == 403
    for identifier in ("42", "44"):
        response = pos.post(NOTICES, headers=headers, json=unavailable | {"presentation_id": identifier})
        assert response.status_code == 409 and response.json()["code"] == "product_unavailable"
    assert pos.post(NOTICES, headers=headers, json=unavailable | {"station_id": str(identities[1][0])}).status_code == 403
    for invalid in ("000123", "9223372036854775808"):
        assert pos.post(NOTICES, headers=headers, json=unavailable | {"presentation_id": invalid}).status_code == 422
    monkeypatch.setattr(app.state, "restock_product_fetch", lambda _external_id: None)
    assert pos.post(NOTICES, headers=headers, json=command(station, operator, "43")).status_code == 404
    with SessionLocal() as db:
        assert db.get(PosOperation, UUID(unavailable["operation_id"])) is None
        assert db.scalar(select(func.count()).select_from(RestockNeed)) == 0


def test_missing_local_projection_is_recovered_once_and_keeps_sync_separate(pos, reporters, monkeypatch):
    operator, [(first, headers), (second, second_headers)] = reporters
    notice = command(first, operator, "85", quantity="0.005")
    assert pos.post(NOTICES, headers=headers, json=notice).status_code == 503
    seen = []

    def detail(identifier):
        seen.append(identifier)
        return CatalogProduct(identifier, "Alta interna de prueba", barcode="000055")

    monkeypatch.setattr(app.state, "restock_product_fetch", detail)
    another = command(second, operator, "85", quantity="0.005")
    result = simultaneous(lambda: pos.post(NOTICES, headers=headers, json=notice),
                          lambda: pos.post(NOTICES, headers=second_headers, json=another))
    assert [row.status_code for row in result] == [201, 201]
    assert len({row.json()["receipt"]["resource_id"] for row in result}) == 1
    assert seen == ["85"]
    with SessionLocal() as db:
        [created] = db.scalars(select(RestockProduct)).all()
        assert created.external_id == "85" and created.barcode == "000055"
        assert db.scalar(select(func.count()).select_from(RestockCatalogSync)) == 0
    rejected = command(first, operator, "85", quantity="0", notes="Sin cantidad positiva")
    assert pos.post(NOTICES, headers=headers, json=rejected).status_code == 422

    def interrupted(_identifier):
        raise CatalogReadError("Interrupción ficticia")

    monkeypatch.setattr(app.state, "restock_product_fetch", interrupted)
    attempted = command(first, operator, "86")
    assert pos.post(NOTICES, headers=headers, json=attempted).status_code == 503
    with SessionLocal() as db:
        assert db.get(PosOperation, UUID(attempted["operation_id"])) is None
