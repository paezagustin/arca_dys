#!/usr/bin/env bash
set -eu
umask 077
secrets=${BE_NATURAL_ENV_FILE:-/home/pi/.secrets/be-natural.env}
log=$HOME/logs/be-natural.log
mkdir -p -- "$HOME/logs"
exec >>"$log" 2>&1
printf '%s Inicio\n' "$(date -Is)"
exec 9>"$log.lock"
flock -w 10 9 || { echo "No se obtuvo el bloqueo"; exit 1; }

env_args=()
if [[ -e $secrets || -L $secrets ]]; then
    if [[ -L $secrets || ! -f $secrets || ! -r $secrets || $(stat -c '%a' -- "$secrets") != 600 ]]; then
        echo "Entorno inválido o sin modo 600"
        exit 1
    fi
    while IFS= read -r line || [[ -n $line ]]; do
        case $line in
            BE_NATURAL_SUPPLIER_ID=*|SUPPLIER_CSV_USER_ID=*)
                [[ ${line#*=} =~ ^[0-9]+$ ]] || { echo "Identificador inválido"; exit 1; }
                env_args+=(-e "$line") ;;
        esac
    done < "$secrets"
fi
docker exec "${env_args[@]}" fastapi_app python -m scripts.import_be_natural
