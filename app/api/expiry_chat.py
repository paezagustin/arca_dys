"""Adaptador JSON privado. Operaciones de chat."""
import json
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api import chat, expense_chat
from app.api.chat.common import integrity_error
from app.core.database import get_db
from app.core.expiry_chat import EXPENSE_OPERATIONS, ROUTES, authenticate
from app.models.settings import User
from app.services import expiries, restock

router = APIRouter()
Identifier = Annotated[int, Field(ge=1, le=2147483647)]
REASONS = {label.lower(): key for key, label in expiries.REASONS.items()}
FIELDS = {
    "producto_id": "product_id", "vence": "expires_on", "lote": "lot", "cantidad": "quantity",
    "unidad": "unit", "ubicacion": "location", "nota": "notes", "confirmar_duplicado": "confirm",
    "version": "version", "avisar_dias": "notice_days",
}


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Search(Input):
    texto: str = Field(min_length=1, max_length=180)


class Listing(Input):
    dias: int = Field(default=30, ge=0, le=36500)
    incluir_vencidos: bool = True
    producto: Identifier = None


class Batch(Input):
    items: list = Field(min_length=1, max_length=20)


DateText = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]


class Suggestion(Input):
    producto_id: Identifier
    vence: DateText
    cantidad: float = Field(default=None, gt=0, lt=10**9)
    unidad: str = Field(default="", min_length=1, max_length=160)


class Suggestions(Input):
    items: list[Suggestion] = Field(min_length=1, max_length=20)


class Edit(Input):
    avisar_dias: int = Field(default=None, ge=1, le=365)
    vence: DateText = None
    lote: str = Field(default="", max_length=100)
    cantidad: float = Field(default=None, gt=0, lt=10**9)
    unidad: str = Field(default="", max_length=160)
    nota: str = Field(default="", max_length=1000)
    confirmar_duplicado: str = Field(default="", pattern=r"^[0-9]+:[0-9]+(,[0-9]+:[0-9]+)*$")


class Item(Edit):
    producto_id: Identifier
    vence: DateText
    ubicacion: str = Field(default="", max_length=160)
    clave: str = Field(default=None, min_length=1, max_length=128)


class Correction(Edit):
    id: Identifier
    version: Identifier


class Close(Input):
    id: Identifier
    version: Identifier
    motivo: Literal["vendido", "retirado", "descartado"]


def control(row):
    data = {key: row[field] for key, field in FIELDS.items() if field in row and field != "confirm"}
    data.update(id=row["id"], estado="abierto" if row["status"] == "open"
                else expiries.REASONS[row["status"]].lower())
    days = row.get("notice_days") or expiries.NOTICE_DAYS
    remaining = (date.fromisoformat(row["expires_on"]) - expiries.today()).days
    data.update(avisar_dias=days, en_aviso=row["status"] == "open" and remaining <= days)
    if remaining < 0:
        data["aviso"] = "La fecha ya pasó."
    return data


def search(db, args):
    products = expiries.products(db, args.texto)
    opened = expiries.open_by_product(db, [p["id"] for p in products])
    return {"productos": [
        {"id": p["id"], "nombre": p["name"], "presentacion": p["presentation"],
         "codigo_barras": p["barcode"],
         "abiertos": [control(row) for row in opened[p["id"]]]}
        for p in products
    ]}


def listing(db, args):
    report = expiries.listing(db, args.producto, "open", "")
    return {"hoy": report["today"], "controles": [
        dict(control(row), nombre=row["product"]["name"], presentacion=row["product"]["presentation"],
             dias=row["days"])
        for row in report["items"]
        if row["days"] <= args.dias and (args.incluir_vencidos or row["days"] >= 0)
    ]}


