from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.main import app
from app.models.billing import utcnow
from app.models.mostral_pos import PosCatalogStatus
from app.models.settings import User
from app.models.supplier_prices import SupplierPricePublication
from app.services import mostral_pos_catalog as catalog
from test_mostral_pos_access import credentials, identities, pos, token
from test_mostral_pos_cash import desks, open_desk, simultaneous
from test_mostral_pos_close import checkpoint, close_command, post_close

STATUS = PREFIX + "/catalog/status"
BOARD = "/caja-mostral/puestos"
OLD, CURRENT = "a" * 64, "b" * 64


def status_report(seq, revision=CURRENT, *, observed=None, sales=0, labels=0):
    observed = observed or utcnow()
    return {
        "report_seq": seq, "observed_at": observed.isoformat(), "catalog_revision": revision,
        "applied_at": (observed - timedelta(minutes=1)).isoformat() if revision else None,
        "pending_sales": sales, "pending_labels": labels,
    }


def publication(db, owner, revision, recorded_at, finished_at):
    identifier = uuid4()
    db.add(SupplierPricePublication(
        id=identifier, approved_by=owner.id, finished_at=finished_at,
        receipt={"batch_id": str(identifier), "recorded_at": recorded_at.isoformat(),
                 "catalog_revision": revision, "results": []},
    ))


def test_catalog_status_distinguishes_confirmed_stale_unknown_and_different(pos, desks, client, monkeypatch):
    front, back, _ = desks
    now = utcnow()
    monkeypatch.setattr(catalog, "utcnow", lambda: now)
    # Reverse reconciliation order. Compare by DYS time, ignoring an all-rejected batch.
    with SessionLocal.begin() as db:
        owner = db.query(User).filter_by(username="admin").one()
        publication(db, owner, OLD, now - timedelta(hours=2), now)
        publication(db, owner, CURRENT, now - timedelta(hours=1), now - timedelta(minutes=10))
        publication(db, owner, None, now, now)

    front_headers = credentials(front.station, token(pos, front.station, "vendedor"))
    back_headers = credentials(back.station, token(pos, back.station, "vendedor"))
    assert pos.get(STATUS, headers=front_headers).json() is None
    assert "Al día" not in client.get(BOARD).text  # Published or downloaded alone is not applied.
    old_report = status_report(1, OLD, observed=now, sales=4, labels=9)
    assert pos.put(STATUS, headers=front_headers, json=old_report).status_code == 200
    assert "Revisión distinta" in client.get(BOARD).text
    applied = status_report(2, observed=now, sales=1, labels=3)
    accepted = pos.put(STATUS, headers=front_headers, json=applied)
    assert accepted.status_code == 200
    assert set(accepted.json()) == {"report_seq", "received_at"}
    assert pos.get(STATUS, headers=front_headers).json() == accepted.json()
    assert pos.put(STATUS, headers=front_headers, json=old_report).json() == accepted.json()

    stale = status_report(1, observed=now - catalog.REPORT_TTL, sales=2, labels=5)
    assert pos.put(STATUS, headers=back_headers, json=stale).status_code == 200
    view = client.get(BOARD)
    assert view.status_code == 200
    assert view.text.count("Al día") == 1 and CURRENT in view.text and OLD not in view.text
    assert "Sin reporte reciente" in view.text and "Sin confirmación" in view.text
    assert "Ventas en cola" in view.text and "Etiquetas pendientes" in view.text
    assert all(f"<td>{count}</td>" in view.text for count in (1, 3, 2, 5))
    assert "2 puestos requieren revisión" in client.get("/caja-mostral").text

    now += catalog.REPORT_TTL
    assert pos.put(STATUS, headers=front_headers, json=applied).json() == accepted.json()
    assert "Al día" not in client.get(BOARD).text
    with SessionLocal() as db:
        row = db.get(PosCatalogStatus, front.station[0])
        assert (row.report_seq, row.catalog_revision, row.pending_sales, row.pending_labels) == (2, CURRENT, 1, 3)


def test_catalog_status_uses_station_identity_and_restricts_payload(pos, identities, client):
    front, back, _ = identities
    now = utcnow()
    payload = status_report(1, observed=now)
    seller = token(pos, front, "vendedor")
    headers = credentials(front, seller)
    assert pos.put(STATUS, headers=credentials(front), json=payload).status_code == 401
    assert pos.put(STATUS, headers=credentials(back, seller), json=payload).status_code == 401
    supervisor = credentials(front, token(pos, front, "supervisor"))
    assert pos.get(STATUS, headers=supervisor).status_code == 403
    assert pos.put(STATUS, headers=supervisor, json=payload).status_code == 403
    for invalid in ({"station_id": str(back[0])}, {"cost": 200}, {"pending_sales": -1}, {"pending_labels": True},
                    {"catalog_revision": "00"}, {"applied_at": None},
                    {"observed_at": (now + timedelta(minutes=3)).isoformat()}):
        rejected = pos.put(STATUS, headers=headers, json=payload | invalid)
        assert rejected.status_code == 422 and rejected.json()["code"] == "invalid_request"
    assert pos.get(STATUS, headers=headers).json() is None
    assert pos.put(STATUS, headers=headers, json=payload).status_code == 200
    assert "Sin publicación de referencia" in client.get(BOARD).text
    conflict = pos.put(STATUS, headers=headers, json=payload | {"pending_sales": 1})
    assert conflict.status_code == 409 and conflict.json()["code"] == "report_seq_conflict"
    assert pos.put(STATUS, headers=headers, json=status_report(2, None)).status_code == 200
    assert CURRENT not in client.get(BOARD).text
    with TestClient(app) as anonymous:
        assert anonymous.get(BOARD, follow_redirects=False).status_code == 303
        assert anonymous.get(STATUS).status_code == 404


def test_concurrent_catalog_reports_keep_highest_sequence(pos, identities):
    front, _, _ = identities
    headers = credentials(front, token(pos, front, "vendedor"))
    older = status_report(10, OLD, sales=10, labels=10)
    newer = status_report(11, sales=1, labels=2)
    responses = simultaneous(lambda: pos.put(STATUS, headers=headers, json=older),
                             lambda: pos.put(STATUS, headers=headers, json=newer))
    assert [response.status_code for response in responses] == [200, 200]
    assert pos.get(STATUS, headers=headers).json() == responses[1].json()
    with SessionLocal() as db:
        row = db.get(PosCatalogStatus, front[0])
        assert (row.report_seq, row.catalog_revision, row.pending_sales, row.pending_labels) == (11, CURRENT, 1, 2)


def test_catalog_queue_reports_cannot_replace_or_block_cash_checkpoints(pos, desks):
    front, back, _ = desks
    shift = open_desk(pos, front)
    front_headers = credentials(front.station, token(pos, front.station, "vendedor"))
    back_headers = credentials(back.station, token(pos, back.station, "vendedor"))
    assert pos.put(STATUS, headers=front_headers, json=status_report(1)).status_code == 200
    assert pos.put(STATUS, headers=back_headers, json=status_report(1)).status_code == 200
    close = close_command(front, shift, [(front, 0), (back, 0)], amount="1000.00")
    assert post_close(pos, front, close).json()["code"] == "reconciliation_required"
    checkpoint(pos, front, shift)
    checkpoint(pos, back, shift, pending=1)
    assert post_close(pos, front, close).json()["code"] == "reconciliation_required"
    checkpoint(pos, back, shift)
    assert pos.put(STATUS, headers=back_headers, json=status_report(2, OLD, labels=7)).status_code == 200
    assert post_close(pos, front, close).status_code == 201
