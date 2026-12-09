"""Ensayo de RASPI-2 en TechPaez: alarmas, caídas, corte de Internet y restauración.

Ejecutar desde la raíz del repositorio con RASPI2_SOURCE apuntando a ella:
    python -X utf8 deploy/monitoring/qa/run_scenarios.py
Levanta el proyecto Compose raspi2-monitor-qa con datos ficticios y lo retira al final.
"""
import json
import os
import subprocess
import sys
import time

COMPOSE = ["docker", "compose", "-f", "deploy/monitoring/compose.replica.yml"]
ALL = ("servicios", "latido", "ultima_venta", "cola", "lotes")
UP = {name: True for name in ALL}
FAILED = []


def sh(*args, check=True, capture=True):
    result = subprocess.run([*COMPOSE, *args], capture_output=capture, text=True, encoding="utf-8")
    if check and result.returncode:
        raise SystemExit(f"Falló {' '.join(args)}:\n{result.stdout}\n{result.stderr}")
    return result.stdout


def sql(statement):
    sh("exec", "-T", "arca-db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "arca_qa", "-d", "arca_raspi2",
       "-qAt", "-c", statement)


def monitor():
    out = sh("run", "--rm", "--no-deps", "monitor", "--once")
    return {line["check"]: line for line in map(json.loads, filter(None, out.splitlines()))}


def scenario(title, expected, prepare=None):
    if prepare:
        prepare()
    results = monitor()
    got = {name: results[name]["ok"] for name in ALL}
    ok = all(got[name] == expected.get(name, True) for name in ALL)
    print(f"\n{'OK ' if ok else 'ERR'} {title}")
    for name in ALL:
        mark = "UP  " if got[name] else "DOWN"
        extra = f" [push: {results[name]['push_error']}]" if "push_error" in results[name] else ""
        print(f"     {mark} {name}: {results[name]['msg']}{extra}")
    if not ok:
        FAILED.append(title)
    return results


def wait_arca():
    for _ in range(60):
        out = sh("exec", "-T", "arca", "python", "-c",
                 "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health').read().decode())",
                 check=False)
        if '"status":"ok"' in out.replace(" ", ""):
            return
        time.sleep(1)
    raise SystemExit("ARCA no respondió")


