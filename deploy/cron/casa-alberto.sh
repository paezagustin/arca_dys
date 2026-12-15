#!/usr/bin/env bash
set -eu
umask 077

if [[ $# != 1 || ( $1 != cambios && $1 != precios ) ]]; then
    echo "Uso: casa-alberto.sh cambios|precios" >&2
    exit 2
fi

kind=$1
secrets=${CASA_ALBERTO_ENV_FILE:-/home/pi/.secrets/casa-alberto.env}
container=${CASA_ALBERTO_CONTAINER:-fastapi_app}
log=${CASA_ALBERTO_LOG:-$HOME/logs/casa-alberto.log}
mkdir -p -- "$(dirname -- "$log")"
exec >>"$log" 2>&1

record() {
    printf '%s %s %s\n' "$(date -Is)" "$kind" "$1"
}

if [[ ! -f $secrets || -L $secrets || ! -r $secrets ]] ||
    [[ $(stat -c '%a' -- "$secrets") != 600 ]]; then
    record "Archivo de secretos ausente, ilegible o sin modo 600"
    exit 1
fi

exec 9<"$secrets"
if ! flock -n 9; then
    record "No se obtuvo el bloqueo de importación"
    exit 1
fi

record "Inicio"
status=0
# Docker puede reproducir líneas inválidas del archivo de entorno en sus errores.
docker exec --env-file "$secrets" "$container" python -m scripts.import_casa_alberto --kind "$kind" \
    >/dev/null 2>&1 || status=$?
record "Fin (código $status)"
exit "$status"
