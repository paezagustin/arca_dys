"""Private POS access to the same Fiados accounts the web uses."""

from decimal import Decimal
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import select

from app.models.credits import CreditCustomer, CreditMovement
from app.models.mostral_pos import PosCreditPayment, PosOperation, PosSaleCorrection
from app.services import credits
from app.services.mostral_pos_cash import (
    PosCashError, invalidate_checkpoint, lock_active_shift, net_cash, require_verified_electronic,
)
from app.services.mostral_pos_payments import confirm_mp_payments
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


def creation_ids(db, rows):
    # En las cuentas web derivamos una referencia estable sin publicar la clave del formulario.
    ids = {row.id: str(uuid5(NAMESPACE_URL, "mostral:customer:" + row.entry_key)) for row in rows}
    if ids:
        receipt = PosOperation.receipt
        for operation, resource in db.execute(select(PosOperation.id, receipt["resource_id"].astext).where(
                receipt["operation_type"].astext == "create_customer",
                receipt["resource_id"].astext.in_([str(key) for key in ids]))):
            ids[int(resource)] = str(operation)
    return ids


def _account(row, balance, creation_id):
    return CreditAccount(creation_id=creation_id, customer_id=row.id, name=row.name, alias=row.alias, phone=row.phone or None,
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
    ids = creation_ids(db, [row for row, _ in rows[:PAGE_SIZE]])
    items = [_account(row, balance, ids[row.id]) for row, balance in rows[:PAGE_SIZE]]
    next_cursor = f"{scope}.{items[-1].customer_id}" if len(rows) > PAGE_SIZE else None
    return CreditAccounts(items=items, next_cursor=next_cursor)


def read_account(db, customer_id):
    row = db.execute(credits.accounts_statement().where(CreditCustomer.id == customer_id)).one_or_none()
    if row is None:
        raise _account_not_found()
    return _account(*row, creation_ids(db, [row[0]])[customer_id])


def read_movements(db, customer_id, cursor):
    scope = _cursor_scope("movements", customer_id)
    before = _cursor_position(cursor, scope)
    if db.get(CreditCustomer, customer_id) is None:
        raise _account_not_found()
    statement = (select(CreditMovement, PosSaleCorrection.sale_id)
                 .outerjoin(PosSaleCorrection, PosSaleCorrection.id == CreditMovement.pos_operation_id)
                 .where(CreditMovement.customer_id == customer_id, CreditMovement.deleted_at.is_(None)))
    if before is not None:
        statement = statement.where(CreditMovement.account_seq < before)
    rows = db.execute(statement.order_by(CreditMovement.account_seq.desc()).limit(PAGE_SIZE + 1)).all()
    items = [Movement(movement_id=row.id, account_seq=row.account_seq, kind="reversal" if row.kind == "pos_return" else row.kind,
                      delta=format(row.delta, ".2f"), business_date=row.entry_date,
                      operation_id=str(row.pos_operation_id) if row.pos_operation_id is not None else None,
                      sale_id=str(row.pos_operation_id) if row.kind == "purchase" and row.pos_operation_id is not None
                      else (str(sale_id) if sale_id is not None else None))
             for row, sale_id in rows[:PAGE_SIZE]]
    next_cursor = f"{scope}.{items[-1].account_seq}" if len(rows) > PAGE_SIZE else None
    return CreditMovements(items=items, next_cursor=next_cursor)


def register_customer(db, _principal, command, _operation_id, _received_at, *, recovered_id=None):
    if not normalized(command.name) or "\x00" in command.name or "\x00" in command.alias:
        raise PosCashError(422, "invalid_request", "Revisá el nombre y el alias de la persona.")
    values = {"name": command.name, "alias": command.alias, "phone": command.phone}
    # Form IDs belong to Fiados. The POS operation owns its separate, durable receipt.
    try:
        if command.offline:
            # El UUID del puesto es la operación de alta. Nunca fusionar por teléfono.
            row = credits.create_customer(db, dict(values, distinct_person="1"), str(uuid4()),
                                          recovered_id=recovered_id)
            if row.phone:
                row.possible_duplicate = db.scalar(select(CreditCustomer.id).where(
                    CreditCustomer.id != row.id, CreditCustomer.phone == row.phone).limit(1)) is not None
            return row.id
        return credits.create_customer(db, values, str(uuid4()), check_exact=True, recovered_id=recovered_id).id
    except credits.SimilarCustomers:
        raise PosCashError(409, "customer_conflict",
                           "Hay una posible coincidencia de nombre o teléfono. Revisá la cuenta en Fiados.") from None
    except ValueError:
        raise PosCashError(422, "invalid_request", "Revisá los datos de la persona.") from None


def record_credit_movement(db, customer_id, *, operation_id, kind, delta, business_date, offline=False, after_close=False):
    try:
        account = credits.customer(db, customer_id, lock=True)
    except LookupError:
        raise _account_not_found() from None
    try:
        return credits.record_locked_movement(
            db, account, key=str(uuid4()), digest=db.get(PosOperation, operation_id).command_hash,
            kind=kind, delta=delta, day=business_date, note="", actor="Mostral POS",
            pos_operation_id=operation_id, offline=offline, after_close=after_close,
        )
    except credits.CreditConflict as error:
        raise PosCashError(422, "invalid_request", str(error)) from None
    except credits.InsufficientBalance:
        raise PosCashError(422, "insufficient_balance", "El abono supera el saldo pendiente.") from None
    except ValueError:
        raise PosCashError(409, "reconciliation_required", "El saldo resultante supera el rango de Fiados.") from None


def collect_credit(db, principal, command, operation_id, received_at):
    shift = lock_active_shift(db, principal, command, received_at)
    require_verified_electronic(db, [p for p in command.payments if p.method != "mercado_pago"])
    amount = Decimal(command.amount)
    db.add(PosCreditPayment(id=operation_id, shift_id=shift.id, station_id=principal.station_id,
                           amount=amount, cash_amount=net_cash(command.payments),
                           snapshot=command.model_dump(mode="json")))
    db.flush()
    confirm_mp_payments(db, operation_id, command.payments, credit=True)
    movement = record_credit_movement(db, command.customer_id, operation_id=operation_id, kind="payment",
                                      delta=-amount, business_date=shift.business_date, offline=command.offline,
                                      after_close=shift.closed_at is not None)
    if shift.closed_at is None:
        invalidate_checkpoint(db, shift.id, principal.station_id)
    return movement.id
