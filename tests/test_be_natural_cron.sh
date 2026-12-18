#!/usr/bin/env bash
set -eu
# Dobles sin Docker, Raspberry ni escritura en el HOME real.
HOME=$(mktemp -d)
export HOME
trap 'rm -f -- "$HOME/args" "$HOME/env" "$HOME/logs/be-natural.log" "$HOME/logs/be-natural.log.lock"; rmdir "$HOME/logs" "$HOME"' EXIT
export BE_NATURAL_ENV_FILE="$HOME/env"
flock() { return 0; }
stat() { echo 600; }
docker() { echo "$*" >>"$HOME/args"; }
export -f flock stat docker
run() { bash deploy/cron/be-natural.sh; }
run
grep -Fx 'exec fastapi_app python -m scripts.import_be_natural' "$HOME/args"
printf '%s\n' BE_NATURAL_SUPPLIER_ID=7 SUPPLIER_CSV_USER_ID=3 IGNORAR=1 >"$HOME/env"
run
grep -Fx 'exec -e BE_NATURAL_SUPPLIER_ID=7 -e SUPPLIER_CSV_USER_ID=3 fastapi_app python -m scripts.import_be_natural' "$HOME/args"
echo 'SUPPLIER_CSV_USER_ID=$(false)' >"$HOME/env"
if run; then exit 1; fi
[[ $(wc -l <"$HOME/args") == 2 ]]
