"""Ensayo descartable sin puertos, ACME, secretos de producción ni integraciones."""
import os
import re
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

from acceso import HERE, HOST, SESSION, Error, change, recreate, require, run


def ensayo(tmp):
    os.environ.update(POS_TMP=str(tmp), POS_PROXY_IP="10.203.71.2")
    base = ["docker", "compose", "--env-file", os.devnull, "-p", "pos72-" + secrets.token_hex(6),
            "-f", str(HERE / "ensayo.yml")]
    active = base + ["-f", str(tmp / "pos.yml")]
    routes = (HERE.parent / "pwa/routes.yml").read_text()
    routes = routes.replace("192.168.0.", "10.203.72.").replace("127.0.0.1:8001", "10.203.71.3:8000")
    routes = routes.replace("tls:\n        certResolver: pwa", "tls: {}")
    (tmp / "routes.yml").write_text(routes + """
tls:
  certificates:
    - certFile: /prueba/tls.crt
      keyFile: /prueba/tls.key
""")
    (tmp / "pos.yml").write_text((HERE / "compose.yml").read_text().replace("192.168.0.", "10.203.72."))
    (tmp / "openssl.cnf").write_text("[req]\ndistinguished_name=dn\n[dn]\n")
    run("openssl", "req", "-config", tmp / "openssl.cnf", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=" + HOST, "-addext", "subjectAltName=DNS:" + HOST,
        "-keyout", tmp / "tls.key", "-out", tmp / "tls.crt")
    (tmp / "tls.crt").chmod(0o644)

    def probe(client, path, expected, *headers, direct=False):
        addr = "10.203.72.2" if client == "puesto" else "10.203.71.2"
        options = ["--cacert", "/tmp/tls.crt", "--resolve", HOST + ":443:" + addr]
        url = "https://" + HOST
        if direct:
            options = ["-H", "Host: " + HOST]
            url = "http://10.203.71.3:8000"
        result = run(*base, "exec", "-T", client, "curl", "-q", "-sS", "--max-time", "4",
                     *options, *headers, "-o", "/dev/null", "-w", "%{http_code} %{redirect_url}", url + path)
        require(result == str(expected), f"{client} {path} esperaba {expected}, recibió {result}")

    def verify(enabled):
        for _ in range(50):
            try:
                probe("puesto", "/health", 200)
                break
            except Error:
                time.sleep(1)
        else:
            raise Error("No se recuperó /health por TLS.")
        fake = ["-H", "X-Forwarded-For: 10.203.72.10", "-H", "X-Forwarded-Proto: https"]
        probe("externo", SESSION, 404, *fake)
        probe("externo", SESSION, 404, *fake, direct=True)
        probe("puesto", SESSION, 404, "-H", "Host: otro.invalid")
        probe("puesto", SESSION, 401 if enabled else 404)
        if enabled:
            # El slash extra fuerza un redirect que revela el esquema ASGI en modo test.
            probe("puesto", SESSION + "/", "307 https://" + HOST + SESSION,
                  "-H", "X-Forwarded-Proto: http", "-H", "X-Forwarded-For: 10.203.71.10")
            logs = run(*active, "logs", "--no-color", "fastapi")
            require(re.search(r'10\.203\.72\.10:\d+ - "GET ' + SESSION + r' HTTP/[\d.]+" 401', logs),
                    "Uvicorn no registró la IP del puesto.")
        print("TLS, salud y rechazos correctos. POS", "activo" if enabled else "cerrado", flush=True)

    def switch(enabled):
        recreate(active if enabled else base)
        verify(enabled)

    def failure():
        switch(True)
        raise Error("Falla inducida")

    subprocess.run([*active, "config", "--quiet"], check=True)
    try:
        subprocess.run([*base, "build", "fastapi"], check=True)
        subprocess.run([*base, "up", "-d", "--wait", "postgres", "proxy", "puesto", "externo"], check=True)
        subprocess.run([*base, "run", "--rm", "--no-deps", "fastapi", "alembic", "upgrade", "head"], check=True)
        switch(False)
        change(lambda: switch(True), lambda: switch(False))
        change(lambda: switch(False), lambda: switch(True))
        try:
            change(failure, lambda: switch(False))
        except Error as exc:
            if str(exc) != "Falla inducida":
                raise
        verify(False)
    finally:
        subprocess.run([*base, "down", "--timeout", "10"], check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pos72-") as directory:
        ensayo(Path(directory))
