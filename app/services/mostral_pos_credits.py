"""Private POS access to the same Fiados accounts the web uses."""

from hashlib import sha256
from uuid import uuid4

from sqlalchemy import select

from app.models.credits import CreditCustomer, CreditMovement
from app.services import credits
from app.services.mostral_pos_cash import PosCashError
from app.utils.text import normalized
from contracts.mostral_pos.v1.models import CreditAccount, CreditAccounts, CreditMovement as Movement, CreditMovements


PAGE_SIZE = 25


def _cursor_scope(kind, value):
    return sha256(f"{kind}:{value}".encode()).hexdigest()[:24]


def _cursor_position(cursor, scope):
    if cursor is None:
        return None
    prefix, _, position = cursor.partition(".")
    if (prefix == scope and 1 <= len(position) <= 10 and position.isascii() and position.isdecimal()
            and position[0] != "0" and int(position) <= 2_147_483_647):
        return int(position)
    raise PosCashError(422, "invalid_request", "El cursor no corresponde a esta consulta.")


def _account(row, balance):
    return CreditAccount(customer_id=row.id, name=row.name, alias=row.alias, phone=row.phone or None,
                         balance=format(balance, ".2f"), version=row.version)


def _account_not_found():
    return PosCashError(404, "not_found", "No encontramos esa cuenta de Fiados.")


def search_accounts(db, query, cursor):
    if "\x00" in query:
        raise PosCashError(422, "invalid_request", "Revisá los datos de la búsqueda.")
    query = normalized(query)
    scope = _cursor_scope("accounts", query)
    after = _cursor_position(cursor, scope)
    statement = credits.accounts_statement(query, include_phone=True).order_by(None).order_by(CreditCustomer.id)
    if after is not None:
        statement = statement.where(CreditCustomer.id > after)
    rows = db.execute(statement.limit(PAGE_SIZE + 1)).all()
    items = [_account(row, balance) for row, balance in rows[:PAGE_SIZE]]
    next_cursor = f"{scope}.{items[-1].customer_id}" if len(rows) > PAGE_SIZE else None
    return CreditAccounts(items=items, next_cursor=next_cursor)


def read_account(db, customer_id):
    row = db.execute(credits.accounts_statement().where(CreditCustomer.id == customer_id)).one_or_none()
    if row is None:
        raise _account_not_found()
    return _account(*row)


def read_movements(db, customer_id, cursor):
    scope = _cursor_scope("movements", customer_id)
    before = _cursor_position(cursor, scope)
    if db.get(CreditCustomer, customer_id) is None:
        raise _account_not_found()
    statement = select(CreditMovement).where(CreditMovement.customer_id == customer_id,
                                             CreditMovement.deleted_at.is_(None))
    if before is not None:
        statement = statement.where(CreditMovement.account_seq < before)
    rows = db.scalars(statement.order_by(CreditMovement.account_seq.desc()).limit(PAGE_SIZE + 1)).all()
    items = [Movement(movement_id=row.id, account_seq=row.account_seq, kind=row.kind,
                      delta=format(row.delta, ".2f"), business_date=row.entry_date,
                      operation_id=None, sale_id=None) for row in rows[:PAGE_SIZE]]
    next_cursor = f"{scope}.{items[-1].account_seq}" if len(rows) > PAGE_SIZE else None
    return CreditMovements(items=items, next_cursor=next_cursor)


def register_customer(db, _principal, command, _operation_id, _received_at):
    if not normalized(command.name) or "\x00" in command.name or "\x00" in command.alias:
        raise PosCashError(422, "invalid_request", "Revisá el nombre y el alias de la persona.")
    values = {"name": command.name, "alias": command.alias, "phone": command.phone}
    # Form IDs belong to Fiados. The POS operation owns its separate, durable receipt.
    try:
        return credits.create_customer(db, values, str(uuid4()), check_exact=True).id
    except credits.SimilarCustomers:
        raise PosCashError(409, "customer_conflict",
                           "Hay una posible coincidencia de nombre o teléfono. Revisá la cuenta en Fiados.") from None
    except ValueError:
        raise PosCashError(422, "invalid_request", "Revisá los datos de la persona.") from None