def write(db, actor, model, raw):
    try:
        args = model.model_validate(raw)
        fields = args.model_dump(exclude_unset=True)
        values = {FIELDS[key]: value for key, value in fields.items() if key in FIELDS}
        if ("cantidad" in fields) != ("unidad" in fields):
            raise ValueError("Completá cantidad y unidad juntas.")
        if model is Item:
            # Una confirmación o un reintento conserva la identidad original.
            excluded = {"clave", "confirmar_duplicado"}
            if args.avisar_dias is None:
                excluded.add("avisar_dias")  # Conservar las claves previas a 0049.
            identity = ["clave", args.clave] if args.clave else ["datos", args.model_dump(exclude=excluded)]
            values["request_key"] = uuid5(NAMESPACE_URL, json.dumps(["expiry", actor, identity], sort_keys=True))
            result = expiries.create(db, values, actor)
        else:
            if model is Close:
                values["reason"] = REASONS[args.motivo]
            elif not values.keys() - {"version", "confirm"}:
                raise ValueError("Indicá qué dato corregir.")
            result = expiries.change(db, args.id, values, actor, close=model is Close)
        db.commit()
        return {"control": control(result)}
    except expiries.Matches as error:
        return {"error": "duplicado", "existentes": [control(row) for row in error.items],
                "confirmar_duplicado": error.confirm, "mensaje": str(error)}
    except restock.Conflict:
        return {"error": "conflicto", "mensaje": "Revisá la versión, el estado o la clave antes de repetir."}
    except (ValidationError, LookupError):
        return {"error": "datos_invalidos", "mensaje": "Revisá el control, la presentación y los campos."}
    except ValueError as error:
        return {"error": "datos_invalidos", "mensaje": str(error)}
    finally:
        # Cada ítem libera sus bloqueos, incluso ante una coincidencia.
        db.rollback()


def unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


async def payload(request: Request):
    channel, operation = ROUTES[request.scope["path"]]
    username, explicit = authenticate(request, channel)
    if request.query_params or request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(400, "Solicitud inválida")
    try:
        section = request.scope["path"].split("/")[2]
        data = json.loads((await request.body()).decode(), object_pairs_hook=unique_keys,
                          parse_float=Decimal if section != "vencimientos" else float)
        json.dumps(data, ensure_ascii=False, allow_nan=False, default=str).encode()
    except (ValueError, RecursionError):
        raise HTTPException(400, "JSON inválido") from None
    return username, explicit, channel, operation, data


def endpoint(request: Request, params: Annotated[tuple, Depends(payload)], db: Annotated[Session, Depends(get_db)]):
    username, explicit, channel, operation, data = params
    try:
        actor = db.scalar(select(User.id).where(
            User.username == username, User.role == "operator", User.active.is_(True)
        ))
        if actor is None:
            if explicit:
                raise HTTPException(403, "Operador no habilitado")
            raise HTTPException(503, "Canal no disponible")
        section = request.scope["path"].split("/")[2]
        if section in chat.MODULES:
            return chat.handle(db, section, channel, actor, username, operation, data, request.app.state)
        if operation in EXPENSE_OPERATIONS:
            return expense_chat.handle(db, channel, actor, operation, data)
        if operation == "sugerir_aviso":
            items = Suggestions.model_validate(data).items
            values = [dict(product_id=i.producto_id, quantity=i.cantidad, unit=i.unidad, expires_on=i.vence)
                      for i in items]
            return {"resultados": [dict(producto_id=i.producto_id, vence=i.vence, **suggestion)
                                   for i, suggestion in zip(items, expiries.suggest_notices(db, values))]}
        if operation == "buscar_producto_vencimiento":
            return search(db, Search.model_validate(data))
        if operation == "listar_vencimientos":
            return listing(db, Listing.model_validate(data))
        if operation == "sugerir_ofertas":
            Input.model_validate(data)
            return {"productos": expiries.offer_suggestions(db)}
        if operation == "cargar_vencimientos":
            return {"resultados": [write(db, actor, Item, item) for item in Batch.model_validate(data).items]}
        return write(db, actor, Close if operation == "cerrar_vencimiento" else Correction, data)
    except ValueError:
        raise HTTPException(422, "Datos inválidos") from None
    except IntegrityError:
        db.rollback()
        return integrity_error()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Operación no confirmada") from None


for path in ROUTES:
    router.add_api_route(path, endpoint, methods=["POST"], include_in_schema=False)
