import gzip
import json
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import inspect, select

from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.models.billing import utcnow
from app.models.mostral_pos import PosBackup, PosBackupDownload
from app.services import mostral_pos_backups as backups
from test_migrations import migrate, scratch_database
from test_mostral_pos_access import SESSION, credentials, identities, pos
from test_mostral_pos_cash import desks, open_desk
from test_mostral_pos_sales import SALES, sale, seller_desk


URL = PREFIX + "/backups"
BOARD = "/caja-mostral/copias"


def archive(station, number, sequences=None):
    payload = gzip.compress(f"datos ficticios privados {number}".encode(), mtime=0)
    return json.dumps(dict(station_id=str(station[0]), version=12, sequences=sequences or {},
                           gzip_sha256=sha256(payload).hexdigest())).encode() + b"\n" + payload


def test_station_upload_is_bounded_and_admin_download_audited(pos, identities, client, caplog, monkeypatch):
    front, back, _ = identities
    headers = credentials(front)
    content = archive(front, 1)
    assert pos.get(URL, headers=headers).json()["station_id"] == str(front[0])
    assert pos.post(URL, content=content).status_code == 401
    assert pos.post(URL, headers=credentials(back), content=content).status_code == 422
    assert pos.post(URL, headers=headers, content=content[:-1]).status_code == 422
    monkeypatch.setattr(backups, "MAX_SIZE", len(content))
    assert pos.post(URL, headers=headers, content=content + b"x").status_code == 413
    saved = pos.post(URL, headers=headers, content=content)
    assert saved.status_code == 200
    assert saved.json()["sha256"] == sha256(content).hexdigest()
    assert pos.post(URL, headers=headers, content=content).json() == saved.json()
    with SessionLocal() as db:
        row = db.scalars(select(PosBackup)).one()
        key = row.id
        assert row.size == len(content) and row.version == 12
    path = f"{BOARD}/{key}"
    assert pos.post(path, headers=headers, follow_redirects=False).status_code == 303
    assert path in client.get(BOARD).text
    assert client.post(path, headers={"x-csrf-token": "incorrecto"}).status_code == 403
    downloaded = client.post(path)
    assert downloaded.headers["cache-control"] == "no-store"
    assert downloaded.content == content
    with SessionLocal() as db:
        event = db.scalars(select(PosBackupDownload)).one()
        assert event.admin_id and event.backup_id == key and event.station_id == front[0]
        assert event.sha256 == saved.json()["sha256"]
    assert "datos ficticios privados" not in caplog.text and front[1] not in caplog.text


def test_session_sequence_by_drawer_shift_and_station(pos, desks, identities):
    front, back, _ = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2])
    assert pos.post(SALES, headers=seller.headers, json=sale(seller, shift)).status_code == 201
    assert pos.get(SESSION, headers=seller.headers).json()["last_sale_seq"] == 1
    data = archive(front.station, 1, {shift: 9})
    assert pos.post(URL, headers=credentials(front.station), content=data).status_code == 200
    assert pos.get(SESSION, headers=seller.headers).json()["last_sale_seq"] == 9
    assert pos.get(SESSION, headers=back.headers).json()["last_sale_seq"] == 0
    for n in range(11):
        assert pos.post(URL, headers=credentials(front.station), content=archive(front.station, n)).status_code == 200
    assert pos.get(SESSION, headers=seller.headers).json()["last_sale_seq"] == 9


def test_retention_per_station_and_local_day(pos, identities, monkeypatch):
    front, back, _ = identities
    start = utcnow().replace(hour=16, minute=0)
    monkeypatch.setattr(backups, "utcnow", lambda: stamp)
    for n in range(30):
        stamp = start + timedelta(days=min(n, 16), minutes=n)
        assert pos.post(URL, headers=credentials(front), content=archive(front, n)).status_code == 200
    assert pos.post(URL, headers=credentials(back), content=archive(back, 1)).status_code == 200
    with SessionLocal() as db:
        rows = db.scalars(select(PosBackup).where(PosBackup.station_id == front[0])).all()
        assert {r.content for r in rows} == {archive(front, n) for n in [*range(3, 16), *range(20, 30)]}
        assert db.scalars(select(PosBackup).where(PosBackup.station_id == back[0])).one()


def test_backup_schema_roundtrip(scratch_database):
    before, after = "0054_credit_daily_sale", "0055_pos_backups"
    migrate(scratch_database, before)
    migrate(scratch_database, after)
    assert inspect(scratch_database).has_table("pos_backups")
    migrate(scratch_database, before, downgrade=True)
    assert not inspect(scratch_database).has_table("pos_backup_downloads")
    migrate(scratch_database, after)
