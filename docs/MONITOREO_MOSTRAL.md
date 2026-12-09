# Servicios privados y monitoreo del piloto Mostral POS (RASPI-2)

Preparación del monitoreo para el piloto. **No está activado en producción.** La
activación forma parte de la transición por etapas (RASPI-3) y requiere ARCA con la
migración `0036_pos_catalog_status` o posterior desplegada. Al 9/12/2026 la Raspberry
ejecuta ARCA `2d188c0`, anterior a Mostral POS.

## Topología relevada (9/12/2026, sólo lectura)

Raspberry Pi 5 `raspberrypi5`, 192.168.0.80, Tailscale 100.106.71.32.

| Servicio | Contenedor | Exposición | Uso en el piloto |
|---|---|---|---|
| Catálogo público DYS | `dulce_salado_nginx` → `dulce_salado_web` | Internet por el túnel `cloudflared_dulce_salado` (`dulceysalado.ar`) y LAN `:8003` | Catálogo y carrito |
| Mostrador DYS interno | `dulce_salado_mostrador_internal` | Sólo LAN `192.168.0.80:8444` (TLS) | Lectura de catálogo y precios desde los puestos |
| ARCA | `fastapi_app` + `pg_dys` (alias `postgres`) | `127.0.0.1:8001`, Tailscale y socket systemd LAN `:8001`; PWA por traefik `192.168.0.80:443` | Ventas, caja, Fiados y facturación de los puestos |
| Lific | servicio `lific` | LAN `:3456`; Internet con Cloudflare Access, salvo `/mcp` y OAuth | Seguimiento |
| Uptime Kuma | `uptime_kuma` | `0.0.0.0:3001` | Alarmas |
| Beszel | `beszel-hub` + agentes | `127.0.0.1:8090` | Recursos de la Raspberry y de Docker |
| Duplicati | `duplicati` | `127.0.0.1:8200` | Respaldos |

Credenciales por puesto, sesiones de operador y redes permitidas: ver
[MOSTRAL_POS_ACCESO.md](MOSTRAL_POS_ACCESO.md). Certificados y nombres locales de la PWA:
ver [PWA_LAN.md](PWA_LAN.md). Desde el celular: dentro de la LAN o por Tailscale, nunca
por el dominio público.

### Exposición pública comprobada

GET y POST sin credenciales a `https://dulceysalado.ar`:
- **404:** `/gestion/`, `/gestion/fiados`, `/fiados`, `/api/`, `/api/products/`,
  `/mostrador/`, `/internal/`, `/costos`, `/precios/` y `/api/v1/ventas`, y los POST a
  `/api/` y `/api/solicitudes/`.
- **403:** `/static/`.
- **302 a `/admin/login/`:** `/admin/`. Un POST sin CSRF da 403.

ARCA no se publica por el túnel.

Pendiente de decisión del dueño: poner `/admin` de DYS detrás de Cloudflare Access y
limitar `pg_dys` 5432, Adminer 8081 y Portainer 8000/9443, que hoy escuchan en todas las
interfaces de la LAN.

## Alarmas

`deploy/monitoring/mostral_monitor.py` consulta cada minuto y envía cinco monitores
**Push** a Uptime Kuma. Si el proceso se detiene, Kuma marca los cinco como caídos por
falta de latido. La base se lee con el rol `mostral_monitor`
([monitor-role.sql](../deploy/monitoring/monitor-role.sql)): sólo `SELECT` en las
columnas que el monitor necesita, transacción de sólo lectura y `statement_timeout` de
5 s. No ve Fiados, costos, importes ni credenciales.

| Monitor | Cae cuando | Umbral (config) |
|---|---|---|
| `servicios` | ARCA `/health`, el catálogo, el mostrador interno o la PWA no responden | `http_timeout_s` 5 |
| `latido` | Hay un turno abierto y algún puesto no informa estado | `heartbeat_max_min` 10 |
| `ultima_venta` | Hay un turno abierto y no entra ninguna venta | `sale_max_min` 180 |
| `cola` | Un puesto informa ventas pendientes sin bajar a cero | `queue_max_min` 15 |
| `lotes` | Hay ventas tardías sin conciliar o publicaciones de precios con error repetido | `publication_max_attempts` 3 |

Sin turno abierto, `latido` y `ultima_venta` quedan en verde: los puestos apagados
fuera de horario no generan alarmas. La salida del monitor (una línea JSON por chequeo)
queda en `docker logs mostral_monitor`.

## Guía de diagnóstico

