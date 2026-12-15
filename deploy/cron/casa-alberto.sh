#!/usr/bin/env bash
set -eu
umask 077

case "${1:-}" in
    cambios|precios) args=(--kind "$1") ;;
    mantener) args=(--keepalive) ;;
    *) echo "Uso: casa-alberto.sh cambios|precios|mantener" >&2; exit 2 ;;
esac
[[ $# == 1 ]] || exit 2
kind=$1
secrets=${CASA_ALBERTO_ENV_FILE:-/home/pi/.secrets/casa-alberto.env}
session=${CASA_ALBERTO_SESSION_FILE:-/home/pi/.secrets/casa-alberto-sesion.json}
container=${CASA_ALBERTO_CONTAINER:-fastapi_app}
log=${CASA_ALBERTO_LOG:-$HOME/logs/casa-alberto.log}
mkdir -p -- "$(dirname -- "$log")"
exec >>"$log" 2>&1

record() {
    printf '%s %s %s\n' "$(date -Is)" "$kind" "$1"
}

tmp=
finish() {
    local status=$?
    if [[ -n $tmp ]]; then rm -f -- "$tmp"; fi
    record "Fin (código $status)"
}
trap finish EXIT
record "Inicio"
exec 9>"$session.lock"
if ! flock -w 10 9; then
    record "No se obtuvo el bloqueo de sesión"
    exit 1
fi
for file in "$session" "$secrets"; do
    if [[ -L $file || ! -f $file || ! -r $file || $(stat -c '%a' -- "$file") != 600 ]]; then
        record "Sesión o entorno ausente, enlace, ilegible o sin modo 600"
        exit 1
    fi
done

# No ejecutar el archivo ni entregar líneas privadas a los diagnósticos de Docker.
env_args=()
while IFS= read -r line || [[ -n $line ]]; do
    case $line in
        CASA_ALBERTO_SUPPLIER_ID=*|SUPPLIER_CSV_USER_ID=*)
            if [[ ! ${line#*=} =~ ^[0-9]*$ ]]; then
                record "Identificador inválido"
                exit 1
            fi
            env_args+=(-e "$line") ;;
    esac
done < "$secrets"

tmp=$(mktemp -- "$session.tmp.XXXXXX")
status=0
docker exec -i "${env_args[@]}" "$container" python -m scripts.import_casa_alberto \
    --session-stdin "${args[@]}" <"$session" >"$tmp" || status=$?

# La sesión puede haberse renovado aunque falle la descarga o el registro.
if [[ -s $tmp ]] && python3 - "$tmp" <<'PY'
import json
import os
import sys

try:
    if os.path.getsize(sys.argv[1]) > 128 * 1024:
        sys.exit(1)
    with open(sys.argv[1], encoding="utf-8") as stream:
        rows = json.load(stream)
    if not isinstance(rows, list) or not rows:
        sys.exit(1)
    for row in rows:
        if not (isinstance(row, dict) and isinstance(row.get("name"), str) and row["name"]
                and isinstance(row.get("value"), str)
                and row.get("domain", "").lower().removeprefix(".") in
                ("www.cotilloncasaalberto.com.ar", "cotilloncasaalberto.com.ar")
                and row.get("path", "").startswith("/")
                and type(row.get("expires")) in (int, float) and -1 <= row["expires"] <= 253402300799
                and type(row.get("httpOnly")) is bool):
            sys.exit(1)
    for row in rows:
        if row["name"] in ("clients", "relogin_token"):
            print(row["name"], "vencimiento Unix", row["expires"])
except Exception:
    sys.exit(1)
PY
then
    mv -f -- "$tmp" "$session"
    tmp=
else
    record "Sin renovación válida, se conserva la sesión anterior"
    if (( status == 0 )); then status=1; fi
fi
exit "$status"
