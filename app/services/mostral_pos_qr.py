"""Cobro atendido. Reservar en PostgreSQL, consultar sin bloqueos y conciliar."""
import re
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

import requests
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert

from app.core import config
from app.models.billing import utcnow
from app.models.mostral_pos import MPQrOrder, PosStation
from app.services import mp
from app.services.mostral_pos_cash import PosCashError, lock_member_shift
from app.services.mostral_pos_payments import lookup_mp_payment
from app.services.mp_inbox import MPInbox
from app.services.payments import provider_date
from contracts.mostral_pos.v1.models import QrOrder, QrStatus

OPEN = ("creating", "waiting", "verifying", "review")
REVIEW = "Revisá el cobro con un responsable antes de volver a cobrar."
RETRY = "Mercado Pago no confirmó el resultado. Consultá esta misma orden."


def _collector():
    return "SIM-OWNER" if config.INTEGRATIONS_MODE == "mock" else config.MP_COLLECTOR_ID


def _configuration(db, principal):
    if not config.MP_QR_ENABLED:
        return None, config.MP_QR_REASON or "El cobro con QR está desactivado."
    if config.INTEGRATIONS_MODE != "mock" and (
            not (config.MP_ACCESS_TOKEN or "").strip() or not re.fullmatch(r"[0-9]{1,64}", _collector())):
        return None, "Falta configurar la cuenta de Mercado Pago."
    station = db.get(PosStation, principal.station_id)
    keys = {station.id.hex}
    if not re.fullmatch(r"[a-f0-9]{32}", station.name):
        keys.add(station.name)
    keys &= config.MP_QR_POS.keys()
    if len(keys) != 1:
        return None, "Revisá la caja QR asignada a este puesto."
    return config.MP_QR_POS[keys.pop()], None


def status(db, principal):
    pos, reason = _configuration(db, principal)
    return QrStatus(enabled=pos is not None, reason=reason)


def _response(db, row):
    state, message = row.state, row.message
    if state == "approved":
        # Una devolución posterior cambia la evidencia, sin volver a ocupar la caja.
        if lookup_mp_payment(db, row.reference, row.amount).state not in {"approved", "linked"}:
            state, message = "review", REVIEW
    return QrOrder(request_id=str(row.request_id), amount=format(row.amount, ".2f"),
                   state=state, reference=row.reference if state in {"approved", "review"} else None,
                   expires_at=row.expires_at, message=message)


def create(db, principal, command):
    key, shift_id, amount = UUID(command.request_id), UUID(command.shift_id), Decimal(command.amount)
    pos, reason = _configuration(db, principal)
    if not pos:
        raise PosCashError(503, "qr_unavailable", reason)
    checked = set()
    while True:
        previous = db.get(MPQrOrder, key)
        if previous:
            if (previous.station_id, previous.shift_id, previous.amount) != (principal.station_id, shift_id, amount):
                raise PosCashError(409, "idempotency_conflict", "Ese pedido QR ya se usó con otros datos.")
            if previous.state == "creating":
                return _refresh(db, key), True
            return _response(db, previous), True

        shift = lock_member_shift(db, principal, command.shift_id)
        if shift.closed_at is not None:
            raise PosCashError(409, "shift_conflict", "El turno está cerrado.")
        now = utcnow()
        created = db.scalar(insert(MPQrOrder).values(
            request_id=key, station_id=principal.station_id, operator_id=principal.operator_id,
            shift_id=shift_id, amount=amount, external_pos_id=pos, collector_id=_collector(),
            state="creating", created_at=now, updated_at=now,
        ).on_conflict_do_nothing().returning(MPQrOrder.request_id))
        if created:
            return _refresh(db, key), False

        # El índice también cubre una caja reasignada a otro puesto.
        if db.get(MPQrOrder, key):
            continue
        other = db.scalar(select(MPQrOrder.request_id).where(MPQrOrder.state.in_(OPEN),
            or_(MPQrOrder.station_id == principal.station_id, MPQrOrder.external_pos_id == pos)))
        if other is None:
            continue
        if other in checked:
            raise PosCashError(409, "qr_busy", "Hay un cobro QR pendiente en esta caja. Revisalo antes de iniciar otro.")
        checked.add(other)
        _refresh(db, other)
        db.commit()


