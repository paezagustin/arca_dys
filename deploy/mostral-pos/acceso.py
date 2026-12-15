"""Corte local de ARCA-72. Los comandos con datos privados nunca heredan la consola."""
import argparse
import io
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tarfile
import time
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path("/home/pi/arca_dys")
PRIVATE = Path.home() / ".config/arca-dys-access"
ACTIVE = PRIVATE / "docker-compose.mostral-pos.yml"
FILES = [ROOT / "docker-compose.prod.yml", PRIVATE / "docker-compose.access.yml",
         PRIVATE / "docker-compose.restock.yml"]
BASE = ["docker", "compose", "-p", "arca_dys", "--env-file", ".env.prod"]
for file in FILES:
    BASE.extend(["-f", str(file)])
APP = "fastapi_app"
HOST = "arcadys.dulceysalado.ar"
LAN = IPv4Network("192.168.0.0/24")
PI = "192.168.0.80"
SESSION = "/api/mostral/pos/v1/session"
LOCAL = "http://127.0.0.1:8001"


class Error(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Error(message)


def run(*args, timeout=25):
    result = subprocess.run(args, capture_output=True, timeout=timeout)
    require(result.returncode == 0, f"Falló {args[0]} durante la verificación u operación indicada.")
    return result.stdout.decode().strip()


def inspect(name):
    return json.loads(run("docker", "inspect", name))[0]


def request(url, status, *options):
    code = run("curl", "-q", "--noproxy", "*", "-sS", "--max-time", "8",
               "-o", "/dev/null", "-w", "%{http_code}", *options, url)
    require(code == str(status), f"Se esperaba HTTP {status} y se recibió {code}.")


def logged(path, status, seconds):
    for _ in range(seconds):
        lines = run("docker", "logs", "--since", "4m", "--tail", "2000", APP)
        match = re.search(r'(\d+\.\d+\.\d+\.\d+):\d+ - "GET ' + re.escape(path)
                          + r' HTTP/[\d.]+" (\d{3})\b', lines)
        if match:
            require(int(match[2]) == status, f"Uvicorn respondió {match[2]}, se esperaba {status}.")
            return match[1]
        time.sleep(1)
    raise Error("No se vio la consulta de control en el registro de Uvicorn.")


def peer():
    path = "/health?control=" + secrets.token_hex(10)
    request(LOCAL + path, 200)
    address = logged(path, 200, 5)
    gateways = {n["Gateway"] for n in inspect(APP)["NetworkSettings"]["Networks"].values()}
    require(address in gateways and IPv4Address(address) not in LAN and
            any(IPv4Address(address) in IPv4Network(net) for net in
                ("172.16.0.0/12", "10.0.0.0/8", "192.168.0.0/16")),
            "El origen de loopback no coincide con una puerta privada de Docker fuera de la LAN.")
    return address


def check_proxy():
    print("Verificando Traefik, listener y ruta PWA.")
    proxy = run("docker", "ps", "-q", "--filter", "label=com.docker.compose.project=arca-dys-pwa",
                "--filter", "label=com.docker.compose.service=https")
    info = inspect(proxy)
    flags = [s.lower() for s in info["Config"]["Cmd"]]
    require(info["HostConfig"]["NetworkMode"] == "host" and
            "--entrypoints.lan.address=192.168.0.80:443/tcp" in flags and
            "--providers.file.filename=/etc/traefik/routes.yml" in flags and
            not any("forwardedheaders" in s or "proxyprotocol" in s for s in flags) and
            not any(s.upper().startswith("TRAEFIK_") for s in info["Config"]["Env"]),
            "Revisar red, opciones y confianza de Traefik.")
    data = subprocess.check_output(["docker", "cp", proxy + ":/etc/traefik/routes.yml", "-"],
                                   stderr=subprocess.DEVNULL, timeout=10)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        require(archive.extractfile("routes.yml").read() == (HERE.parent / "pwa/routes.yml").read_bytes(),
                "La ruta instalada difiere de deploy/pwa/routes.yml.")
    require(all(line.split()[3] == "127.0.0.1:8001"
                for line in run("ss", "-Hlt", "-n", "sport = :8001").splitlines()),
            "Hay otro listener del backend.")
    request("https://" + HOST + SESSION, 404, "--resolve", HOST + ":443:" + PI)


def public_denied():
    print("Comprobando el bloqueo de ngrok sin usar el webhook.")
    agent = inspect("ngrok")
    require(agent["State"]["Running"] and agent["NetworkSettings"]["Ports"].get("4040/tcp")
            == [{"HostIp": "127.0.0.1", "HostPort": "4040"}] and
            agent["HostConfig"]["NetworkMode"] != "host",
            "Revisar el inspector privado del agente ngrok.")
    tunnels = json.loads(run("curl", "-q", "--noproxy", "*", "-fsS", "--max-time", "5",
                             "http://127.0.0.1:4040/api/tunnels"))["tunnels"]
    urls = [t["public_url"] for t in tunnels if t["public_url"].startswith("https://")]
    require(len(urls) == 1 and re.fullmatch(r"https://[a-zA-Z0-9.-]+", urls[0]),
            "No se identificó un único túnel HTTPS en el inspector local.")
    for method in ("GET", "POST"):
        request(urls[0] + SESSION, 403, "-X", method, "-H", "ngrok-skip-browser-warning: 1")


def check_lan(expected, station, gateway):
    path = SESSION + "?control=" + secrets.token_hex(10)
    print(f"En el puesto {station}, ejecutá en los próximos 150 s (esperado {expected}):",
          f'\ncurl -q --noproxy "*" -i https://{HOST}{path}', flush=True)
    observed = logged(path, expected, 150)
    # Sin el overlay Uvicorn puede ignorar XFF y registrar el puente.
    require(observed == station or (expected == 404 and observed == gateway),
            "La IP observada no coincide con el puesto.")


def verify(enabled, gateway, station=None):
    print("Verificando salud, origen del proxy y rechazos.")
    for _ in range(45):
        try:
            health = json.loads(run("curl", "-q", "--noproxy", "*", "-fsS", "--max-time", "2",
                                    LOCAL + "/health"))
            if health == {"status": "ok", "environment": "production", "integrations": "production"}:
                break
        except (Error, ValueError):
            pass
        time.sleep(1)
    else:
        raise Error("No se recuperó /health en modo productivo.")
    require(peer() == gateway, "Cambió la puerta del backend.")
    request(LOCAL + SESSION, 404, "-H", "Host: " + HOST)
    # Reproducir la conexión del intermediario local también al recuperar sin puesto.
    request(LOCAL + SESSION, 401 if enabled else 404, "-H", "Host: " + HOST,
            "-H", "X-Forwarded-For: 192.168.0.10", "-H", "X-Forwarded-Proto: https")
    for host, ip, scheme in [(HOST, "10.10.1.2", "https"), ("otro.invalid", "192.168.0.10", "https"),
                             (HOST, "192.168.0.10", "http")]:
        request(LOCAL + SESSION, 404, "-H", "Host: " + host, "-H", "X-Forwarded-For: " + ip,
                "-H", "X-Forwarded-Proto: " + scheme)
    check_proxy()
    public_denied()
    if station:
        check_lan(401 if enabled else 404, station, gateway)


def recreate(command):
    run(*command, "up", "-d", "--no-deps", "--no-build", "--pull", "never",
        "--force-recreate", "fastapi", timeout=180)


def change(apply, restore):
    try:
        apply()
    except BaseException:
        print("Falló el cambio. Recuperando el estado anterior.", flush=True)
        try:
            restore()
        except BaseException:
            raise Error("RECUPERACIÓN SIN CONFIRMAR. Revisar fastapi y el respaldo privado.") from None
        print("Estado anterior recuperado.")
        raise


def validate(enabled, gateway):
    current = inspect(APP)
    require(current["State"]["Running"] and current["NetworkSettings"]["Ports"].get("8000/tcp")
            == [{"HostIp": "127.0.0.1", "HostPort": "8001"}], "Revisar publicación de fastapi.")
    config = current["Config"]
    require(config["Cmd"] == ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
            and not config["Entrypoint"] and not any(v.startswith(("UVICORN_", "APP_ENV_FILE="))
                                                   for v in config["Env"]), "Arranque Uvicorn inesperado.")
    os.environ["POS_PROXY_IP"] = gateway
    candidate = BASE + ["-f", str(ACTIVE if enabled else HERE / "compose.yml")]
    before, after = [json.loads(run(*cmd, "config", "--format", "json"))["services"]["fastapi"]
                     for cmd in (BASE, candidate)]
    image = before.get("image")
    require(image and image == config["Image"] and
            run("docker", "image", "inspect", "-f", "{{.Id}}", image) == current["Image"],
            "La imagen fijada no coincide con la instalada.")
    env = before["environment"]
    require(not any(env.get(key) for key in ("MOSTRAL_POS_HOSTS", "MOSTRAL_POS_CLIENT_NETWORKS"))
            and env.get("FORWARDED_ALLOW_IPS", "127.0.0.1") in ("127.0.0.1", gateway, ""),
            "Revisar la configuración previa de POS o proxies.")
    env.update(MOSTRAL_POS_HOSTS=HOST, MOSTRAL_POS_CLIENT_NETWORKS=str(LAN), FORWARDED_ALLOW_IPS=gateway)
    require(before == after, "El overlay cambia algo más que las tres variables previstas.")
    command = candidate if enabled else BASE
    digest = run(*command, "config", "--hash", "fastapi").split()[-1]
    require(config["Labels"].get("com.docker.compose.config-hash") == digest and
            run(*command, "ps", "-q", "fastapi") == current["Id"],
            "El Compose efectivo difiere del contenedor. Revisar overlays y versión de Compose.")
    run("docker", "exec", APP, "python", "-B", "-c", """
from app.core.database import engine
from sqlalchemy import text
from pathlib import Path
from alembic.config import Config
from alembic.script import ScriptDirectory
import uvicorn
if (uvicorn.__version__ != '0.54.0' or not Path('app/manage_mostral_pos.py').is_file()
        or '@router.get("/session")' not in Path('app/api/mostral_pos.py').read_text()):
    raise SystemExit(1)
with engine.connect() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    revision = db.execute(text('SELECT version_num FROM alembic_version')).scalar_one()
    if revision != '0040_merge_restock_simple' or revision != ScriptDirectory.from_config(Config('alembic.ini')).get_current_head():
        raise SystemExit(1)
""")
    return current["Image"]


def main():
    import fcntl

    parser = argparse.ArgumentParser()
    parser.add_argument("accion", choices=["aplicar", "volver"])
    parser.add_argument("--confirmar", action="store_true")
    parser.add_argument("--puesto", type=IPv4Address)
    args = parser.parse_args()
    os.umask(0o077)
    os.chdir(ROOT)
    require(HERE == ROOT / "deploy/mostral-pos" and not ACTIVE.is_symlink(), "Ruta inesperada.")
    lock = os.open(PRIVATE, os.O_RDONLY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    enabled = ACTIVE.exists()
    require(enabled == (args.accion == "volver"), "El overlay ya está en el estado solicitado.")
    print("Validando Compose, imagen, versión, red y esquema.", flush=True)
    gateway = peer()
    image = validate(enabled, gateway)
    verify(enabled, gateway)
    content = (HERE / "compose.yml").read_text()
    content = re.sub(r"\$\{POS_PROXY_IP:[^}]+\}", gateway, content)
    if enabled:
        require(ACTIVE.read_text() == content, "El overlay privado fue modificado.")
    print("Retirar" if enabled else "Agregar", f"POS {HOST} | {LAN} | proxy único {gateway}.",
          "Sólo fastapi. Imagen conservada", image[:19])
    if not args.confirmar:
        print("Simulación completa. No se escribieron archivos ni se recrearon servicios.")
        return
    require(args.puesto in LAN.hosts() and str(args.puesto) != PI, "Indicá --puesto IP_LAN de otra PC.")
    station = str(args.puesto)
    check_lan(401 if enabled else 404, station, gateway)
    backup = PRIVATE / ("pos-" + time.strftime("%Y%m%d-%H%M%S"))
    backup.mkdir(mode=0o700)
    print("Respaldo privado:", backup, flush=True)
    # Sólo cambia ACTIVE. El resto se conserva en origen, sin duplicar secretos.
    (backup / "estado").write_text(("activo" if enabled else "ausente") + "\n" + image + "\n")
    (backup / ACTIVE.name).write_text(content)
    (backup / "sha256").write_text(run("sha256sum", *FILES, ".env.prod") + "\n")

    def switch(target, client=None):
        run("sha256sum", "--check", "--status", backup / "sha256")
        command = BASE.copy()
        if target:
            temp = backup / "nuevo.yml"
            temp.write_text((backup / ACTIVE.name).read_text())
            temp.replace(ACTIVE)
            command.extend(["-f", str(ACTIVE)])
        else:
            ACTIVE.unlink(missing_ok=True)
        recreate(command)
        require(inspect(APP)["Image"] == image, "Imagen inesperada tras recrear.")
        verify(target, gateway, client)

    change(lambda: switch(not enabled, station), lambda: switch(enabled))
    print("Cambio verificado.")


if __name__ == "__main__":
    try:
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        signal.signal(signal.SIGHUP, signal.default_int_handler)
        main()
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit(str(exc) if isinstance(exc, Error) else "Operación interrumpida o precondición incumplida.")