| Alarma | Revisar primero | Acción |
|---|---|---|
| `servicios`: ARCA | `docker ps`, `docker logs --tail 50 fastapi_app`, `curl -s localhost:8001/health` | Si la base no responde, seguir con `pg_dys`. Reiniciar `fastapi_app` sólo después de mirar el log. |
| `servicios`: catálogo o mostrador | `docker ps --filter name=dulce_salado`, `docker logs dulce_salado_nginx` | Los puestos siguen vendiendo con su copia local del catálogo; no hay urgencia de venta. |
| Todos los monitores, «Base de ARCA inaccesible» | `docker logs pg_dys`, espacio en `/mnt/datos` (`df -h`), Beszel | Ver el orden de recuperación. **No** restaurar sobre la base viva. |
| `latido` | En el puesto: red, Tailscale y que Mostral esté abierto. En ARCA: «Caja Mostral → Puestos». | Un puesto sin red puede seguir vendiendo en efectivo dentro de su autorización sin conexión. |
| `cola` | El puesto conecta (latido verde) pero no descarga ventas: revisar el registro de Mostral en el puesto y el log de ARCA (errores 4xx/5xx en `/api/mostral/pos/v1/sales`). | No borrar la cola local. Al resolver, las ventas se reenvían con su misma huella. |
| `ultima_venta` | Puede ser un día tranquilo. Confirmar con quien atiende. | Si hubo ventas, tratarlo como `cola`. |
| `lotes` | «Caja Mostral → turno → Ventas tardías» y la revisión de precios en ARCA. | Conciliar cada venta tardía con nota. Revisar la publicación con error antes de reintentar. |
| Corte de Internet | El catálogo público cae (Cloudflare); en la LAN, ARCA, el mostrador, Kuma y el monitor siguen. | Mercado Pago y facturación quedan pendientes; los puestos siguen con efectivo. |

## Orden de recuperación

1. **Energía, disco y red de la Raspberry.** Montaje de `/mnt/datos`, `df -h` y Beszel.
2. **`pg_dys`.** Sin la base no hay ventas centrales. Si hay daño, restaurar en una copia
   aislada (RPI-23) y nunca sobre la base viva.
3. **`fastapi_app` (ARCA)** y comprobar `/health`.
4. **`dulce_salado_db`, `dulce_salado_web`, el mostrador interno y nginx.**
5. **traefik/PWA** y comprobar desde un celular en la LAN.
6. **`uptime_kuma` y `mostral_monitor`.** Al volver, los cinco monitores se ponen en verde
   solos.
7. **Túnel Cloudflare**, al final, porque sólo afecta al catálogo público.

En los puestos, al volver ARCA, la cola se vacía sola. Verificar con `cola` en verde y en
«Caja Mostral → Puestos».

## Despliegue (no ejecutado)

En la Raspberry, desde `/home/pi/arca_dys`, con ARCA ya actualizado a la revisión del
piloto:

```sh
sudo install -d -m 0700 /etc/mostral-monitor
docker exec -i pg_dys psql -U arca_user -d arca_dys < deploy/monitoring/monitor-role.sql
docker exec -it pg_dys psql -U arca_user -d arca_dys -c '\password mostral_monitor'
# En Uptime Kuma: crear cinco monitores «Push» (intervalo 120 s) y copiar sus tokens.
sudo cp deploy/monitoring/monitor.example.json /etc/mostral-monitor/config.json   # completar tokens
sudo sh -c 'umask 077; echo "postgresql://mostral_monitor:<clave>@postgres:5432/arca_dys" > /etc/mostral-monitor/database_url'
ARCA_IMAGE=<imagen de fastapi_app> docker compose -f docker-compose.prod.yml \
  -f deploy/monitoring/compose.monitor.yml up -d mostral-monitor
docker logs --tail 10 mostral_monitor
```

## Reversión

El monitor sólo lee. Revertirlo no toca datos:

```sh
docker compose -f docker-compose.prod.yml -f deploy/monitoring/compose.monitor.yml rm -sf mostral-monitor
docker exec -i pg_dys psql -U arca_user -d arca_dys -c 'DROP OWNED BY mostral_monitor; DROP ROLE mostral_monitor;'
sudo rm -r /etc/mostral-monitor
```

Después, pausar o borrar los cinco monitores Push en Uptime Kuma.

## Ensayo en TechPaez

```powershell
$env:RASPI2_SOURCE = (Get-Location).Path.Replace('\', '/')
python -X utf8 deploy/monitoring/qa/run_scenarios.py
```

El ensayo levanta el proyecto Compose `raspi2-monitor-qa`:
- **Componentes:** ARCA con la migración vigente, PostgreSQL en memoria, un catálogo
  sustituto y un receptor con la misma interfaz push de Uptime Kuma.
- **Red interna sin salida a Internet.** Se comprueba al principio.
- **Datos:** ficticios (`qa/seed.sql`). Al terminar retira el proyecto y sus volúmenes.

Escenarios comprobados:
- **Rol de lectura:** el rol no lee Fiados y no puede escribir.
- **Puestos:** puesto sin latido; cola atascada que después se vacía; venta tardía sin
  conciliar; publicación con error que después se reintenta.
- **Turno:** sin ventas en 4 horas con el turno abierto; turno cerrado; turno reabierto.
- **Caídas de servicios:** caída y restauración del catálogo, de ARCA y de la base.
- **Uptime Kuma caído:** el monitor sigue funcionando y registra el error de envío.
- **Corte de Internet:** todos los chequeos locales siguen en verde.
