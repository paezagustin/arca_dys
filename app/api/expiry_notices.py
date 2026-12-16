from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.expiries import Database, Values
from app.models.expiries import PushSubscription as Device
from app.services import expiries, expiry_push as push
from app.web import templates

router = APIRouter(prefix="/vencimientos/notificaciones", tags=["Vencimientos"])


@router.get("")
def index(request: Request, db: Database):
    devices = db.scalars(select(Device).where(Device.user_id == request.state.user.id).order_by(Device.id)).all()
    return templates.TemplateResponse(request=request, name="expiries/notices.html", context={
        **expiries.notices(db), "devices": [push.describe(d) for d in devices], "public_key": push.public_key(),
    })


@router.post("/dispositivos")
def subscribe(request: Request, db: Database, values: Values):
    if not push.private_key():
        raise HTTPException(503, "Los avisos están desactivados.")
    label = str(values.get("label", "")).strip()
    if not 1 <= len(label) <= 80 or "\0" in label:
        raise HTTPException(422, "Revisá el nombre del dispositivo.")
    try:
        data = push.subscribe(db, request.state.user.id, str(values.get("endpoint", "")),
                              str(values.get("p256dh", "")), str(values.get("auth", "")), label)
        db.commit()
        return data
    except ValueError:
        raise HTTPException(422, "La suscripción no es válida.") from None
    except OverflowError:
        raise HTTPException(409, "Ya tenés 10 dispositivos. Quitá uno antes de agregar otro.") from None
    except IntegrityError:
        raise HTTPException(409, "Volvé a intentar la activación.") from None


def owned(db, request, identifier):
    device = db.scalar(select(Device).where(Device.id == identifier, Device.user_id == request.state.user.id)
                       .with_for_update())
    if not device:
        raise HTTPException(404, "No encontramos ese dispositivo.")
    return device


@router.post("/dispositivos/{identifier}/quitar")
def remove(identifier: int, request: Request, db: Database):
    db.delete(owned(db, request, identifier))
    db.commit()
    if "text/html" in request.headers.get("accept", ""):
        return RedirectResponse(router.prefix, status_code=303)
    return {"ok": True}


@router.post("/dispositivos/{identifier}/dias")
def days(identifier: int, request: Request, db: Database, values: Values):
    device = owned(db, request, identifier)
    if values.get("days") not in ("7", "15", "30"):
        raise HTTPException(422, "Elegí 7, 15 o 30 días.")
    device.days = int(values["days"])
    db.commit()
    return {"ok": True}


@router.post("/dispositivos/{identifier}/probar")
def test_device(identifier: int, request: Request, db: Database):
    device = owned(db, request, identifier)
    key = push.private_key()
    if not key:
        raise HTTPException(503, "Los avisos están desactivados.")
    if not push.deliver(db, device, {"title": "ARCA DYS", "body": "Prueba de avisos de vencimiento"}, key, push.send):
        raise HTTPException(502, "No pudimos enviar la prueba. Actualizá la página y volvé a intentar.")
    return {"ok": True}
