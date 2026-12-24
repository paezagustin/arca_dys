from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.main import app
from app.models.billing import utcnow
from app.models.mostral_pos import (
    PosCashClosure, PosCashShift, PosLateSale, PosOperation, PosSale, PosSession, PosStation,
)
from app.services.mostral_pos_access import provision_station
from test_mostral_pos_access import SESSION, identities, login, pos
from test_mostral_pos_cash import OPERATIONS, desks, open_desk
from test_mostral_pos_close import checkpoint, close_command, get_report, post_close
from test_mostral_pos_sales import SALES, sale, seller_desk


def ticket(seller, shift, **values):
    return sale(seller, shift, total="400.00",
                lines=[dict(kind="open", description="Prueba", category="Prueba", amount="400.00")],
                payments=[dict(method="cash", amount="400.00", tendered="400.00", change="0.00")], **values)


def test_sale_origin_before_logout_and_different_identities(pos, desks, identities):
    front, back, _ = desks
    shift = open_desk(pos, front)
    original = seller_desk(pos, front, identities[2])
    grant = pos.get(SESSION, headers=original.headers).json()["offline_cash"]
    assert grant["supports_sale_origin"] is True
    origin = grant["authorization_id"]
    when = utcnow() - timedelta(minutes=10)
    with SessionLocal.begin() as db:
        db.get(PosCashShift, UUID(shift)).opened_at = when - timedelta(minutes=1)
        session = db.get(PosSession, UUID(origin))
        session.issued_at = when - timedelta(hours=1)
        session.offline_cash_until = session.issued_at + timedelta(hours=4)
    assert pos.delete(SESSION, headers=original.headers).status_code == 204
    fresh = seller_desk(pos, front, identities[2])
    command = ticket(fresh, shift, offline_authorization_id=origin, occurred_at=when.isoformat())
    for status in (201, 200):
        assert pos.post(SALES, headers=fresh.headers, json=command).status_code == status
    for other in (seller_desk(pos, back, identities[2]), seller_desk(pos, front, identities[2], "fiados"), fresh):
        rejected = ticket(other, shift, station_sale_seq=2, offline_authorization_id=origin,
                          occurred_at=(utcnow() if other is fresh else when).isoformat())
        result = pos.post(SALES, headers=other.headers, json=rejected)
        assert result.status_code == 409 and result.json()["code"] == "reconciliation_required"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(PosSale)) == 1
        assert db.scalar(select(func.count()).select_from(PosLateSale)) == 3


def test_review_while_open_rechecks_content_and_counts_once(pos, desks, identities, client):
    front, back, _ = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2])
    when = utcnow() - timedelta(minutes=5)
    with SessionLocal.begin() as db:
        db.get(PosCashShift, UUID(shift)).opened_at = when - timedelta(minutes=1)
    command = ticket(seller, shift, occurred_at=when.isoformat())
    key = command["operation_id"]
    for _ in range(2):
        assert pos.post(SALES, headers=seller.headers, json=command).json()["code"] == "reconciliation_required"
    changed = command | {"catalog_revision": "otra"}
    assert pos.post(SALES, headers=seller.headers, json=changed).json()["code"] == "operation_id_conflict"
    assert pos.get(f"{OPERATIONS}/{key}", headers=seller.headers).status_code == 404
    checkpoint(pos, front, shift)
    checkpoint(pos, back, shift)
    path = f"/caja-mostral/{shift}"
    assert key in client.get(path).text
    with SessionLocal.begin() as db:
        review = db.get(PosLateSale, UUID(key))
        original = review.snapshot
        review.snapshot = original | {"catalog_revision": "distinta"}
    assert client.post(f"{path}/ventas-tardias/{key}", data={"note": "Verificación"}).status_code == 409
    with SessionLocal.begin() as db:
        assert db.get(PosSale, UUID(key)) is None
        db.get(PosLateSale, UUID(key)).snapshot = original
    for _ in range(2):
        result = client.post(f"{path}/ventas-tardias/{key}", data={"note": "Ticket verificado"},
                             follow_redirects=False)
        assert result.status_code == 303
    assert pos.get(f"{OPERATIONS}/{key}", headers=seller.headers).status_code == 200
    assert pos.post(SALES, headers=seller.headers, json=command).status_code == 200
    report = get_report(pos, front, shift)
    assert report["shift"]["expected_cash"] == "1400.00" and report["totals"]["late_cash"] == "0.00"
    row = next(s for s in report["stations"] if s["station_id"] == str(front.station[0]))
    assert row["last_sale_seq"] == 1 and row["confirmed_sale_seq"] is None
    with SessionLocal() as db:
        review = db.get(PosLateSale, UUID(key))
        assert review.resolved_by and not review.after_close and review.resolution_note == "Ticket verificado"
        assert review.command_hash == db.get(PosOperation, UUID(key)).command_hash
    checkpoint(pos, front, shift, 1)
    assert post_close(pos, front, close_command(front, shift, [(front, 1), (back, 0)], "1400.00")).status_code == 201


