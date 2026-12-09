"""Monitor de Mostral POS para Uptime Kuma (RASPI-2).

Sólo lee. Consulta servicios HTTP de la LAN y, con un rol PostgreSQL de sólo
lectura, el estado de los puestos en ARCA. Cada chequeo se envía a un monitor
«Push» de Uptime Kuma. Si este proceso se detiene, Kuma marca los cinco
monitores como caídos por falta de latido.

Configuración: JSON en MOSTRAL_MONITOR_CONFIG (fuera de Git, contiene los
tokens push). La URL de la base va en MOSTRAL_MONITOR_DATABASE_URL.
Uso: python mostral_monitor.py [--once] [--dry-run]
"""
import json
import os
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import psycopg2

CHECKS = ("servicios", "latido", "ultima_venta", "cola", "lotes")
DEFAULTS = {"interval_s": 60, "heartbeat_max_min": 10, "sale_max_min": 180, "queue_max_min": 15,
            "publication_max_attempts": 3, "http_timeout_s": 5, "http": []}

OPEN_STATIONS = """
SELECT st.id::text, st.name, cs.received_at, cs.pending_sales
FROM pos_cash_shifts sh
JOIN pos_cash_shift_stations ss ON ss.shift_id = sh.id
JOIN pos_stations st ON st.id = ss.station_id
LEFT JOIN pos_catalog_status cs ON cs.station_id = st.id
WHERE sh.closed_at IS NULL AND st.revoked_at IS NULL
ORDER BY st.name"""
LAST_SALE = """
SELECT max(o.occurred_at), count(*) FILTER (WHERE sh.closed_at IS NULL)
FROM pos_sales s JOIN pos_operations o ON o.id = s.id JOIN pos_cash_shifts sh ON sh.id = s.shift_id"""
OPEN_SHIFT = "SELECT min(opened_at) FROM pos_cash_shifts WHERE closed_at IS NULL"
LATE_SALES = "SELECT count(*), min(received_at) FROM pos_late_sales WHERE resolved_at IS NULL"
FAILED_PUBLICATIONS = """
SELECT count(*) FROM supplier_price_publications
WHERE finished_at IS NULL AND last_error IS NOT NULL AND attempts >= %s"""


def now():
    return datetime.now(timezone.utc)


def minutes(since, at):
    return (at - since).total_seconds() / 60


def check_http(targets, timeout):
    """Disponibilidad. TLS sin verificar: certificados locales autofirmados de la LAN."""
    insecure = ssl.create_default_context()
    insecure.check_hostname = False
    insecure.verify_mode = ssl.CERT_NONE
    failures = []
    for target in targets:
        try:
            with urllib.request.urlopen(target["url"], timeout=timeout, context=insecure) as response:
                body = response.read(4096)
                expected = target.get("expect_json")
                if expected and any(json.loads(body).get(k) != v for k, v in expected.items()):
                    failures.append(f"{target['name']}: respuesta inesperada")
        except Exception as exc:  # noqa: BLE001 - cualquier fallo es indisponibilidad
            failures.append(f"{target['name']}: {type(exc).__name__}")
    if failures:
        return False, "Caídos: " + "; ".join(failures)
    return True, f"{len(targets)} servicios responden"


