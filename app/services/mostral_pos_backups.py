"""El servidor guarda el archivo opaco. Nunca abre SQLite ni extrae datos de clientes."""
import json
from datetime import timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import delete, func, select

from app.models.billing import utcnow
from app.models.mostral_pos import PosBackup, PosCashCheckpoint, PosSale
from app.services.mostral_pos_cash import BUENOS_AIRES, PosCashError

MAX_SIZE = 32 * 1024 * 1024


def last_sequence(db, station_id, shift_id):
    values = [0]
    for model, field in ((PosSale, PosSale.station_sale_seq), (PosCashCheckpoint, PosCashCheckpoint.last_sale_seq)):
        values.append(db.scalar(select(func.max(field)).where(
            model.station_id == station_id, model.shift_id == shift_id)) or 0)
    values.extend(db.scalars(select(PosBackup.sequences[str(shift_id)].as_integer()).where(
        PosBackup.station_id == station_id)))
    return max(value for value in values if value is not None)


def _manifest(content, station_id):
    try:
        end = content.index(b"\n", 0, 512 * 1024)
        data = json.loads(content[:end])
        if (data["station_id"] != str(station_id) or type(data["version"]) is not int
                or not 1 <= data["version"] <= 10000 or not isinstance(data["sequences"], dict)
                or not content.startswith(b"\x1f\x8b\x08", end + 1)
                or sha256(memoryview(content)[end + 1:]).hexdigest() != data["gzip_sha256"]):
            raise ValueError
        for shift, seq in data["sequences"].items():
            if str(UUID(shift)) != shift or type(seq) is not int or not 0 <= seq < 2**31:
                raise ValueError
        return data
    except (KeyError, ValueError, TypeError, RecursionError):
        raise PosCashError(422, "invalid_backup", "Revisá el archivo y el puesto de la copia.") from None


def store_backup(db, station_id, content):
    # El llamador mantiene bloqueado el puesto durante deduplicación y rotación.
    manifest = _manifest(content, station_id)
    digest = sha256(content).hexdigest()
    scope = PosBackup.station_id == station_id
    received = db.scalar(select(PosBackup.received_at).where(scope, PosBackup.sha256 == digest))
    if received is None:
        received = utcnow()
        # Si una restauración retrocede, la rotación no debe olvidar números ya informados.
        # El manifiesto original de esta copia sigue intacto dentro del archivo.
        known = manifest["sequences"]
        for previous in db.scalars(select(PosBackup.sequences).where(scope)):
            for shift, seq in previous.items():
                known[shift] = max(seq, known.get(shift, 0))
        db.add(PosBackup(station_id=station_id, received_at=received, sha256=digest, size=len(content),
                         version=manifest["version"], sequences=known, content=content))
        db.flush()
        cutoff = received.astimezone(BUENOS_AIRES).date() - timedelta(days=13)
        days = set()
        rows = db.execute(select(PosBackup.id, PosBackup.received_at).where(scope)
                          .order_by(PosBackup.received_at.desc(), PosBackup.id.desc()))
        expired = []
        for index, (key, timestamp) in enumerate(rows):
            day = timestamp.astimezone(BUENOS_AIRES).date()
            if index >= 10 and (day < cutoff or day in days):
                expired.append(key)
            days.add(day)
        if expired:
            db.execute(delete(PosBackup).where(scope, PosBackup.id.in_(expired)))
    db.commit()
    return {"sha256": digest, "received_at": received}
