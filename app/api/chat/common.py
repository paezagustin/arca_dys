"""Tipos, identidad de comandos y fronteras transaccionales del chat."""
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BeforeValidator, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.expense_chat import DateText, Input
from app.services import business, credits, restock
from app.services.listings import business_today

Id = Annotated[int, Field(ge=1, le=2147483647)]
Pesos = Annotated[int, Field(gt=0, lt=10**16)]
Key = Annotated[str, Field(min_length=1, max_length=128)]
Text = Annotated[str, Field(min_length=1, max_length=180)]


def parse_uuid(value):
    if not isinstance(value, str):
        raise ValueError("Indicá un UUID.")
    return UUID(value)


Uuid = Annotated[UUID, BeforeValidator(parse_uuid)]


class Page(Input):
    pagina: int = Field(default=1, ge=1)


class Period(Input):
    desde: DateText = None
    hasta: DateText = None

    def dates(self, maximum=93, *, today_only=False):
        today = business_today()
        start = business.record_date(self.desde) if self.desde else (today if today_only else today.replace(day=1))
        end = business.record_date(self.hasta) if self.hasta else today
        if not 0 <= (end - start).days < maximum:
            raise ValueError(f"Revisá el período. Podés consultar hasta {maximum} días.")
        return start, end


def pages(page):
    return dict(total=page.total, pagina=page.number, paginas=page.pages)


def money(value):
    return None if value is None else format(Decimal(str(value)), ".2f")


def required(db, model, identifier, message):
    row = db.get(model, identifier)
    if row is None:
        raise LookupError(message)
    return row


def repeated(existed, **result):
    result["ya_registrado"] = existed
    if existed:
        result["mensaje"] = "Ya estaba registrado. Para cargar otro igual, mandá una clave nueva."
    return result


def failure(code, message, **extra):
    return dict(error=code, mensaje=message, **extra)


def integrity_error():
    return failure("conflicto", "Los datos cambiaron mientras guardabas. Revisá el registro antes de repetir.")


def canonical(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else str(value.normalize())
    if isinstance(value, dict):
        return {key: canonical(v) for key, v in value.items()}
    if isinstance(value, list):
        return [canonical(v) for v in value]
    return value


@dataclass(frozen=True)
class Context:
    channel: str
    actor: int
    username: str
    operation: str
    state: object

    @property
    def author(self):
        if len(self.username) > 73:
            raise ValueError("El nombre del operador admite hasta 73 caracteres para firmar en Fiados.")
        return f"{self.username} (chat)"

    def key(self, db, args, **normalized):
        if args.clave:
            identity = ["clave", args.clave]
        else:
            data = args.model_dump(exclude={"clave"})
            data.update(normalized)
            identity = ["datos", canonical(data)]
        key = uuid5(NAMESPACE_URL, json.dumps([self.operation, self.channel, self.actor, identity],
                                              sort_keys=True, default=str))
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"chat:{key}", 0))))
        return str(key)


def transaction(db, action, ctx, args):
    try:
        # Los servicios web pueden hacer commit. La conexión pertenece a la
        # transacción exterior hasta haber armado toda la respuesta.
        with Session(bind=db.connection(), autoflush=False, join_transaction_mode="rollback_only") as work:
            result = action(work, ctx, args)
            work.flush()
        if "error" in result:
            db.rollback()
        else:
            db.commit()
        return result
    except IntegrityError:
        return integrity_error()
    except (restock.Conflict, credits.CreditConflict, business.VersionConflict) as error:
        return failure("conflicto", str(error))
    except LookupError as error:
        return failure("no_encontrado", str(error))
    except ValidationError:
        return failure("datos_invalidos", "Revisá los datos y los importes.")
    except (OverflowError, ArithmeticError):
        return failure("datos_invalidos", "Revisá las fechas y los importes.")
    except ValueError as error:
        return failure("datos_invalidos", str(error))
    finally:
        db.rollback()
