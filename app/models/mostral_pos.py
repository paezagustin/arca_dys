from uuid import uuid4

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Uuid
from sqlalchemy.dialects.postgresql import ARRAY

from app.core.database import Base
from app.models.billing import utcnow


class PosStation(Base):
    __tablename__ = "pos_stations"
    id = Column(Uuid, primary_key=True, default=uuid4)
    name = Column(String(80), nullable=False, unique=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True))
    login_failures = Column(Integer, nullable=False, default=0)
    login_window_until = Column(DateTime(timezone=True))


class PosOperator(Base):
    __tablename__ = "pos_operators"
    id = Column(Uuid, primary_key=True, default=uuid4)
    username = Column(String(80), nullable=False, unique=True)
    password_hash = Column(String(256), nullable=False)
    permissions = Column(ARRAY(String(32)), nullable=False)
    revoked_at = Column(DateTime(timezone=True))


class PosSession(Base):
    __tablename__ = "pos_sessions"
    id = Column(Uuid, primary_key=True, default=uuid4)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"), nullable=False, index=True)
    operator_id = Column(Uuid, ForeignKey("pos_operators.id"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    issued_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    offline_cash_until = Column(DateTime(timezone=True))
    revoked_at = Column(DateTime(timezone=True))


class PosAccessEvent(Base):
    __tablename__ = "pos_access_events"
    id = Column(Integer, primary_key=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    action = Column(String(32), nullable=False)
    station_id = Column(Uuid, ForeignKey("pos_stations.id"))
    operator_id = Column(Uuid, ForeignKey("pos_operators.id"))
    session_id = Column(Uuid, ForeignKey("pos_sessions.id"))
    permissions = Column(ARRAY(String(32)))
