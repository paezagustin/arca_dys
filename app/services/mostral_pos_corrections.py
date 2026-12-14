"""Compensaciones del POS sobre una venta confirmada y su evidencia de cobro."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select

from app.models.billing import BillingRequest, BillingReservation
from app.models.credits import CreditMovement
from app.models.mostral_pos import PosCreditPayment, PosOperation, PosSale, PosSaleCorrection, PosSaleCreditRefund, PosSaleMPPayment
from app.models.payment import Payment
from app.models.payment_invoice import PaymentInvoice
from app.services import credits
from app.services.billing import QUEUED_STATES, UNCERTAIN_STATES
from app.services.mostral_pos_access import Permission
from app.services.mostral_pos_cash import PosCashError, invalidate_checkpoint, lock_active_shift
from app.services.mostral_pos_sales import read_sale
from app.services.mp_identity import operational_payment
from contracts.mostral_pos.v1.models import (
    CENT, CorrectedLine, CorrectionAllocation, CorrectionLine, CorrectionOptions, SaleCommand, SaleCorrection,
    SaleCorrections, UnitLine, WeightLine,
)


PAGE_SIZE = 25


def _conflict(message):
    return PosCashError(409, "reconciliation_required", message)


def _sale(db, sale_id, *, lock=False):
    row = db.get(PosSale, UUID(sale_id), with_for_update={"key_share": True} if lock else None)
    if row is None:
        raise PosCashError(404, "not_found", "No encontramos esa venta.")
    return row


def _authorize_read(db, principal, sale_id):
    if Permission.VOID_SALE in principal.permissions:
        return _sale(db, sale_id)
    principal.require(Permission.SELL)
    read_sale(db, principal, sale_id)
    return _sale(db, sale_id)


def _used(db, sale_id):
    quantities, amounts = defaultdict(int), defaultdict(Decimal)
    has_history = False
    for snapshot in db.scalars(select(PosSaleCorrection.snapshot).where(PosSaleCorrection.sale_id == sale_id)):
        has_history = True
        for line in snapshot["lines"]:
            quantities[line["line_no"]] += line["quantity"]
        for part in snapshot["correction"]["allocations"]:
            amounts[part["payment_no"]] += Decimal(part["amount"])
    return quantities, amounts, has_history


def _quantity(line):
    if isinstance(line, UnitLine):
        return line.units
    if isinstance(line, WeightLine):
        return line.net_grams
    return 1


def _value(line, quantity):
    if isinstance(line, WeightLine):
        if quantity == line.net_grams:
            return Decimal(line.amount)
        # Una pesada cobrada en pesos enteros se devuelve en pesos enteros.
        step = Decimal(1) if Decimal(line.amount) == Decimal(line.amount).to_integral_value() else CENT
        return (Decimal(line.reference_price) * quantity / line.price_basis_grams).quantize(step, ROUND_HALF_UP)
    return Decimal(line.amount) * quantity / _quantity(line)


def correction_options(db, principal, sale_id):
    row = _authorize_read(db, principal, sale_id)
    sale = SaleCommand.model_validate(row.snapshot, strict=False)
    quantities, amounts, has_history = _used(db, row.id)
    remaining_lines = [CorrectionLine(line_no=i, quantity=_quantity(line) - quantities[i])
                       for i, line in enumerate(sale.lines, 1) if _quantity(line) > quantities[i]]
    remaining_payments = [CorrectionAllocation(payment_no=i, amount=format(Decimal(payment.amount) - amounts[i], ".2f"))
                          for i, payment in enumerate(sale.payments, 1) if Decimal(payment.amount) > amounts[i]]
    return CorrectionOptions(sale=sale, remaining_lines=remaining_lines, remaining_payments=remaining_payments,
                             can_void=not has_history and Permission.VOID_SALE in principal.permissions)


def correction_history(db, principal, sale_id, cursor):
    row = _authorize_read(db, principal, sale_id)
    query = select(PosSaleCorrection).where(PosSaleCorrection.sale_id == row.id)
    if cursor is not None:
        query = query.where(PosSaleCorrection.id > UUID(cursor))
    rows = list(db.scalars(query.order_by(PosSaleCorrection.id).limit(PAGE_SIZE + 1)))
    items = [SaleCorrection.model_validate(item.snapshot, strict=False) for item in rows[:PAGE_SIZE]]
    return SaleCorrections(items=items, next_cursor=str(rows[PAGE_SIZE - 1].id) if len(rows) > PAGE_SIZE else None)


def _lines(sale, command, quantities, has_history):
    if command.kind == "void" and (has_history or len(command.lines) != len(sale.lines)):
        raise _conflict("La anulación debe abarcar una venta completa que todavía no tenga correcciones.")
    result = []
    for item in command.lines:
        if item.line_no > len(sale.lines):
            raise _conflict("La línea indicada no pertenece a la venta.")
        line = sale.lines[item.line_no - 1]
        before = quantities[item.line_no]
        after = before + item.quantity
        if after > _quantity(line) or (command.kind == "void" and after != _quantity(line)):
            raise _conflict("La cantidad a devolver supera el saldo de la línea o la anulación quedó incompleta.")
        amount = _value(line, after) - _value(line, before)
        result.append(CorrectedLine(line_no=item.line_no, quantity=item.quantity, amount=format(amount, ".2f")))
    return result


def _allocations(sale, command, amounts):
    allocated, cash_from_credit = defaultdict(Decimal), defaultdict(Decimal)
    cash = mp = debt = Decimal(0)
    for part in command.allocations:
        if part.payment_no > len(sale.payments):
            raise _conflict("El componente indicado no pertenece al cobro de la venta.")
        original = sale.payments[part.payment_no - 1]
        amount = Decimal(part.amount)
        allocated[part.payment_no] += amount
        if amounts[part.payment_no] + allocated[part.payment_no] > Decimal(original.amount):
            raise _conflict("La corrección supera el saldo del componente de cobro.")
        if part.credit_payment_id is not None:
            if original.method != "on_account" or amount != amount.to_integral_value():
                raise _conflict("El reintegro de un abono exige un componente fiado y pesos enteros.")
            cash_from_credit[UUID(part.credit_payment_id)] += amount
            cash += amount
        elif original.method == "cash":
            cash += amount
        elif original.method == "mercado_pago":
            mp += amount
        elif original.method == "on_account" and amount == amount.to_integral_value():
            debt += amount
        else:
            raise _conflict("Ese componente requiere conciliación del medio o del saldo entero de Fiados.")
    return allocated, cash_from_credit, cash, mp, debt


def _verify_mp_refunds(db, row, sale, allocations, previous):
    payments = sorted(
        ((sale.payments[i - 1].confirmation_reference, amount + previous[i])
         for i, amount in allocations.items() if sale.payments[i - 1].method == "mercado_pago"),
        key=lambda item: item[0],
    )
    for reference, required in payments:
        payment = db.scalar(select(Payment).join(PosSaleMPPayment, PosSaleMPPayment.payment_id == Payment.id)
                            .where(PosSaleMPPayment.sale_id == row.id, Payment.id_payment_mp == reference,
                                   operational_payment()).with_for_update(of=Payment))
        raw = payment.raw_json if payment is not None and isinstance(payment.raw_json, dict) else {}
        try:
            refunded = Decimal(str(raw.get("transaction_amount_refunded", 0)))
        except ArithmeticError:
            refunded = Decimal(0)
        if (payment is None or payment.status not in {"refunded", "partially_refunded"}
                or raw.get("currency_id") != "ARS" or not refunded.is_finite() or refunded < required):
            raise _conflict("ARCA todavía no verificó en Mercado Pago un reintegro por ese importe.")


def _correct_credit(db, row, sale, shift, operation, note, cash_from_credit, debt):
    if not cash_from_credit and not debt:
        return None
    account = credits.customer(db, sale.customer_id, lock=True)
    purchase = db.scalar(select(CreditMovement).where(CreditMovement.pos_operation_id == row.id))
    if purchase is None or purchase.kind != "purchase" or purchase.customer_id != account.id:
        raise _conflict("La venta fiada requiere conciliar primero su compra original.")
    for credit_payment_id, amount in cash_from_credit.items():
        source = db.execute(
            select(PosCreditPayment.cash_amount, CreditMovement.customer_id, CreditMovement.account_seq)
            .join(CreditMovement, CreditMovement.pos_operation_id == PosCreditPayment.id)
            .join(PosOperation, PosOperation.id == PosCreditPayment.id)
            .where(PosCreditPayment.id == credit_payment_id, CreditMovement.kind == "payment",
                   CreditMovement.deleted_at.is_(None), PosOperation.occurred_at <= operation.occurred_at)
        ).one_or_none()
        used = db.scalar(select(func.coalesce(func.sum(PosSaleCreditRefund.amount), 0))
                         .where(PosSaleCreditRefund.credit_payment_id == credit_payment_id))
        if (source is None or source.customer_id != account.id or source.account_seq <= purchase.account_seq
                or used + amount > source.cash_amount):
            raise _conflict("El abono en efectivo indicado no cubre ese reintegro de la venta fiada.")
    if not debt:
        return None
    try:
        movement = credits.record_locked_movement(
            db, account, key=str(uuid4()), digest=operation.command_hash, kind="pos_return", delta=-debt,
            day=shift.business_date, note=note, actor="Mostral POS", pos_operation_id=operation.id,
        )
    except credits.InsufficientBalance:
        raise _conflict("La reducción supera la deuda vigente. Revisá los abonos antes de corregir.") from None
    return movement.id


def _fiscal_context(db, sale_id):
    payment_ids = select(PosSaleMPPayment.payment_id).where(PosSaleMPPayment.sale_id == sale_id)
    reserved = select(BillingReservation.request_id).where(BillingReservation.payment_id.in_(payment_ids))
    requests = list(db.scalars(select(BillingRequest)
                               .where(or_(BillingRequest.pos_sale_id == sale_id, BillingRequest.id.in_(reserved)))
                               .order_by(BillingRequest.id).with_for_update()))
    if any(request.state in {*QUEUED_STATES, *UNCERTAIN_STATES} for request in requests):
        raise _conflict("La solicitud fiscal sigue en curso. Recuperá su resultado antes de corregir la venta.")
    invoice_ids = set(db.scalars(select(PaymentInvoice.invoice_id).where(PaymentInvoice.payment_id.in_(payment_ids))))
    invoice_ids.update(request.invoice_id for request in requests if request.invoice_id is not None)
    marked = db.scalar(select(Payment.id).where(Payment.id.in_(payment_ids), Payment.registered_arca.is_(True)).limit(1))
    request = next((item for item in requests if item.pos_sale_id == sale_id), None)
    return request, sorted(invoice_ids), bool(invoice_ids or marked is not None)


def record_correction(db, principal, command, operation_id, received_at):
    shift = lock_active_shift(db, principal, command, received_at)
    row = _sale(db, command.sale_id, lock=True)
    sale = SaleCommand.model_validate(row.snapshot, strict=False)
    if command.occurred_at < sale.occurred_at:
        raise _conflict("La corrección debe ocurrir después de la venta.")
    request, invoice_ids, fiscal_review = _fiscal_context(db, row.id)
    quantities, previous, has_history = _used(db, row.id)
    lines = _lines(sale, command, quantities, has_history)
    total = sum((Decimal(line.amount) for line in lines), Decimal(0))
    allocations, cash_from_credit, cash, mp, debt = _allocations(sale, command, previous)
    if cash + mp + debt != total:
        raise _conflict("El reparto de la corrección debe sumar el importe de las líneas.")
    _verify_mp_refunds(db, row, sale, allocations, previous)
    movement_id = _correct_credit(db, row, sale, shift, db.get(PosOperation, operation_id),
                                  command.reason.strip(), cash_from_credit, debt)
    snapshot = SaleCorrection(
        correction=command, received_at=received_at, lines=lines, total=format(total, ".2f"),
        cash_refund=format(cash, ".2f"), mp_refund=format(mp, ".2f"), debt_reduction=format(debt, ".2f"),
        credit_movement_id=movement_id, fiscal_request_id=request.id if request else None,
        fiscal_invoice_id=request.invoice_id if request else None,
        related_invoice_ids=invoice_ids, fiscal_review_required=fiscal_review,
    )
    db.add(PosSaleCorrection(id=operation_id, sale_id=row.id, shift_id=shift.id, station_id=principal.station_id,
                             kind=command.kind, amount=total, cash_refund=cash, mp_refund=mp, debt_reduction=debt,
                             fiscal_request_id=snapshot.fiscal_request_id, snapshot=snapshot.model_dump(mode="json")))
    if cash_from_credit:
        db.flush()
        db.add_all(PosSaleCreditRefund(correction_id=operation_id, credit_payment_id=key, amount=amount)
                   for key, amount in cash_from_credit.items())
    invalidate_checkpoint(db, shift.id, principal.station_id)
