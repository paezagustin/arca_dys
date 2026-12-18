"""Web Push de vencimientos. No registrar datos de la suscripción ni del mensaje."""
import base64
import hashlib
import json
import os
import re
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import requests
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid
from pywebpush import WebPushException, webpush
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.models.billing import utcnow
from app.models.expiries import PushSubscription as Device
from app.models.settings import User
from app.services import expiries, restock


def private_key():
    path = os.getenv("PUSH_VAPID_PRIVATE_KEY_FILE")
    if not path:
        return None
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
        if isinstance(key, ec.EllipticCurvePrivateKey) and isinstance(key.curve, ec.SECP256R1):
            return key
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm):
        pass
    return None


def public_key():
    key = private_key()
    if not key:
        return ""
    raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def validate(endpoint, p256dh, auth):
    if len(endpoint) > 2048 or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::443)?/[!-~]+", endpoint):
        raise ValueError
    url = urlsplit(endpoint)
    host = url.hostname
    if ("#" in endpoint or "\\" in endpoint or ".." in host or host.startswith(".") or
            (host not in ("fcm.googleapis.com", "updates.push.services.mozilla.com")
             and not host.endswith((".push.apple.com", ".push.services.mozilla.com", ".notify.windows.com")))):
        raise ValueError
    for value, length in ((p256dh, 65), (auth, 16)):
        if not re.fullmatch(r"[A-Za-z0-9_-]{22,87}", value):
            raise ValueError
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        if len(raw) != length or base64.urlsafe_b64encode(raw).decode().rstrip("=") != value:
            raise ValueError
        if length == 65:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def describe(device):
    return dict(id=device.id, label=device.label, days=device.days,
                fingerprint=hashlib.sha256(device.endpoint.encode()).hexdigest())


def subscribe(db, user_id, endpoint, p256dh, auth, label):
    validate(endpoint, p256dh, auth)
    db.scalar(select(User).where(User.id == user_id).with_for_update())
    device = db.scalar(select(Device).where(Device.endpoint == endpoint).with_for_update())
    if not device or device.user_id != user_id:
        if db.scalar(select(func.count(Device.id)).where(Device.user_id == user_id)) >= 10:
            raise OverflowError
        if not device:
            device = Device(endpoint=endpoint)
            db.add(device)
        device.user_id, device.days = user_id, 30
    device.p256dh, device.auth, device.label, device.failures = p256dh, auth, label, 0
    db.flush()
    return describe(device)


class NoRedirects(requests.Session):
    def post(self, url, **kwargs):
        kwargs["allow_redirects"] = False
        return super().post(url, **kwargs)


def send(info, payload, key):
    validate(info["endpoint"], **info["keys"])
    with NoRedirects() as session:
        session.trust_env = False
        try:
            response = webpush(
                subscription_info=info, data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=Vapid(private_key=key), vapid_claims={"sub": "https://dulceysalado.ar"},
                ttl=43200, headers={"Urgency": "normal"}, timeout=8, requests_session=session,
            )
        except WebPushException as error:
            if error.response is None:
                raise
            response = error.response
        return response.status_code


def deliver(db, device, payload, key, sender):
    identifier, owner = device.id, device.user_id
    info = dict(endpoint=device.endpoint, keys=dict(p256dh=device.p256dh, auth=device.auth))
    db.commit()  # Liberar el bloqueo y hacer durable la reserva antes de salir a la red.
    try:
        status = sender(info, payload, key)
    except Exception:
        status = 0
    success = 200 <= status < 300
    current = db.scalar(select(Device).where(Device.id == identifier, Device.user_id == owner,
                                            Device.auth == info["keys"]["auth"]).with_for_update())
    if current:
        current.failures = 0 if success else current.failures + 1
        # Google puede responder 404 o 410 durante los primeros segundos de un alta válida.
        gone = status in (404, 410) and utcnow() - current.created_at > timedelta(minutes=10)
        if gone or current.failures >= 10:
            db.delete(current)
        db.commit()
    return success


def notify_admins(payload):
    if not (key := private_key()):
        return
    with SessionLocal() as db:
        admins = select(Device).where(Device.user_id.in_(select(User.id).where(User.role == "admin")))
        for identifier in list(db.scalars(admins.with_only_columns(Device.id))):
            device = db.scalar(admins.where(Device.id == identifier).with_for_update())
            if device:
                deliver(db, device, payload, key, send)


def message(items):
    late = sum(i["days"] < 0 for i in items)
    count = len(items)
    if late:
        title = f"{late} vencido{'s' if late > 1 else ''}"
        if count > late:
            title += f" y {count - late} por vencer"
    else:
        title = "1 producto por vencer" if count == 1 else f"{count} productos por vencer"
    lines = []
    for item in items[:3]:
        days = item["days"]
        when = ("venció" if days < 0 else "vence hoy" if not days else
                "vence mañana" if days == 1 else f"vence en {days} días")
        lines.append(f"{' '.join(item['name'].split())[:160]} · {when}")
    if count > 3:
        lines.append(f"y {count - 3} más")
    if all(i["stage"] == "anticipado" for i in items):
        title = "Aviso anticipado" if count == 1 else f"{count} avisos anticipados"
    return {"title": title, "body": "\n".join(lines)}


def process(sender=None):
    now = utcnow().astimezone(restock.LOCAL_ZONE)
    if not 9 <= now.hour < 21 or not (key := private_key()):
        return
    day = now.date()
    with SessionLocal() as db:
        pending = select(Device).where(
            Device.last_sent_on.is_(None) | (Device.last_sent_on < day),
            Device.user_id.in_(select(User.id).where(User.role.in_(("admin", "operator")))),
        )
        ids = list(db.scalars(pending.with_only_columns(Device.id)))
        if not ids:
            return
        items = expiries.alerts(db)
        for identifier in ids:
            if not 9 <= utcnow().astimezone(restock.LOCAL_ZONE).hour < 21:
                break
            device = db.scalar(pending.where(Device.id == identifier).with_for_update(skip_locked=True))
            if not device:
                db.rollback()
                continue
            current = {
                f"{i['id']}:{i['expires_on']}:{i['stage'] if i['days'] else 'hoy'}": i
                for i in items if i["stage"] == "anticipado" or i["days"] <= device.days
            }
            seen = set(device.notified)
            fresh = [item for token, item in current.items() if token not in seen]
            if not fresh:
                db.rollback()
                continue
            # Acortar y volver a ampliar el plazo no debe repetir el aviso anticipado.
            cutoff = (day + timedelta(days=expiries.NOTICE_DAYS)).isoformat()
            previous = {token for token in seen if token.endswith(":anticipado") and token.split(":")[1] > cutoff}
            device.notified, device.last_sent_on = sorted(previous.union(current)), day
            deliver(db, device, message(fresh), key, sender or send)