def read(db, principal, request_id, *, cancel=False):
    key = UUID(request_id)
    row = db.get(MPQrOrder, key)
    if not row or row.station_id != principal.station_id:
        raise PosCashError(404, "not_found", "No encontramos esa orden QR.")
    return _refresh(db, key, cancel=cancel)


def _refresh(db, key, *, cancel=False):
    row = db.get(MPQrOrder, key, with_for_update=True, populate_existing=True)
    now = utcnow()
    if row.state not in OPEN:
        return _response(db, row)
    if row.refreshing_until and row.refreshing_until > now:
        return _response(db, row)
    if row.next_refresh and row.next_refresh > now and not (cancel and row.state == "waiting"):
        return _response(db, row)
    if not config.MP_QR_ENABLED or (config.INTEGRATIONS_MODE != "mock" and not config.MP_ACCESS_TOKEN):
        return _response(db, row)

    # Sin intentos previos, ni siquiera uno interrumpido, un rechazo no deja dudas.
    first = row.next_refresh is None and row.refreshing_until is None
    # El plazo permite recuperarse si muere el proceso. Una respuesta tardía no pisa otra.
    deadline = row.refreshing_until = now + timedelta(minutes=2)
    db.flush()
    db.expunge(row)
    db.commit()
    gateway = mp.get_qr_gateway()
    try:
        if _collector() != row.collector_id:
            raise ValueError("Cambió la cuenta receptora")
        _contact(row, gateway, cancel)
        if row.state == "verifying" and row.reference:
            # Publicar el resultado de Orders antes de consultar el pago canónico.
            current = db.get(MPQrOrder, key, with_for_update=True)
            if current.refreshing_until != deadline:
                return _response(db, current)
            _copy_result(current, row)
            db.commit()
            _verify(row, gateway, MPInbox(db.get_bind()))
    except mp.QrRejected:
        row.state, row.message = "failed", "Mercado Pago rechazó la creación del QR."
    except mp.QrDenied:
        if first:
            row.state, row.message = "failed", "Mercado Pago no aceptó el pedido. Avisá a un responsable."
        else:
            row.message = REVIEW if row.state == "review" else RETRY
    except (requests.RequestException, TimeoutError, ConnectionError):
        row.message = REVIEW if row.state == "review" else RETRY
    except (KeyError, IndexError, AttributeError, ValueError, TypeError, ArithmeticError):
        row.state, row.message = "review", REVIEW

    saved = db.get(MPQrOrder, key, with_for_update=True, populate_existing=True)
    if saved.refreshing_until == deadline:
        _copy_result(saved, row)
        saved.refreshing_until = None
        if saved.state == "verifying" and saved.reference:
            evidence = lookup_mp_payment(db, saved.reference, saved.amount).state
            if evidence in {"approved", "linked"}:
                saved.state, saved.message = "approved", None
            elif evidence not in {"unknown", "pending", "authorized", "in_process"}:
                saved.state, saved.message = "review", REVIEW
        # Una revisión puede resolverse sola en MP: volver a mirarla, con menos frecuencia.
        saved.next_refresh = saved.updated_at + timedelta(seconds=60 if saved.state == "review" else 2)
    result = _response(db, saved)
    db.commit()
    return result