def main():
    sh("--profile", "monitor", "down", "-v", check=False)
    try:
        sh("up", "-d", "--pull", "never", "arca-db", "arca", "dys", "receptor")
        wait_arca()
        sql(open("deploy/monitoring/qa/seed.sql", encoding="utf-8").read())
        sql(open("deploy/monitoring/monitor-role.sql", encoding="utf-8").read())

        scenario("Base: turno abierto, dos puestos reportando", UP)

        def forbidden():
            out = subprocess.run([*COMPOSE, "exec", "-T", "-e", "PGPASSWORD=ficticio-lectura", "arca-db", "psql",
                                  "-h", "localhost", "-U", "mostral_monitor", "-d", "arca_raspi2", "-At", "-c",
                                  "SELECT count(*) FROM credit_customers"], capture_output=True, text=True)
            write = subprocess.run([*COMPOSE, "exec", "-T", "-e", "PGPASSWORD=ficticio-lectura", "arca-db", "psql",
                                    "-h", "localhost", "-U", "mostral_monitor", "-d", "arca_raspi2", "-At", "-c",
                                    "UPDATE pos_stations SET name = name"], capture_output=True, text=True)
            denied = "permission denied" in out.stderr and ("read-only" in write.stderr or "permission denied" in write.stderr)
            print(f"\n{'OK ' if denied else 'ERR'} Rol de monitor sin acceso a Fiados ni escritura")
            print("     " + out.stderr.strip().splitlines()[-1])
            print("     " + write.stderr.strip().splitlines()[-1])
            if not denied:
                FAILED.append("rol de sólo lectura")
        forbidden()

        scenario("Puesto Kirchner sin latido hace 25 min", {"latido": False}, lambda: sql(
            "UPDATE pos_catalog_status SET received_at = now() - interval '25 min' WHERE station_id = '00000000-0000-4000-8000-0000000000b2'"))
        scenario("Kirchner vuelve a reportar", UP, lambda: sql(
            "UPDATE pos_catalog_status SET received_at = now() WHERE station_id = '00000000-0000-4000-8000-0000000000b2'"))

        sql("UPDATE pos_catalog_status SET pending_sales = 3, received_at = now() WHERE station_id = '00000000-0000-4000-8000-0000000000a1'")
        scenario("Cristi informa 3 ventas pendientes (primera lectura)", UP)
        time.sleep(4)
        scenario("Las 3 pendientes siguen sin bajar", {"cola": False}, lambda: sql(
            "UPDATE pos_catalog_status SET received_at = now() WHERE station_id = '00000000-0000-4000-8000-0000000000a1'"))
        scenario("La cola de Cristi se vacía", UP, lambda: sql(
            "UPDATE pos_catalog_status SET pending_sales = 0, received_at = now() WHERE station_id = '00000000-0000-4000-8000-0000000000a1'"))

        scenario("Venta tardía sin conciliar", {"lotes": False}, lambda: sql(
            "INSERT INTO pos_late_sales (id, shift_id, station_id, operator_id, command_hash, snapshot, received_at) VALUES "
            "('00000000-0000-4000-8000-000000000020', '00000000-0000-4000-8000-000000000010', '00000000-0000-4000-8000-0000000000b2', "
            "'00000000-0000-4000-8000-000000000002', repeat('3', 64), '{}', now() - interval '12 min')"))
        scenario("Publicación de precios con 3 intentos fallidos", {"lotes": False}, lambda: sql(
            "UPDATE pos_late_sales SET resolved_at = now(), resolved_by = 9001, resolution_note = 'QA conciliada';"
            "INSERT INTO supplier_price_publications (id, approved_by, approved_at, attempts, retry_at, last_error) VALUES "
            "('00000000-0000-4000-8000-000000000030', 9001, now(), 3, now(), 'DYS no respondió')"))
        scenario("Publicación reintentada y terminada", UP, lambda: sql(
            "UPDATE supplier_price_publications SET finished_at = now(), last_error = NULL"))

        scenario("Sin ventas desde hace 4 h con el turno abierto", {"ultima_venta": False}, lambda: sql(
            "UPDATE pos_operations SET occurred_at = now() - interval '4 hours';"
            "UPDATE pos_cash_shifts SET opened_at = now() - interval '4 hours'"))
        scenario("Turno cerrado: sin exigencia de ventas ni latido", UP, lambda: sql(
            "UPDATE pos_cash_shifts SET closed_at = now(), counted_cash = 1000"))
        sql("UPDATE pos_cash_shifts SET closed_at = NULL, counted_cash = NULL, opened_at = now() - interval '10 min';"
            "UPDATE pos_operations SET occurred_at = now() - interval '2 min'")
        scenario("Turno reabierto con venta reciente", UP)

        scenario("Catálogo DYS caído", {"servicios": False}, lambda: sh("stop", "dys"))
        scenario("Catálogo DYS restaurado", UP, lambda: sh("start", "dys"))
        scenario("ARCA (API) congelada", {"servicios": False}, lambda: sh("pause", "arca"))
        scenario("ARCA restaurada", UP, lambda: sh("unpause", "arca"))
        scenario("Base de ARCA congelada", {name: False for name in ALL}, lambda: sh("pause", "arca-db"))
        sh("unpause", "arca-db")
        wait_arca()
        scenario("Base de ARCA restaurada", UP)

        results = scenario("Uptime Kuma caído: el monitor sigue y registra el fallo de envío", UP,
                           lambda: sh("stop", "receptor"))
        if not all("push_error" in results[name] for name in ALL):
            FAILED.append("Kuma caído sin error de envío registrado")
        scenario("Uptime Kuma restaurado", UP, lambda: sh("start", "receptor"))
        time.sleep(1)

        internet = sh("run", "--rm", "--no-deps", "--entrypoint", "python", "monitor", "-c",
                      "import socket\ntry:\n socket.create_connection(('1.1.1.1', 443), 3); print('CON INTERNET')\n"
                      "except OSError as e: print('SIN INTERNET', type(e).__name__)")
        print(f"\n{'OK ' if 'SIN INTERNET' in internet else 'ERR'} Red de la réplica sin salida a Internet: {internet.strip()}")
        if "SIN INTERNET" not in internet:
            FAILED.append("aislamiento de Internet")
        scenario("Corte de Internet: los chequeos locales siguen funcionando", UP)

        events = json.loads(sh("exec", "-T", "receptor", "python", "-c",
                               "import urllib.request;print(urllib.request.urlopen('http://localhost:3001/eventos').read().decode())"))
        downs = sum(1 for event in events if event["status"] == "down")
        print(f"\nEventos recibidos por el receptor tras restaurarlo: {len(events)} ({downs} caídas)")
    finally:
        sh("--profile", "monitor", "down", "-v", check=False)
    print("\nRESULTADO:", "FALLÓ " + ", ".join(FAILED) if FAILED else "todos los escenarios correctos")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
