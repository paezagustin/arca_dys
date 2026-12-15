#!/usr/bin/env bash
set -eu
umask 077
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
export CASA_ALBERTO_LOG="$dir/log" CASA_ALBERTO_ENV_FILE="$dir/env" CASA_ALBERTO_SESSION_FILE="$dir/session"
export PATH="$dir:$PATH"
wrapper=deploy/cron/casa-alberto.sh
printf 'SUPPLIER_CSV_USER_ID=9\n' > "$dir/env"
echo 'initial-secret' > "$dir/session"
cat > "$dir/docker" <<'FAKE'
#!/usr/bin/env bash
set -eu
[[ "$*" == "exec -i -e SUPPLIER_CSV_USER_ID=9 fastapi_app python -m scripts.import_casa_alberto --session-stdin $EXPECTED" ]] || exit 20
[[ $(cat) == "$INPUT" ]] || exit 21
echo "diagnóstico $RESULT" >&2
printf '%s' "$OUTPUT"
exit "$RESULT"
FAKE
chmod 700 "$dir/docker"
if [[ $OSTYPE == msys* ]]; then
    # Git Bash no ofrece flock ni permisos POSIX.
    stat() { echo "${MODE:-600}"; }
    flock() { [[ "$*" == "-w 10 9" && -f $CASA_ALBERTO_SESSION_FILE.lock && ${LOCK:-yes} == yes ]]; }
    python3() { python "$@"; }
    export -f stat flock python3
fi

run() {
    local status=0
    bash "$wrapper" "$1" || status=$?
    [[ $status == "$2" ]]
    ! compgen -G "$dir/session.tmp.*" >/dev/null
}
export EXPECTED=--keepalive INPUT=initial-secret RESULT=0
export OUTPUT='[{"name":"clients","value":"new-secret","path":"/","domain":"www.cotilloncasaalberto.com.ar","expires":12345678900,"httpOnly":true}]'
run mantener 0
[[ $(cat "$dir/session") == "$OUTPUT" && $(stat -c %a "$dir/session") == 600 ]]
INPUT=$OUTPUT
EXPECTED="--kind cambios"
OUTPUT=${INPUT/new-secret/later-secret}
RESULT=7
run cambios 7
[[ $(cat "$dir/session") == "$OUTPUT" ]]
INPUT=$OUTPUT
EXPECTED="--kind precios"
RESULT=1
OUTPUT=
run precios 1
RESULT=0
for OUTPUT in '[]' 'invalid-secret' '{}' '[{}]'; do
    run precios 1
    [[ $(cat "$dir/session") == "$INPUT" ]]
done
if [[ $OSTYPE == msys* ]]; then
    MODE=644 run precios 1
    LOCK=no run precios 1
else
    chmod 644 "$dir/session"
    run precios 1
    chmod 600 "$dir/session"
    ln -s "$dir/session" "$dir/link"
    CASA_ALBERTO_SESSION_FILE="$dir/link" run precios 1
fi
grep -q 'diagnóstico 7' "$dir/log"
grep -q 'Fin (código 7)' "$dir/log"
grep -q 'vencimiento Unix 12345678900' "$dir/log"
grep -q 'sin modo 600' "$dir/log"
if grep -q secret "$dir/log"; then exit 1; fi
echo "OK cron Casa Alberto"
