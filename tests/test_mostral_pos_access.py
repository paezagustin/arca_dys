from datetime import timedelta
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.mostral_pos import access_error, require_permission
from app.core import config
from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.main import app
from app.models.billing import utcnow
from app.models.mostral_pos import PosAccessEvent, PosOperator, PosSession, PosStation
from app.services.mostral_pos_access import (
    LOGIN_LIMIT, AccessDenied, Permission, authenticate_session, authenticate_station, provision_operator,
    provision_station, revoke_operator, revoke_station, update_operator, validate_offline_cash,
)

SESSION = PREFIX + "/session"
PASSWORD = "ejemplo POS aislado"
ROTATED_PASSWORD = "renovación POS aislada"
GRANTS = {
    "vendedor": [Permission.SELL],
    "fiados": [Permission.SELL, Permission.SELL_ON_ACCOUNT, Permission.READ_CREDIT, Permission.COLLECT_CREDIT],
    "supervisor": [Permission.VOID_SALE, Permission.OPEN_CASH, Permission.MOVE_CASH, Permission.CLOSE_CASH,
                   Permission.READ_COSTS, Permission.APPROVE_PRICES],
}


def credentials(station, token=None):
    headers = {"X-Mostral-Station-Token": station[1]}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def login(client, station, operator, password=PASSWORD):
    return client.post(SESSION, headers=credentials(station), json={"username": operator, "password": password})


def token(client, station, operator):
    response = login(client, station, operator)
    assert response.status_code == 201, response.json()
    return response.json()["operator_token"]


@pytest.fixture
def pos(monkeypatch):
    monkeypatch.setenv("MOSTRAL_POS_HOSTS", "pos.test")
    monkeypatch.setenv("MOSTRAL_POS_CLIENT_NETWORKS", "192.168.50.0/24")
    with TestClient(app, base_url="https://pos.test", client=("192.168.50.20", 31000)) as client:
        yield client


@pytest.fixture
def identities():
    with SessionLocal() as db:
        front = provision_station(db, name="Puesto delantero")
        back = provision_station(db, name="Puesto de apoyo")
        operators = {name: provision_operator(db, username=name, password=PASSWORD, permissions=grants)
                     for name, grants in GRANTS.items()}
    return front, back, operators


def test_sessions_bind_two_stations_and_three_operators_without_disclosing_clients(pos, identities, caplog):
    front, back, operators = identities
    for station, username in ((front, "vendedor"), (back, "fiados"), (front, "supervisor")):
        response = login(pos, station, username)
        assert response.status_code == 201
        data = response.json()
        assert response.headers["Cache-Control"] == "no-store"
        assert "set-cookie" not in response.headers
        secret = data.pop("operator_token")
        assert data.pop("server_time")
        assert data["station_expires_at"] and data["last_sale_seq"] is None
        assert set(data) == {"station_expires_at", "last_sale_seq", "station_id", "operator_id", "permissions", "expires_at", "offline_cash",
                             "cash_register_id", "active_cash_shift"}
        assert data["cash_register_id"] is None and data["active_cash_shift"] is None
        assert data["station_id"] == str(station[0])
        assert data["operator_id"] == str(operators[username])
        assert data["permissions"] == sorted(GRANTS[username])
        assert (data["offline_cash"] is not None) == (username != "supervisor")
        current = pos.get(SESSION, headers=credentials(station, secret)).json()
        assert current.pop("server_time") and current == data
        other_station = back if station == front else front
        assert pos.get(SESSION, headers=credentials(other_station, secret)).status_code == 401
        assert secret not in caplog.text
    with SessionLocal() as db:
        events = db.scalars(select(PosAccessEvent).where(PosAccessEvent.action == "session_started")).all()
        assert len(events) == 3
        assert {event.station_id for event in events} == {front[0], back[0]}
        assert {event.operator_id for event in events} == set(operators.values())
        assert db.get(PosStation, front[0]).token_hash != front[1]
        assert db.get(PosOperator, operators["vendedor"]).password_hash != PASSWORD
    assert front[1] not in caplog.text and PASSWORD not in caplog.text


