"""Authentication and permissions for station-bound operator sessions."""
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select, update

from app.models.billing import utcnow
from app.models.mostral_pos import PosAccessEvent, PosOperator, PosSession, PosStation
from app.services.access import hash_password, local_hash, verify_password

STATION_LIFETIME = timedelta(days=90)
SESSION_LIFETIME = timedelta(hours=12)
OFFLINE_CASH_LIFETIME = timedelta(hours=4)
LOGIN_WINDOW = timedelta(minutes=10)
LOGIN_LIMIT = 10
TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")


class Permission(StrEnum):
    SELL = "sell"
    BILL_SALE = "bill_sale"
    READ_EXPIRIES = "read_expiries"
    REPORT_SHORTAGE = "report_shortage"
    SELL_ON_ACCOUNT = "sell_on_account"
    READ_CREDIT = "read_credit"
    CREATE_CREDIT_CUSTOMER = "create_credit_customer"
    COLLECT_CREDIT = "collect_credit"
    VOID_SALE = "void_sale"
    OPEN_CASH = "open_cash"
    MOVE_CASH = "move_cash"
    CLOSE_CASH = "close_cash"
    READ_COSTS = "read_costs"
    APPROVE_PRICES = "approve_prices"


class AccessDenied(Exception):
    def __init__(self, reason, *, status=401, station_id=None, operator_id=None, permission=None):
        self.reason = reason
        self.status = status
        self.station_id = station_id
        self.operator_id = operator_id
        self.permission = permission


@dataclass(frozen=True)
class Principal:
    station_id: UUID
    operator_id: UUID
    session_id: UUID
    permissions: frozenset[Permission]
    issued_at: datetime
    expires_at: datetime
    offline_cash_until: datetime | None

    def require(self, permission: Permission):
        if permission not in self.permissions:
            self.forbid("permission", permission)

    def validate_ids(self, station_id: UUID | str, operator_id: UUID | str):
        if (str(station_id), str(operator_id)) != (str(self.station_id), str(self.operator_id)):
            self.forbid("identity_mismatch")

    def forbid(self, reason, permission=None):
        raise AccessDenied(reason, status=403, station_id=self.station_id,
                           operator_id=self.operator_id, permission=permission)


def token_hash(token):
    return sha256(token.encode("ascii")).hexdigest()


def authenticate_station(db, token, *, for_login=False):
    if not token or TOKEN_FORMAT.fullmatch(token) is None:
        raise AccessDenied("station_credential")
    station = db.scalar(select(PosStation).where(PosStation.token_hash == token_hash(token))
                        .with_for_update(read=not for_login))
    if station is None or station.revoked_at is not None or station.expires_at <= utcnow():
        raise AccessDenied("station_credential")
    return station


def _principal(session, operator):
    return Principal(session.station_id, operator.id, session.id, frozenset(map(Permission, operator.permissions)),
                     session.issued_at, session.expires_at, session.offline_cash_until)


def start_session(db, station, username, password):
    now = utcnow()
    window_active = station.login_window_until is not None and station.login_window_until > now
    if window_active and station.login_failures >= LOGIN_LIMIT:
        raise AccessDenied("login_limit", station_id=station.id)
    operator = db.scalar(select(PosOperator).where(PosOperator.username == username.strip().casefold())
                         .with_for_update(read=True))
    verified = verify_password(password, operator.password_hash if operator else local_hash())
    if not verified or operator is None or operator.revoked_at is not None:
        station_id = station.id
        if not window_active:
            station.login_failures = 0
            station.login_window_until = now + LOGIN_WINDOW
        station.login_failures += 1
        db.commit()
        raise AccessDenied("operator_login", station_id=station_id)
    now = utcnow()
    if station.expires_at <= now:
        raise AccessDenied("station_credential")
    token = secrets.token_urlsafe(32)
    expires = min(now + SESSION_LIFETIME, station.expires_at)
    session = PosSession(station_id=station.id, operator_id=operator.id, token_hash=token_hash(token),
                         issued_at=now, expires_at=expires,
                         offline_cash_until=min(now + OFFLINE_CASH_LIFETIME, expires)
                         if Permission.SELL in operator.permissions else None)
    db.add(session)
    db.flush()
    _event(db, "session_started", station_id=station.id, operator_id=operator.id, session_id=session.id)
    principal = _principal(session, operator)
    db.commit()
    return token, principal


def authenticate_session(db, station, token, *, for_logout=False):
    failure = AccessDenied("operator_credential", station_id=station.id)
    if not token or TOKEN_FORMAT.fullmatch(token) is None:
        raise failure
    criteria = (PosSession.token_hash == token_hash(token), PosSession.station_id == station.id)
    operator_id = db.scalar(select(PosSession.operator_id).where(*criteria))
    if operator_id is None:
        raise failure
    # Control paths lock station then operator then session. Keep locks until
    # the caller commits its authorized operation or closes the transaction.
    operator = db.scalar(select(PosOperator).where(PosOperator.id == operator_id).with_for_update(read=True))
    session = db.scalar(select(PosSession).where(*criteria).with_for_update(read=not for_logout))
    if operator.revoked_at is not None or session.revoked_at is not None or session.expires_at <= utcnow():
        raise failure
    return _principal(session, operator)