def close_review(db, request_id, *, by, note):
    """Liberar una caja trabada, después de que una persona concilió la orden en MP."""
    by, note = by.strip(), note.strip()
    if not by or not note:
        raise ValueError("Indicá quién lo revisó y qué encontró en Mercado Pago.")
    row = db.get(MPQrOrder, request_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise ValueError("No existe esa orden QR.")
    if row.state not in {"creating", "review"}:
        raise ValueError(f"La orden está en «{row.state}»: no necesita cierre manual.")
    now = utcnow()
    if row.refreshing_until and row.refreshing_until > now:
        raise ValueError("Se está consultando a Mercado Pago. Probá en dos minutos.")
    if now - row.created_at < timedelta(minutes=10):
        raise ValueError("El QR todavía puede cobrarse. Esperá diez minutos desde que se inició.")
    if row.reference and lookup_mp_payment(db, row.reference, row.amount).state in {"approved", "linked"}:
        raise ValueError("El pago está acreditado. Consultá la orden desde el puesto.")
    row.state, row.updated_at = "failed", now
    row.message = f"Cerrado por {by}: {note}"[:200]
    db.commit()


def _copy_result(saved, row):
    saved.mp_order_id, saved.reference, saved.expires_at = row.mp_order_id, row.reference, row.expires_at
    saved.state, saved.message, saved.updated_at = row.state, row.message, utcnow()


def _contact(row, gateway, cancel):
    if row.mp_order_id is None:
        # Fuera de la ventana de idempotencia un POST podría crear un segundo cobro.
        if utcnow() - row.created_at >= timedelta(hours=23, minutes=55):
            raise ValueError("Alta incierta demasiado antigua")
        _observe(row, gateway.create(row))
        if not cancel or row.state != "waiting":
            return
    if cancel and row.state == "waiting":
        try:
            raw = gateway.cancel(row)
        except mp.QrConflict:
            raw = gateway.consult(row)
    else:
        raw = gateway.consult(row)
    _observe(row, raw)


def _observe(row, raw):
    items = (raw.get("transactions") or {}).get("payments") or []
    if len(items) > 1:
        raise ValueError("Más de un pago en el QR")
    item = items[0] if items else {}
    reference = mp.payment_reference(item)
    if reference:
        pattern = r"SIM-[A-Za-z0-9_-]{1,46}" if config.INTEGRATIONS_MODE == "mock" else r"[0-9]{1,50}"
        if not re.fullmatch(pattern, reference) or row.reference and reference != row.reference:
            raise ValueError("Referencia QR inconsistente")
        row.reference = reference
    mp.validate_qr(row, raw)
    row.mp_order_id = raw["id"]
    if raw.get("created_date"):
        row.expires_at = provider_date(raw["created_date"]) + timedelta(minutes=5)
    status = raw["status"]
    paid = [item.get("paid_amount", row.amount), raw.get("total_paid_amount", row.amount)]
    if (item and Decimal(str(item["amount"])) != row.amount
            or status == "processed" and any(Decimal(str(value)) != row.amount for value in paid)
            or (raw.get("transactions") or {}).get("refunds")
            or Decimal(str(item.get("refunded_amount", 0))) != 0
            or item.get("status") in {"refunded", "charged_back", "partially_refunded"}):
        raise ValueError("Importe o devolución incompatible")
    row.message = None
    if status == "processed":
        if item.get("status") in {"canceled", "expired", "rejected"}:
            raise ValueError("Estado del pago incompatible")
        row.state = "verifying"
    elif row.state == "verifying" or row.reference or item.get("status") == "processed":
        raise ValueError("Orden con indicios de pago")
    elif status in {"canceled", "expired"}:
        row.state = status
    elif status in {"created", "action_required", "processing"}:
        row.state = "waiting"
    else:
        raise ValueError("Estado de orden inesperado")


def _verify(row, gateway, inbox):
    raw = gateway.qr_payment(row, row.reference)
    if (str(raw["id"]) != row.reference or str(raw["collector_id"]) != row.collector_id
            or Decimal(str(raw["transaction_amount"])) != row.amount or raw["currency_id"] != "ARS"):
        raise ValueError("El pago no coincide con la orden")
    outcome = inbox.record_order_payment(row.mp_order_id, raw)
    if (outcome == "review" or raw["status"] in {"refunded", "partially_refunded", "charged_back"}
            or Decimal(str(raw.get("transaction_amount_refunded", 0))) > 0):
        raise ValueError("Pago devuelto o identidad MP ambigua")
