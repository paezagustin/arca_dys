import logging
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.mostral_pos import PREFIX
from app.services.mostral_pos_access import (
    AccessDenied, Permission, Principal, authenticate_session, authenticate_station, end_session, start_session,
)

router = APIRouter(prefix=PREFIX)
logger = logging.getLogger(__name__)


def error_response(status, code, message):
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse({"code": code, "message": message}, status_code=status, headers=headers)


async def access_error(_request, error: AccessDenied):
    # Only server-derived IDs and fixed reasons. No body, URL, headers or credentials.
    logger.warning("Mostral POS denegado | motivo=%s | puesto=%s | operador=%s | permiso=%s",
                   error.reason, error.station_id, error.operator_id, error.permission)
    if error.status == 403:
        return error_response(403, "forbidden", "La operación no está autorizada.")
    return error_response(401, "authentication_required", "Se requieren credenciales válidas de puesto y operador.")


def _single_header(request, name):
    values = request.headers.getlist(name)
    return values[0] if len(values) == 1 else None


def _station_token(request):
    return _single_header(request, "x-mostral-station-token")


def _operator_token(request):
    authorization = _single_header(request, "authorization") or ""
    scheme, _, value = authorization.partition(" ")
    return value if scheme.lower() == "bearer" else None


def _authenticate(request, db, *, for_logout=False):
    station = authenticate_station(db, _station_token(request))
    return authenticate_session(db, station, _operator_token(request), for_logout=for_logout)


def authenticated_pos(request: Request, db: Session = Depends(get_db)) -> Principal:
    return _authenticate(request, db)


def require_permission(permission: Permission):
    def dependency(principal: Principal = Depends(authenticated_pos)) -> Principal:
        principal.require(permission)
        return principal

    return dependency


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Annotated[str, Field(min_length=1, max_length=80)]
    password: Annotated[SecretStr, Field(min_length=1, max_length=1024)]


class OfflineCash(BaseModel):
    authorization_id: UUID
    valid_from: datetime
    valid_until: datetime


class SessionInfo(BaseModel):
    station_id: UUID
    operator_id: UUID
    expires_at: datetime
    permissions: list[Permission]
    offline_cash: OfflineCash | None


class LoginResult(SessionInfo):
    operator_token: str


def _session_info(principal):
    offline = None
    if principal.offline_cash_until is not None:
        offline = OfflineCash(authorization_id=principal.session_id, valid_from=principal.issued_at,
                              valid_until=principal.offline_cash_until)
    return SessionInfo(station_id=principal.station_id, operator_id=principal.operator_id,
                       expires_at=principal.expires_at, permissions=sorted(principal.permissions), offline_cash=offline)


@router.post("/session", status_code=201)
def login(form: Login, request: Request, db: Session = Depends(get_db)) -> LoginResult:
    station = authenticate_station(db, _station_token(request), for_login=True)
    token, principal = start_session(db, station, form.username, form.password.get_secret_value())
    return LoginResult(**_session_info(principal).model_dump(), operator_token=token)


@router.get("/session")
def session_info(principal: Principal = Depends(authenticated_pos)) -> SessionInfo:
    return _session_info(principal)


@router.delete("/session", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    end_session(db, _authenticate(request, db, for_logout=True))
    return Response(status_code=204)