def check_database(db, config, state, at):
    results = {}
    with db.cursor() as cur:
        cur.execute(OPEN_STATIONS)
        stations = cur.fetchall()
        cur.execute(OPEN_SHIFT)
        (opened_at,) = cur.fetchone()

        silent = [f"{name} ({'sin reporte' if seen is None else f'{minutes(seen, at):.0f} min'})"
                  for _, name, seen, _ in stations
                  if seen is None or minutes(seen, at) > config["heartbeat_max_min"]]
        if opened_at is None:
            results["latido"] = (True, "Sin turno abierto")
        elif silent:
            results["latido"] = (False, "Puestos sin latido: " + ", ".join(silent))
        else:
            results["latido"] = (True, f"{len(stations)} puestos reportando")

        cur.execute(LAST_SALE)
        last_sale, open_sales = cur.fetchone()
        age = None if last_sale is None else minutes(last_sale, at)
        text = "Sin ventas sincronizadas" if age is None else f"Última venta sincronizada hace {age:.0f} min"
        reference = last_sale or opened_at
        stale = opened_at is not None and minutes(max(reference, opened_at), at) > config["sale_max_min"]
        results["ultima_venta"] = (not stale, text + (f"; turno abierto, {open_sales} ventas" if opened_at else ""))

        pending_since = state.setdefault("pending_since", {})
        stuck = []
        for station_id, name, _, pending in stations:
            if pending:
                since = datetime.fromisoformat(pending_since.setdefault(station_id, at.isoformat()))
                if minutes(since, at) > config["queue_max_min"]:
                    stuck.append(f"{name} ({pending} pendientes hace {minutes(since, at):.0f} min)")
            else:
                pending_since.pop(station_id, None)
        active = {station_id for station_id, *_ in stations}
        for station_id in list(pending_since):
            if station_id not in active:
                del pending_since[station_id]
        results["cola"] = (not stuck, "Cola atascada: " + ", ".join(stuck) if stuck else "Colas al día")

        cur.execute(LATE_SALES)
        late, oldest = cur.fetchone()
        cur.execute(FAILED_PUBLICATIONS, (config["publication_max_attempts"],))
        (publications,) = cur.fetchone()
        problems = []
        if late:
            problems.append(f"{late} ventas tardías sin conciliar (la más antigua hace {minutes(oldest, at):.0f} min)")
        if publications:
            problems.append(f"{publications} publicaciones de precios con error")
        results["lotes"] = (not problems, "; ".join(problems) if problems else "Sin lotes fallidos")
    return results


def push(config, name, ok, message):
    query = urllib.parse.urlencode({"status": "up" if ok else "down", "msg": message[:250], "ping": ""})
    url = f"{config['push_base'].rstrip('/')}/{config['tokens'][name]}?{query}"
    with urllib.request.urlopen(url, timeout=config["http_timeout_s"]) as response:
        response.read()


def run_once(config, state, dry_run=False):
    at = now()
    results = {"servicios": check_http(config["http"], config["http_timeout_s"])}
    try:
        with psycopg2.connect(os.environ["MOSTRAL_MONITOR_DATABASE_URL"], connect_timeout=5) as db:
            db.set_session(readonly=True)
            results.update(check_database(db, config, state, at))
    except psycopg2.Error as exc:
        reason = f"Base de ARCA inaccesible: {type(exc).__name__}"
        results.update({name: (False, reason) for name in CHECKS if name != "servicios"})
    for name in CHECKS:
        ok, message = results[name]
        line = {"at": at.isoformat(timespec="seconds"), "check": name, "ok": ok, "msg": message}
        if not dry_run:
            try:
                push(config, name, ok, message)
            except Exception as exc:  # noqa: BLE001 - Kuma caído no debe detener el resto
                line["push_error"] = type(exc).__name__
        print(json.dumps(line, ensure_ascii=False), flush=True)
    return results


def load_state(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (FileNotFoundError, ValueError):
        return {}


def save_state(path, state):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle)
    os.replace(tmp, path)


def main(argv):
    with open(os.environ["MOSTRAL_MONITOR_CONFIG"], encoding="utf-8") as handle:
        config = {**DEFAULTS, **json.load(handle)}
    state_path = os.environ.get("MOSTRAL_MONITOR_STATE", "/var/lib/mostral-monitor/state.json")
    state = load_state(state_path)
    while True:
        run_once(config, state, dry_run="--dry-run" in argv)
        save_state(state_path, state)
        if "--once" in argv:
            return 0
        time.sleep(config["interval_s"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