def test_permissions_and_claimed_identity_on_protected_routes(pos, identities):
    front, back, operators = identities
    # Exercise the dependencies that the future business routes will use, without adding those routes to ARCA.
    probe = FastAPI()
    probe.add_exception_handler(AccessDenied, access_error)

    def endpoint(permission):
        def execute(station_id: str, operator_id: str, principal=Depends(require_permission(permission))):
            principal.validate_ids(station_id, operator_id)
            return {"authorized": True}
        return execute

    for permission in Permission:
        probe.add_api_route(f"/probe/{permission}", endpoint(permission), methods=["POST"])
    with TestClient(probe) as client:
        for username, station in (("vendedor", front), ("fiados", back), ("supervisor", front)):
            secret = token(pos, station, username)
            for permission in Permission:
                response = client.post(f"/probe/{permission}", headers=credentials(station, secret),
                                       params={"station_id": str(station[0]), "operator_id": str(operators[username])})
                assert response.status_code == (200 if permission in GRANTS[username] else 403)
            if username == "vendedor":
                for station_id, operator_id in ((back[0], operators[username]), (front[0], operators["supervisor"])):
                    response = client.post("/probe/sell", headers=credentials(front, secret),
                                           params={"station_id": str(station_id), "operator_id": str(operator_id)})
                    assert response.status_code == 403 and response.json()["code"] == "forbidden"
    assert pos.get(PREFIX + "/costs", headers=credentials(front, token(pos, front, "vendedor"))).status_code == 404


def test_missing_credentials_invalid_input_and_web_isolation(pos, identities):
    front, _, _ = identities
    secret = token(pos, front, "vendedor")
    invalid = pos.post(SESSION, headers=credentials(front), json={"username": "vendedor", "password": "x" * 1025})
    assert invalid.status_code == 422 and invalid.json()["code"] == "invalid_request"
    for headers in ([], list(credentials(front).items()), [("Authorization", f"Bearer {secret}")],
                    [*credentials(front, secret).items(), ("X-Mostral-Station-Token", front[1])]):
        response = pos.get(SESSION, headers=[*headers, ("Accept", "text/html")])
        assert response.status_code == 401 and response.json()["code"] == "authentication_required"
    assert pos.get("/fiados").status_code == 200
    assert pos.cookies.get("arca_session")
    assert pos.get(SESSION).status_code == 401
    admin_only = pos.get("/settings", headers=credentials(front, secret), follow_redirects=False)
    assert admin_only.status_code == 303 and admin_only.headers["Location"] == "/login"


def test_private_transport_fails_closed_and_rejects_public_forwarding(pos, identities, monkeypatch):
    front, _, _ = identities
    secret = token(pos, front, "vendedor")
    headers = credentials(front, secret)
    assert pos.get(SESSION, headers=headers).status_code == 200
    for scheme, host, address, status in (("https", "other.test", "192.168.50.20", 404),
                                           ("https", "pos.test", "203.0.113.18", 404),
                                           ("http", "pos.test", "192.168.50.20", 404),
                                           ("https", "pos.test", "192.168.50.20", 200)):
        with TestClient(app, base_url=f"{scheme}://{host}", client=(address, 31000)) as client:
            with monkeypatch.context() as patch:
                patch.setattr(config, "ENV", "production")
                response = client.get(SESSION, headers={**headers, "X-Forwarded-For": "192.168.50.20",
                                                       "X-Forwarded-Proto": "https", "X-Forwarded-Host": "pos.test"})
                assert response.status_code == status
                assert client.get("/fiados").status_code == 200
    for invalid in ("", "192.168.50.0/24,0.0.0.0/0", "192.168.50.0/24,malformada"):
        monkeypatch.setenv("MOSTRAL_POS_CLIENT_NETWORKS", invalid)
        assert pos.get(SESSION, headers=headers).status_code == 404


