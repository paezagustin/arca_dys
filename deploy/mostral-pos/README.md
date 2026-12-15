# ARCA-72 · acceso LAN a Mostral POS

## Primero, ensayo en Linux o WSL

Desde la raíz, con Python 3.11+, OpenSSL y Compose v2, ejecutá
`python3 -B deploy/mostral-pos/ensayo.py`. Necesita las subredes libres
`10.203.71.0/24` y `10.203.72.0/24`. Usa un proyecto aleatorio, redes internas,
PostgreSQL 17 en memoria, migración de esa base, imagen de ejecución en
`test/mock` y certificado temporal. Comprueba 404 → 401 → 404, host y cliente
ajenos, cabeceras falsas y recuperación tras una falla inducida. En test la app
admite HTTP, por eso también comprueba el esquema HTTPS del redirect. Reutiliza
la regla PWA con direcciones de ensayo y TLS local. No reproduce el NAT de la Pi.

## Corte manual en la Pi

Traefik ya incluye todos los caminos del host, excluye la propia Pi y termina
TLS. El Dockerfile ejecuta Uvicorn sin opciones de proxy. Con la confianza por
defecto en 127.0.0.1, si Docker presenta su puerta, ASGI recibe esa IP y HTTP.
El script mide el origen de loopback en Uvicorn y fija sólo esa IP verificada
en `FORWARDED_ALLOW_IPS`. Esto supone confiar en los procesos locales que
comparten esa salida. Mantené 8001 exclusivamente en loopback. No usar `*`.

**A verificar por los scripts** antes del cambio, imagen de restock activa con
Uvicorn 0.54.0, POS y head 0040, hash Compose, registros de acceso disponibles,
puerta Docker privada, Traefik del proyecto arca-dys-pwa en 192.168.0.80,
ruta idéntica a deploy/pwa y ngrok con inspector local 4040 y un túnel HTTPS.
También en simulación hacen consultas de red, incluido GET y POST vacío a
`/api/mostral/pos/v1/session` por ngrok, ambos deben dar 403. No tocan el webhook.

Usá la cuenta que administra el stack y una ventana sin operaciones. Tené
otra PC en la LAN con el DNS privado funcionando. Reemplazá la IP de ejemplo.

```bash
cd /home/pi/arca_dys
bash deploy/mostral-pos/aplicar.sh
bash deploy/mostral-pos/aplicar.sh --confirmar --puesto 192.168.0.23
# Para retirar el acceso
bash deploy/mostral-pos/volver.sh --confirmar --puesto 192.168.0.23
```

Ejecutá en esa PC cada curl que aparezca antes y después del cambio (en
PowerShell usá curl.exe). Hay 150 segundos por consulta. Sin credenciales,
se espera 401 con la IP exacta del puesto al habilitar, 404 al retirar y
404 desde la Pi, por HTTP, host ajeno o IP externa. Si falla el cambio se
recrea sólo fastapi con la configuración anterior y se repiten los controles
locales y de ngrok. Si la recuperación queda sin confirmar, revisá el estado
del contenedor antes de operar.

El respaldo privado `~/.config/arca-dys-access/pos-FECHA-HORA/` conserva
el estado anterior, overlay, ID de imagen y huellas de los archivos base que
permanecen intactos. Mientras esté activo, agregá siempre
`-f ~/.config/arca-dys-access/docker-compose.mostral-pos.yml` **después de restock**
en futuras recreaciones. No publiques el directorio privado.

## Alta en terminal privada

Sin grabar la sesión ni redirigir la salida, ejecutá una vez por entidad.
Transferí cada token directamente al almacén seguro del puesto. La contraseña
se pide sin eco. Reemplazá los UUID y asigná cada puesto antes de abrir turno.

```bash
pos() { docker exec -it fastapi_app python -m app.manage_mostral_pos "$@"; }
pos create-register "Cajón principal"
pos create-station "Puesto 1"
pos create-station "Puesto 2"
pos create-operator operadora sell
pos assign-register UUID_PUESTO_1 UUID_CAJON
pos assign-register UUID_PUESTO_2 UUID_CAJON
```

Ejemplo con cajón compartido y sólo venta. Elegí los [permisos necesarios](../../docs/MOSTRAL_POS_ACCESO.md)
según la función de la operadora. La vuelta atrás de red conserva esas altas.