def test_lost_station_requires_admin_and_prepared_peers_then_freezes_cash(pos, desks, identities, client):
    front, back, side = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, back, identities[2])
    missing = ticket(seller, shift, station_sale_seq=2)
    assert pos.post(SALES, headers=seller.headers, json=ticket(seller, shift)).status_code == 201
    web = f"/caja-mostral/{shift}"
    path = web + "/cierre-excepcional"
    data = dict(station_id=str(back.station[0]), last_known_seq="2", counted_cash="1800",
                reason="Equipo perdido", confirm="yes")
    with TestClient(app) as anonymous:
        assert anonymous.post(path, data=data, follow_redirects=False).status_code == 303
    csrf = client.headers.pop("x-csrf-token")
    assert client.post(path, data=data).status_code == 403
    client.headers["x-csrf-token"] = csrf
    assert client.post(path, data=data).status_code == 409
    checkpoint(pos, front, shift)
    for invalid, status in ((dict(reason=" "), 422), (dict(confirm="no"), 422), (dict(last_known_seq="0"), 409),
                            (dict(station_id=str(side.station[0])), 409), (dict(counted_cash="1.50"), 422)):
        assert client.post(path, data=data | invalid).status_code == status
    assert pos.get(SESSION, headers=seller.headers).status_code == 200
    assert client.post(path, data=data, follow_redirects=False).status_code == 303
    assert client.post(path, data=data).status_code == 409
    assert "Equipo perdido" in client.get(web).text
    assert pos.get(SESSION, headers=seller.headers).status_code == 401
    assert login(pos, back.station, "vendedor").status_code == 401
    with SessionLocal() as db:
        closure = db.get(PosCashClosure, UUID(shift))
        assert closure.admin_id and closure.lost_station_id == back.station[0] and closure.last_known_seq == 2
        assert db.get(PosStation, back.station[0]).cash_register_id is None
        assert not db.scalar(select(PosSession.id).where(PosSession.station_id == back.station[0],
                                                         PosSession.revoked_at.is_(None)))
        renewed = provision_station(db, station_id=back.station[0])
    recovered = seller_desk(pos, replace(back, station=renewed), identities[2])
    assert pos.post(SALES, headers=recovered.headers, json=missing).json()["code"] == "reconciliation_required"
    key = missing["operation_id"]
    assert client.post(f"{web}/ventas-tardias/{key}", data={"note": "Recuperada"},
                       follow_redirects=False).status_code == 303
    report = get_report(pos, front, shift)
    assert report["closed_by"] and report["totals"]["late_cash"] == "400.00"
    assert report["shift"]["expected_cash"] == "1400.00"
    assert report["shift"]["counted_cash"] == "1800.00" and report["shift"]["difference"] == "400.00"
    assert len(get_report(pos, front, open_desk(pos, front))["stations"]) == 1