def test_logout_rotation_operator_and_station_revocation(pos, identities):
    front, back, operators = identities
    seller = operators["vendedor"]
    seller_front = credentials(front, token(pos, front, "vendedor"))
    seller_back = credentials(back, token(pos, back, "vendedor"))
    supervisor = credentials(back, token(pos, back, "supervisor"))
    assert pos.delete(SESSION, headers=seller_front).status_code == 204
    assert pos.get(SESSION, headers=seller_front).status_code == 401
    assert pos.get(SESSION, headers=seller_back).status_code == 200
    with SessionLocal() as db:
        revoke_station(db, front[0])
        assert login(pos, front, "vendedor").status_code == 401
        renewed_front = provision_station(db, station_id=front[0])
        assert renewed_front[0] == front[0] and renewed_front[1] != front[1]
        assert login(pos, front, "vendedor").status_code == 401
        assert login(pos, renewed_front, "vendedor").status_code == 201
        update_operator(db, seller, permissions=[Permission.READ_CREDIT])
        assert pos.get(SESSION, headers=seller_back).status_code == 401
        renewed = login(pos, back, "vendedor").json()
        assert renewed["offline_cash"] is None and renewed["permissions"] == [Permission.READ_CREDIT]
        revoke_operator(db, seller)
        assert pos.get(SESSION, headers=credentials(back, renewed["operator_token"])).status_code == 401
        assert login(pos, back, "vendedor").status_code == 401
        update_operator(db, seller, password=ROTATED_PASSWORD)
        assert login(pos, back, "vendedor").status_code == 401
        assert login(pos, back, "vendedor", ROTATED_PASSWORD).status_code == 201
        assert pos.get(SESSION, headers=supervisor).status_code == 200
        actions = set(db.scalars(select(PosAccessEvent.action)))
        assert {"session_ended", "station_revoked", "station_renewed", "permissions_changed",
                "operator_revoked", "operator_renewed"} <= actions


def test_offline_cash_expiry_and_revalidation_from_a_fresh_session(pos, identities):
    front, back, _ = identities
    first = login(pos, front, "vendedor").json()
    first_token = first["operator_token"]
    grant = UUID(first["offline_cash"]["authorization_id"])
    fresh = token(pos, front, "vendedor")
    other_station = token(pos, back, "vendedor")
    other_operator = token(pos, front, "fiados")
    with SessionLocal() as db:
        original = db.get(PosSession, grant)
        now = utcnow()
        original.issued_at = now - timedelta(hours=13)
        original.offline_cash_until = original.issued_at + timedelta(hours=4)
        original.expires_at = original.issued_at + timedelta(hours=12)
        start, end = original.issued_at, original.offline_cash_until
        db.commit()
        assert pos.get(SESSION, headers=credentials(front, first_token)).status_code == 401
        principal = authenticate_session(db, authenticate_station(db, front[1]), fresh)
        validate_offline_cash(db, principal, grant, start)
        validate_offline_cash(db, principal, grant, end - timedelta(microseconds=1))
        for invalid in (start - timedelta(microseconds=1), end, now + timedelta(seconds=1)):
            with pytest.raises(AccessDenied, match="offline_cash_window"):
                validate_offline_cash(db, principal, grant, invalid)
        for station, secret in ((back, other_station), (front, other_operator)):
            other = authenticate_session(db, authenticate_station(db, station[1]), secret)
            with pytest.raises(AccessDenied, match="offline_cash_window"):
                validate_offline_cash(db, other, grant, start)
        db.rollback()
        provision_station(db, station_id=front[0])
        assert db.get(PosSession, grant).revoked_at is not None


def test_login_rate_limit_and_station_expiry(pos, identities):
    front, back, _ = identities
    front_token = token(pos, front, "vendedor")
    for attempt in range(LOGIN_LIMIT):
        username = "vendedor" if attempt % 2 == 0 else "desconocido"
        assert login(pos, front, username, "incorrecta").status_code == 401
        if attempt == 0:
            assert login(pos, front, "vendedor").status_code == 201
    assert login(pos, front, "vendedor").status_code == 401
    assert login(pos, back, "vendedor").status_code == 201
    with SessionLocal() as db:
        db.get(PosStation, front[0]).login_window_until = utcnow() - timedelta(seconds=1)
        db.commit()
        assert login(pos, front, "vendedor").status_code == 201
        db.get(PosStation, front[0]).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert pos.get(SESSION, headers=credentials(front, front_token)).status_code == 401