def end_session(db, principal):
    session = db.get(PosSession, principal.session_id)
    session.revoked_at = utcnow()
    _event(db, "session_ended", station_id=principal.station_id, operator_id=principal.operator_id,
           session_id=principal.session_id)
    db.commit()


def validate_offline_cash(db, principal, authorization_id: UUID, occurred_at: datetime, *,
                          clock_skew=timedelta(0)):
    """Check the original window on sync with a currently authenticated principal.

    A later logout does not invalidate an earlier sale. The caller must
    independently validate the shift and all payments.
    """
    principal.require(Permission.SELL)
    grant = db.get(PosSession, authorization_id, with_for_update={"read": True})
    if (grant is None or grant.station_id != principal.station_id or grant.operator_id != principal.operator_id
            or grant.offline_cash_until is None or occurred_at.utcoffset() is None
            or (grant.revoked_at is not None and occurred_at >= grant.revoked_at)
            or occurred_at >= grant.expires_at
            or occurred_at > utcnow() + clock_skew or not grant.issued_at <= occurred_at < grant.offline_cash_until):
        principal.forbid("offline_cash_window", Permission.SELL)


def _event(db, action, **record):
    db.add(PosAccessEvent(action=action, **record))


def _revoke_sessions(db, key, value, now):
    sessions = (select(PosSession.id).where(key == value, PosSession.revoked_at.is_(None))
                .order_by(PosSession.id).with_for_update())
    db.execute(update(PosSession).where(PosSession.id.in_(sessions)).values(revoked_at=now))


def _identity(db, model, identity_id):
    row = db.get(model, identity_id, with_for_update=True)
    if row is None:
        raise ValueError("Identidad POS desconocida")
    return row


def provision_station(db, *, name=None, station_id=None):
    now = utcnow()
    secret = secrets.token_urlsafe(32)
    if station_id is None:
        name = (name or "").strip()
        if not 1 <= len(name) <= 80:
            raise ValueError("El nombre del puesto debe tener de 1 a 80 caracteres")
        station = PosStation(name=name)
        db.add(station)
    else:
        station = _identity(db, PosStation, station_id)
        _revoke_sessions(db, PosSession.station_id, station.id, now)
    station.token_hash = token_hash(secret)
    station.expires_at = now + STATION_LIFETIME
    station.revoked_at = None
    station.login_failures = 0
    station.login_window_until = None
    db.flush()
    result = (station.id, secret, station.expires_at)
    _event(db, "station_created" if station_id is None else "station_renewed", station_id=station.id)
    db.commit()
    return result


def _password_hash(password):
    if len(password) > 1024 or not password.strip():
        raise ValueError("La contraseña POS no es válida")
    return hash_password(password)


def provision_operator(db, *, username, password, permissions):
    username = username.strip().casefold()
    if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,79}", username) is None:
        raise ValueError("Usá un usuario POS de hasta 80 caracteres (letras, números, punto, guion o guion bajo)")
    typed_permissions = sorted(set(map(Permission, permissions)))
    operator = PosOperator(username=username, password_hash=_password_hash(password), permissions=typed_permissions)
    db.add(operator)
    db.flush()
    identity_id = operator.id
    _event(db, "operator_created", operator_id=identity_id, permissions=typed_permissions)
    db.commit()
    return identity_id


def update_operator(db, operator_id, *, password=None, permissions=None):
    operator = _identity(db, PosOperator, operator_id)
    if password is not None:
        operator.password_hash = _password_hash(password)
        operator.revoked_at = None
        _event(db, "operator_renewed", operator_id=operator.id)
    if permissions is not None:
        operator.permissions = sorted(set(map(Permission, permissions)))
        _event(db, "permissions_changed", operator_id=operator.id, permissions=operator.permissions)
    _revoke_sessions(db, PosSession.operator_id, operator.id, utcnow())
    db.commit()


def revoke_station(db, station_id):
    revoke_station_access(db, station_id)
    db.commit()


def revoke_station_access(db, station_id):
    station = _identity(db, PosStation, station_id)
    now = utcnow()
    station.revoked_at = now
    _revoke_sessions(db, PosSession.station_id, station.id, now)
    _event(db, "station_revoked", station_id=station.id)


def revoke_operator(db, operator_id):
    operator = _identity(db, PosOperator, operator_id)
    now = utcnow()
    operator.revoked_at = now
    _revoke_sessions(db, PosSession.operator_id, operator.id, now)
    _event(db, "operator_revoked", operator_id=operator.id)
    db.commit()
