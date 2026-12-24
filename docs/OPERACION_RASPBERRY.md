# Despliegue manual en Raspberry Pi

Procedimiento para ejecutar posteriormente en la Raspberry, en una terminal Bash.
No se ejecuta desde Windows, CI ni por un push. Reutiliza el SSD montado en /mnt,
el directorio /mnt/datos/docker/arca_dys y PostgreSQL existente.

**Fiados 0017, en revisión de desarrollo (20/11/2026):** esta entrega no autoriza
desplegar ni operar en la Raspberry. Antes de una actualización se requiere
autorización posterior, respaldo restaurado y ensayo privado de vinculación de
los registros anteriores según [FIADOS.md](FIADOS.md). No ejecutar la limpieza
H15 de esta guía como parte de esa actualización: su SQL exige 0013, rechaza un
head posterior y no contempla las nuevas cuentas/movimientos. No usar CASCADE,
stamp ni retirar protecciones para eludir ese rechazo.

Para preparar exclusivamente la instalación PWA, usar la
[guía PWA y HTTPS en LAN](PWA_LAN.md). Ese cambio de imagen y acceso no
requiere migración ni limpieza de Gestión.

**Decisión confirmada:** conservar el control de facturación y limpiar el resto
de los datos de Gestión. No vaciar toda la base. Se migrará primero el esquema y
después se limpiarán únicamente las tablas conocidas de Gestión; hacerlo antes
no evita conflictos de esquema y puede borrar el estado fiscal que queremos conservar.

| Se elimina al ejecutar la limpieza | Se conserva |
| --- | --- |
| Ventas y egresos de Gestión, proveedores, lotes/filas/asignaciones de importación, Sueldos y Fiados. | Cobros MP y registered_arca, facturas/CAE/respuestas, vínculos pago-factura, solicitudes/reservas fiscales, notificaciones/historial MP, emisor, usuarios, sesiones, auditoría monetaria, logs y versión Alembic. |

No se cambian CUIT, punto de venta, certificado, clave, aplicación MP, cuenta ni
dominio NGROK. La limpieza es un comando **puntual**, nunca un paso de cada actualización.

## 1. Identificar la instalación y preparar archivos

Entrar por SSH y ubicarse en el repositorio de código que usa la instalación
actual. Su ruta no se deduce de la carpeta de volúmenes; reemplazar este ejemplo:

```sh
cd /ruta/al/repositorio/arca_dys
findmnt -T /mnt/datos/docker
mountpoint -q /mnt || { echo 'El SSD no está montado en /mnt'; exit 1; }
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Ports}}'
```

Los ejemplos siguientes usan pg_dys, fastapi_app, arca_user y arca_dys. Ajustar estas
cuatro variables si el inventario actual indica otros nombres:

```sh
PG_CONTAINER=pg_dys
APP_CONTAINER=fastapi_app
PG_USER=arca_user
PG_DB=arca_dys
docker inspect "$PG_CONTAINER" --format 'imagen={{.Config.Image}} proyecto={{index .Config.Labels "com.docker.compose.project"}} servicio={{index .Config.Labels "com.docker.compose.service"}}'
docker inspect "$PG_CONTAINER" --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}'
docker inspect "$APP_CONTAINER" --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}'
docker inspect "$PG_CONTAINER" --format '{{range $name,$value := .NetworkSettings.Networks}}{{println $name}}{{end}}'
docker exec "$PG_CONTAINER" psql -X -U "$PG_USER" -d "$PG_DB" -c 'SELECT current_database(), current_user, version(); SHOW lc_collate;'
```

No mostrar docker inspect completo ni variables de entorno: contienen claves.
Comprobar la ruta real del cluster, la imagen/distribución PostgreSQL, red y nombres
de servicio. La referencia es PostgreSQL 17.8 Debian; no cambiar a Alpine ni subir
de versión mayor sobre ese directorio. No iniciar otro servidor sobre el mismo SSD.

Usar el mismo proyecto Compose que administra la DB, para compartir su red:

```sh
DEPLOY_PROJECT="$(docker inspect "$PG_CONTAINER" --format '{{index .Config.Labels "com.docker.compose.project"}}')"
test -n "$DEPLOY_PROJECT" || { echo 'Identificar primero el proyecto Compose/Portainer'; exit 1; }
```

Esta guía presupone que sus servicios son postgres/fastapi y usan la red default
de ese proyecto. Si la red es externa, los servicios tienen otros nombres o es un
stack Swarm de Portainer, adaptar el manifiesto a ese inventario antes de continuar.
No crear otro stack para esquivar un conflicto de nombres. Administrar el despliegue
desde un único lugar (Compose o el stack existente de Portainer).

Registrar de forma privada la URL HTTPS actual de NGROK, el destino interno del
agente y las URL completas de notificación MP, incluidos paths/query. Conservar
la configuración del agente/Traffic Policy si tiene una. Mantener el mismo token
MP, collector y secreto de firma; no crear otra aplicación para desplegar.

Copiar por Samba/SCP los tres JSON de normalizados/ al directorio
`/mnt/datos/docker/arca_dys/importacion_json/` y comprobar hashes según
[IMPORTACION_JSON.md](IMPORTACION_JSON.md). Git no trae esos archivos.

## 2. Respaldar y detener la aplicación anterior

Si la versión actual tiene Historial de solicitudes, revisar antes las pendientes
y Por verificar. Una solicitud confirmada puede retomarse al arrancar; no borrar
su evidencia ni crear otra factura para resolverla. Elegir una ventana sin cobros
si es posible; las reentregas MP dependen del producto y no reemplazan conciliación.

Crear una carpeta privada de mantenimiento y conservar código/configuración/imagen:

```sh
umask 077
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
MAINT_DIR="/mnt/datos/docker/arca_dys/backups/deploy_$STAMP"
mkdir -p "$MAINT_DIR"
git rev-parse HEAD > "$MAINT_DIR/commit.before"
for file in .env .env.prod docker-compose.yml docker-compose.yaml docker-compose.prod.yml; do
  if [ -f "$file" ]; then cp -p "$file" "$MAINT_DIR/$(basename "$file").before"; fi
done
OLD_IMAGE="$(docker inspect "$APP_CONTAINER" --format '{{.Image}}')"
docker image tag "$OLD_IMAGE" "arca-dys-before:$STAMP"
```

Guardar además una copia privada de los dos archivos de certificado/clave y de
la configuración NGROK desde sus rutas reales identificadas. No copiar una carpeta
de certificados vacía ni sustituirlos por los de desarrollo. El dump no los incluye.

Detener SOLO el contenedor web/worker anterior (si usa otro worker externo,
detenerlo también). PostgreSQL, Adminer y Kuma quedan funcionando. No usar down:

```sh
docker stop "$APP_CONTAINER"
BACKUP_FILE="$MAINT_DIR/arca_dys.before.dump"
docker exec "$PG_CONTAINER" pg_dump -U "$PG_USER" -d "$PG_DB" --format=custom --no-owner --no-acl -f /tmp/arca_dys_predeploy.dump
docker exec "$PG_CONTAINER" pg_restore --list /tmp/arca_dys_predeploy.dump > /dev/null
docker cp "$PG_CONTAINER":/tmp/arca_dys_predeploy.dump "$BACKUP_FILE"
chmod 600 "$BACKUP_FILE"
sha256sum "$BACKUP_FILE" > "$BACKUP_FILE.sha256"
sha256sum -c "$BACKUP_FILE.sha256"
docker exec "$PG_CONTAINER" psql -X -U "$PG_USER" -d "$PG_DB" -c 'SELECT count(*) AS cobros, count(*) FILTER (WHERE registered_arca) AS facturados FROM payments; SELECT count(*) AS facturas FROM invoices; SELECT count(*) AS vinculos FROM payment_invoice;' > "$MAINT_DIR/fiscal.before.txt"
```

Cada comando debe terminar sin error. Si falla backup, no migrar ni limpiar.
El archivo es un dump de DATOS, no la exportación Adminer de solo estructura.

## 3. Actualizar código, configurar y ensayar sobre una copia

```sh
git pull --ff-only origin main
```

Si hay cambios locales/conflictos, conservarlos y resolverlos; no usar reset --hard.
Preparar `.env.prod` desde el ejemplo solo si aún no existe. Si ya existe,
conservarlo y completar únicamente lo necesario con los valores actuales:

```sh
if [ ! -f .env.prod ]; then cp .env.prod.example .env.prod; fi
chmod 600 .env.prod
```

Editar .env.prod: DATABASE_URL/POSTGRES_PASSWORD deben apuntar al PostgreSQL y rol
existentes; POSTGRES_DATA_PATH a su montaje real. Certificado y clave deben quedar
montados en /run/arca con los nombres correctos. Conservar CUIT/token Afip SDK/punto
de venta/token y collector MP/secreto de firma. Para la web real se requieren
ENV=production, INTEGRATIONS_MODE=production y ALLOW_LIVE_OPERATIONS=true.
No se puede poner una web productiva en pausa cambiando solo ese flag a false.
No cambiar una contraseña PostgreSQL mediante una variable sobre el volumen existente.
Ver [el catálogo completo de configuración](TECNOLOGIAS_Y_CONFIGURACION.md).

Definir estas funciones en la misma terminal; dc siempre nombra el proyecto actual
y maintenance solo ejecuta comandos de DB con integraciones bloqueadas:

```sh
dc() { docker compose -p "$DEPLOY_PROJECT" --env-file .env.prod -f docker-compose.prod.yml "$@"; }
maintenance() { dc run --rm --no-deps -e ENV=development -e ENVIRONMENT=development -e INTEGRATIONS_MODE=mock -e ALLOW_LIVE_OPERATIONS=false fastapi "$@"; }
dc config --quiet
dc build fastapi
DEPLOY_IMAGE="${DEPLOY_PROJECT}-fastapi:latest"
docker image inspect "$DEPLOY_IMAGE" --format '{{.Os}}/{{.Architecture}}'
```

La construcción nativa en Raspberry Pi OS de 64 bits debe mostrar linux/arm64.
No se arrancó todavía la nueva web ni se recreó PostgreSQL. Si se adaptó el
manifiesto para poner un image explícito, usar ese nombre como DEPLOY_IMAGE.

Restaurar el respaldo en un PostgreSQL temporal sin red, sin volumen productivo y
sin credenciales de proveedores. Los siguientes nombres son exclusivamente de ensayo;
si ya existen, investigar su origen antes de reutilizarlos:

```sh
docker run -d --name arca-dys-restorecheck --network none \
  --tmpfs /var/lib/postgresql/data:rw,size=1g \
  -e POSTGRES_HOST_AUTH_METHOD=trust postgres:17.8
```

Esperar hasta que el comando siguiente responda accepting connections:

```sh
docker exec arca-dys-restorecheck pg_isready -U postgres
```

```sh
docker cp "$BACKUP_FILE" arca-dys-restorecheck:/tmp/before.dump
docker exec arca-dys-restorecheck createdb -U postgres restore_check
docker exec arca-dys-restorecheck pg_restore -U postgres -d restore_check --exit-on-error --no-owner --no-acl /tmp/before.dump
copycmd() { docker run --rm --network container:arca-dys-restorecheck -e ENV=development -e INTEGRATIONS_MODE=mock -e ALLOW_LIVE_OPERATIONS=false -e DATABASE_URL=postgresql://postgres@127.0.0.1:5432/restore_check "$DEPLOY_IMAGE" "$@"; }
docker exec arca-dys-restorecheck psql -X -U postgres -d restore_check -Atc "SELECT to_regclass('public.alembic_version');"
```

Si la última consulta no muestra alembic_version, adoptar el esquema ORIGINAL
conocido (no aplicarlo a una base ya versionada):

```sh
copycmd python -m app.manage adopt-legacy
```

Si ya tiene alembic_version, omitir adopt-legacy.
**Respaldo con IDs MP repetidos:** seguir primero el ensayo completo de
[MIGRACION_MP_LEGACY.md](MIGRACION_MP_LEGACY.md), con auditoría antes/después,
`copycmd python -m app.manage migrate-legacy-mp` y control de identidades.
El upgrade ordinario sigue bloqueándose en 0004 para esos datos; no usar stamp
manual ni consolidar filas. No pasar a producción hasta aprobar ese ensayo.
Para bases sin duplicados, o una copia que ya terminó el puente y está en head:

```sh
copycmd alembic upgrade head
docker exec arca-dys-restorecheck psql -X -U postgres -d restore_check -c 'SELECT count(*) AS cobros, count(*) FILTER (WHERE registered_arca) AS facturados FROM payments; SELECT count(*) AS facturas FROM invoices; SELECT count(*) AS vinculos FROM payment_invoice;'
docker exec -i arca-dys-restorecheck psql -X --single-transaction -v ON_ERROR_STOP=1 -U postgres -d restore_check -f - < scripts/reset-business-data.sql
docker exec arca-dys-restorecheck psql -X -U postgres -d restore_check -c 'SELECT count(*) AS cobros, count(*) FILTER (WHERE registered_arca) AS facturados FROM payments; SELECT count(*) AS facturas FROM invoices; SELECT count(*) AS vinculos FROM payment_invoice;'
```

Los conteos fiscales deben coincidir con fiscal.before.txt antes y después de la
limpieza de ensayo. Una guarda de migración que detecte datos inesperados se revisa
en esta copia; no saltarla con stamp ni borrar información fiscal. La capacidad
temporal es 1 GB: si no alcanza, ampliar SOLO el tmpfs de ensayo y repetir desde
el respaldo. No probar el servidor web/worker con esta copia de solicitudes reales.

La adopción admite la variante PostgreSQL conocida del respaldo: UNIQUE
invoices_invoice_number_key sobre invoices(invoice_number), equivalente al índice
único explícito del baseline. Comprueba nombre, tabla, única columna y semántica
de unicidad inmediata con NULLs distintos; conserva la restricción y su índice
asociado. No hace falta convertirlos ni editar migraciones históricas.
Otra diferencia, incluso junto con esa equivalencia, sigue deteniendo la adopción.
No usar stamp manual ni eliminar restricciones para evitar el rechazo.

## 4. Migrar la DB real y limpiar únicamente Gestión

Solo tras el ensayo correcto, todavía con web detenida:

```sh
docker exec "$PG_CONTAINER" psql -X -U "$PG_USER" -d "$PG_DB" -Atc "SELECT to_regclass('public.alembic_version');"
```

Solo si no existe alembic_version:

```sh
maintenance python -m app.manage adopt-legacy
```

Si ya está versionada, omitir esa adopción. Para el respaldo con duplicados,
ejecutar en su lugar la sección de producción de
[MIGRACION_MP_LEGACY.md](MIGRACION_MP_LEGACY.md), solo después del ensayo correcto
en restore_check. Incluye maintenance python -m app.manage migrate-legacy-mp y
comparación completa antes/después. Para bases sin duplicados, o tras terminar
el puente, aplicar migraciones ordinarias y comprobar head:

```sh
maintenance alembic upgrade head
maintenance alembic current
```

Esta limpieza corresponde a **0013_mp_identity** y su imagen de esa etapa.
La revisión 0014 de Fiados se aplica sin ese procedimiento. En 0013, ejecutar UNA VEZ la limpieza
solicitada, en transacción y sobre el nombre de base comprobado al principio:

```sh
docker exec -i "$PG_CONTAINER" psql -X --single-transaction -v ON_ERROR_STOP=1 -U "$PG_USER" -d "$PG_DB" -f - < scripts/reset-business-data.sql
docker exec "$PG_CONTAINER" psql -X -U "$PG_USER" -d "$PG_DB" -c 'SELECT count(*) AS cobros, count(*) FILTER (WHERE registered_arca) AS facturados FROM payments; SELECT count(*) AS facturas FROM invoices; SELECT count(*) AS vinculos FROM payment_invoice;' > "$MAINT_DIR/fiscal.after.txt"
diff -u "$MAINT_DIR/fiscal.before.txt" "$MAINT_DIR/fiscal.after.txt"
```

Sin diferencias. El SQL borra exactamente siete tablas de Gestión, exige head y
usa RESTRICT, sin CASCADE: una relación inesperada bloquea la operación en vez de
borrar más datos. Reinicia solo IDs de esas tablas. No borrar directorios PostgreSQL,
no ejecutar DROP DATABASE/SCHEMA y no truncar payments/invoices/billing_requests.

Validar los JSON y después insertarlos. Para el montaje privado usar estas dos
invocaciones completas; no pasan por la función maintenance:

```sh
dc run --rm --no-deps -e ENV=development -e ENVIRONMENT=development -e INTEGRATIONS_MODE=mock -e ALLOW_LIVE_OPERATIONS=false -v /mnt/datos/docker/arca_dys/importacion_json:/import:ro fastapi python -m scripts.import_business_json --directory /import
dc run --rm --no-deps -e ENV=development -e ENVIRONMENT=development -e INTEGRATIONS_MODE=mock -e ALLOW_LIVE_OPERATIONS=false -v /mnt/datos/docker/arca_dys/importacion_json:/import:ro fastapi python -m scripts.import_business_json --directory /import --apply
```

La primera debe devolver dry_run; la segunda applied: 107 proveedores (creados o
reusados), 1349 ventas y 1764 egresos. Guardar la salida de conciliación fuera de Git.
Repetir el mismo importador devuelve already_applied. **No volver a ejecutar el SQL
de limpieza después de importar**: es una acción destructiva puntual, no idempotencia
de negocio. Para correcciones posteriores usar los formularios.

## 5. Administrador, arranque y NGROK

Consultar si ya existe el administrador (sin mostrar contraseñas):

```sh
docker exec "$PG_CONTAINER" psql -X -U "$PG_USER" -d "$PG_DB" -c 'SELECT username,role FROM users;'
```

Si no hay cuenta admin, crear una. El comando pide contraseña dos veces; no lleva
claves por argumentos y no contacta proveedores:

```sh
maintenance python -m app.manage create-user --username administracion --role admin
```

Conservar la cuenta si ya existe. Revisar solicitudes antes de iniciar el worker:

```sh
docker exec "$PG_CONTAINER" psql -X -U "$PG_USER" -d "$PG_DB" -c "SELECT id,state,point,voucher_number FROM billing_requests WHERE state IN ('queued','sending','uncertain','check_queued','retry_queued');"
```

Si hay filas, revisar el estado operativo conservado antes de reanudar: una queued
ya fue confirmada y el worker puede emitir al arrancar; una uncertain debe consultarse
por su número. El despliegue no autoriza otra factura ni borra esas operaciones.
En una migración desde el sistema original, esta tabla será nueva y estará vacía.

Con `0055_background_recovery` se consulta automáticamente cada emisión incierta
sin reenviarla. Revisar antes de arrancar también las búsquedas de MP, habilitadas
por defecto según [la guía de Mercado Pago](MERCADO_PAGO.md). Una reversión de
0055 elimina el cursor y las esperas. Revisar primero las solicitudes activas,
respaldar y detener el proceso. Se conservan los eventos y comprobantes.

Para el monitor, consultar `GET /health/workers` en la LAN. Devuelve 200 o 503 y
la hora de la última vuelta terminada sin excepción de cada hilo en Buenos Aires.
Una cola vacía también cuenta como vuelta terminada. Al inicio la hora puede
estar vacía. Se alerta por hilo detenido o por más de cinco minutos sin avance,
adicionales al intervalo de avisos (60 s) o búsqueda MP (600 s). El monitor
indica actividad del proceso. Verificar aparte el resultado de los eventos y
solicitudes. Los datos del monitor se reinician con el proceso.

Conservar `/health` como comprobación de servicio. Usar el 503 de tareas para
avisar y revisar la operación en curso, sin reinicio automático. Hay un solo
hilo fiscal. MP, búsqueda, precios, catálogo y avisos tienen hilos separados.
Los tiempos máximos de conexión y lectura por petición siguen en 5/45 s
para el proveedor fiscal y 5/10 s para MP. No son límites del trámite completo.
Compose concede 330 s al apagado de FastAPI, incluidos hasta 310 s de espera
por la tarea fiscal. Ante un corte en envío se consulta el número guardado.

Recrear únicamente la web, usando la imagen construida y la DB existente:

```sh
dc up -d --no-deps fastapi
dc ps fastapi
docker exec "$APP_CONTAINER" python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).read().decode())"
```

Si el nombre/servicio anterior no coincide con fastapi_app/fastapi y Compose avisa
conflicto de nombre, no eliminar contenedores de infraestructura. Con imagen/config
anterior ya guardadas, adaptar el servicio y recrear únicamente el contenedor web.
No iniciar una segunda copia de la aplicación sobre la misma DB.

**NGROK existente:** conservar su configuración, authtoken, URL y Traffic Policy.
Si ya apunta al nombre fastapi:8000 en la misma red, no se cambia. Un agente del
host puede apuntar a 127.0.0.1:8001. Un contenedor independiente necesita la red
compartida/nombre correcto; su localhost no es la Raspberry. No arrancar el perfil
public si otro agente ya administra la misma URL.

**Solo si se decide administrar ese mismo agente desde este Compose:** detener
el anterior, guardar su manifiesto y configurar NGROK_URL con su URL HTTPS exacta
en .env.prod. El override evita depender de una URL asignada automáticamente:

```sh
dcpub() { docker compose -p "$DEPLOY_PROJECT" --env-file .env.prod -f docker-compose.prod.yml -f docker-compose.ngrok.yml "$@"; }
dcpub config --quiet
dcpub --profile public up -d --no-deps ngrok
```

No ejecutar esta alternativa si el agente existente se mantiene externo. Las
configuraciones adicionales de su Traffic Policy deben conservarse al adaptar el
servicio; el override solo fija URL/destino, no migra políticas del agente anterior.
Adminer, Kuma y Samba no necesitan reinstalarse ni actualizarse en esta operación.

## 6. Verificar funcionamiento sin emitir ni cobrar

1. Abrir el **mismo dominio HTTPS** y comprobar health, menú y formularios. El puerto
   8001 del host está ligado a loopback; HTTP por IP de LAN no es el acceso preparado.
   Cookies Secure de producción requieren HTTPS; /health por HTTP no prueba login.
2. Entrar con el admin existente/nuevo y revisar Configuración. Si es la primera
   migración, completar razón social, domicilio, condición fiscal real, IIBB, fecha
   de inicio y el MISMO CUIT/punto de venta. No usar datos ficticios. Configuración
   guardada en DB prevalece sobre defaults de entorno.
3. ARCA: conservar certificado/clave, ARCA_ACCESS_TOKEN, CUIT y punto. El código
   consulta el último número autorizado para ese CUIT/punto/tipo 11 antes de emitir;
   no reinicia la numeración al limpiar Gestión. No pulsar Confirmar para probar.
4. MP: en Conexión MP comprobar variables presentes y eventos; eso no certifica
   conexión externa. Comparar la URL de notificación configurada con la ruta válida:
   /mp/webhook requiere firma; productos sin firma usan /mp/webhook/legacy/<token>
   según MERCADO_PAGO.md. Conservar la misma aplicación/cuenta y tópicos. Un dominio
   idéntico no arregla un path o secreto incorrecto. No desactivar validaciones.
5. Si la URL antigua no cumple el contrato nuevo, ajustar manualmente el path de
   notificación en el producto correspondiente conservando dominio y credenciales.
   No inventar cobros de prueba productivos: usar evidencias anonimizadas anteriores
   y observar las operaciones normales posteriores. Un 401/404 exige revisar
   firma/path/red, no volver a facturar. Transferencias dependen de qué notifique MP.
6. En Resumen seleccionar el período importado y comprobar ventas/egresos/ganancia;
   efectivo/MP histórico permanece Sin desglose. Descargar el Excel. Facturas y
   cobros conservados se muestran separados y no duplican esas ventas.
7. Revisar logs con datos privados solo localmente y observar health en el Kuma
   existente. No lanzar seeds, simulaciones ni la suite contra esta DB.

Cuando se cierre el ensayo y no se necesite más su copia temporal:

```sh
docker rm -f arca-dys-restorecheck
```

Solo elimina el contenedor temporal con tmpfs; no hay un volumen productivo montado
allí. Conservar dump/checksum, configuración/imagen anteriores y certificado/clave.

## Recuperación y siguientes actualizaciones

Si un paso falla, no continuar con los siguientes ni limpiar de nuevo. Antes de
migrar puede volver a iniciarse el contenedor anterior si esquema/datos siguen
intactos. Después de migrar, el código viejo puede ser incompatible: restaurar el
dump en una DB aislada, verificarlo y coordinar el cambio con la imagen y manifiesto
anteriores. Nunca restaurar encima de una DB activa. Si hubo operaciones fiscales
después del backup, conciliarlas antes de retroceder; el backup no las deshace en ARCA.

En actualizaciones posteriores no se repite limpieza ni importación inicial:
respaldo, ensayo de migraciones, actualización de código/imagen, migración manual
y recreación solo de fastapi. NGROK/MP/certificados y volúmenes siguen iguales.
No se agrega auto-deploy, CRON ni rotación de claves.

Para actualizar de `0014_credit_timestamps` a `0015_supplier_bank_details`, aplicar en
la copia restaurada y luego en producción `alembic upgrade 0015_supplier_bank_details`.
Verificar que `suppliers` conserve las fichas existentes y sus referencias, con
`cbu` y `alias` en NULL antes de iniciar FastAPI. Conservar los archivos efectivos
de Compose que indique el contenedor activo, incluido el override de acceso si existe.
Las dos columnas son aditivas. Ante un problema posterior a la migración, una imagen
de contingencia con el código anterior y la revisión 0015 permite conservar el esquema
y los valores nuevos si se comprobó primero su arranque en la copia aislada.

Para actualizar de `0015_supplier_bank_details` a `0016_credit_deletion`, ensayar
`alembic upgrade 0016_credit_deletion` sobre la copia restaurada y comprobar que
`customer_credits.deleted_at` queda en NULL para todas las filas existentes. Aplicar
la misma revisión en producción con FastAPI detenido y recrear solo ese servicio.
La reversión a 0015 toma un bloqueo y se interrumpe si existe algún fiado eliminado.
Ensayar la reversión en la copia antes de usarla para recuperar el servicio.

## Evidencia y límites

La suite ensaya migración del esquema original conservando cobros/facturas y la
limpieza restringida con datos ficticios. El perfil backup-test restaura datos
descartables. ARM64 se ensayó bajo emulación en H8; no certifica esta Raspberry,
sus montajes, locales ni rendimiento. No se accedió al dispositivo ni se emitió
o cobró para preparar esta guía. El ensayo del respaldo real se ejecuta manualmente.
H17 incorpora el puente MP con 40 grupos/88 filas sintéticas divergentes y
preservación de 3876/3625/181/3624; no constituye una prueba del respaldo real.

Ver [TECNOLOGIAS_Y_CONFIGURACION.md](TECNOLOGIAS_Y_CONFIGURACION.md),
[DATOS_Y_OPERACION.md](DATOS_Y_OPERACION.md), [MERCADO_PAGO.md](MERCADO_PAGO.md) y
[EXECUTION_STATUS.md](EXECUTION_STATUS.md) para contratos/evidencia.


## Transición Fiados autorizada · 21/11/2026

Esta autorización posterior permite la actualización por el agente, sin repetir
la limpieza H15. La instalación efectiva usa `/home/pi/arca_dys`, Compose prod y
`/home/pi/.config/arca-dys-access/docker-compose.access.yml`, servicio `fastapi`.
Conservar entorno, accesos, certificados, PostgreSQL y servicios ajenos.

1. Inventariar la imagen efectiva y comprobar los hashes base del código que se
   sustituye. Guardar dump custom, checksum, imagen y configuración privada en SSD.
2. Restaurar en PostgreSQL efímero con red interna, sin puertos ni certificados o
   entorno productivos. Migrar a 0020, preparar/aplicar dos veces el plan privado.
   Verificar iguales todas las tablas y secuencias anteriores. Nunca pytest sobre
   esa copia real: la suite destructiva solo usa sintéticos en su propia DB.
3. Preparar imagen ARM64 derivada del runtime existente, sin cambiar dependencias;
   etiquetar con commit y guardar manifiesto de archivos. Validar pip check y smoke
   simulado sobre otra DB efímera propia. Comparar configuración efectiva: solo imagen.
4. Revalidar que no haya solicitudes fiscales activas. Detener solo FastAPI;
   tomar respaldo del corte y huellas. La fuente debe coincidir con el plan ensayado.
5. Ejecutar como mantenimiento productivo, sin iniciar web/worker:
   `alembic upgrade head`; luego `python -m scripts.transition_credit_legacy --apply
   --plan /run/fiados-plan.json --expected-database arca_dys --allow-production`.
   Montar únicamente el plan privado necesario. Verificar huellas antes de servir HTTP.
6. Recrear solo `fastapi`, sin build/pull/dependencias; verificar imagen, revisión,
   health, páginas y acceso HTTPS existentes. No hacer POST comerciales de prueba.

La transición conserva todos los originales. Solo asigna automáticamente nombres
únicos; los repetidos siguen en Fiados anteriores con su deuda separada hasta que
una persona los revise en ARCA-35. No se inventan compras/pagos históricos.

Recuperación: antes de migrar basta restablecer el override y la imagen guardados.
Después de 0017 no ejecutar downgrade ni iniciar una imagen antigua contra el
esquema nuevo. Conservar ambos diarios y respaldos; restaurar en una base/cluster
separado, conciliar operaciones posteriores y coordinar el cambio de destino.
No DROP/TRUNCATE sobre la base actual ni restauración destructiva automática.
La ruta y el resultado efectivos se registran en EXECUTION_STATUS.md y Lific.


## Sueldos 0021 y lectura/CRUD · 21/11/2026

Autorización expresa posterior: publicar todos los ajustes de desarrollo y
actualizar Raspberry. 0021_salary_deletion agrega solo deleted_at nullable a
salary_payments. Los nueve pagos inventariados inicialmente permanecen con todos
sus valores y nueva marca NULL; no se elimina ni marca ningún pago al migrar.
Los Fiados que el usuario vinculó después del despliegue anterior se conservan;
no se repite el plan de transición ni la limpieza H15.

Respaldar configuración, imagen y dump en SSD. Restaurar primero en un PostgreSQL
con red interna sin .env.prod/certificados. Comparar las columnas existentes y
secuencias de todas las tablas antes/después; aceptar solo la nueva columna NULL.
El smoke con datos ficticios usa otro PostgreSQL separado de la copia real.
Antes del corte, revalidar solicitudes fiscales, detener solo FastAPI y tomar el
respaldo del momento. Migrar a0021 y recrear solo FastAPI con imagen verificada;
comparar configuración efectiva para asegurar que solo cambia la imagen.

El downgrade a0020 está probado y se rechaza si existe cualquier sueldo dado de
baja: no usarlo para reactivar registros. Una recuperación que lo necesite exige
revisar ese guard y conservar todos los movimientos posteriores. No ejecutar
DROP/TRUNCATE, restauraciones destructivas ni iniciar una imagen de esquema0020
contra una base0021. Conservar respaldo y desplegar una imagen compatible si hay
operaciones nuevas que impiden volver atrás. Ver la evidencia final en Lific.


La entrega final de esta actualización usa `arca-dys-local:crud-5f21686-assets`.
La imagen conserva el contenido exacto del commit5f21686 y ajusta únicamente el
mtime de app/assets/app.css y credits.css al timestamp del commit; comprobar que
sus URLs asset_url cambien para que los clientes reciban los estilos nuevos.
Al preparar archivos tar para una imagen, no dejar mtime0 en assets cambiados.
La imagen por sí sola no prueba la interfaz: verificar HTML/URLs/HTTP y código.
Respaldo efectivo: deploy_crud_20261121.FIVX4s en el directorio SSD de backups.

## Faltantes 0022

Esta actualización ordinaria agrega seis tablas vacías sobre `0021_salary_deletion`.
La autorización del nuevo hito comprende inventario, ensayo aislado y corte de
ARCA DYS. Usar la instalación efectiva y el procedimiento de Compose del host.
Para habilitar la sincronización comercial, seguir también [catálogo 0023](#catálogo-0023).

1. Inventariar imagen activa, proyecto/archivos Compose efectivos, revisión
   Alembic, salud HTTP y de PostgreSQL, cola fiscal y espacio en el SSD. Verificar
   que la ruta pública de NGROK siga limitada al webhook. Trabajar en una copia
   separada del commit publicado y construir la imagen productiva para `linux/arm64`.
   Inspeccionar la arquitectura y el diff. Ejecutar la suite, el perfil `backup-test`
   y el smoke de la imagen en una red interna con datos ficticios.
2. Guardar el manifiesto efectivo, configuración e imagen anterior en una carpeta
   privada del SSD. Crear un dump custom y su checksum. Restaurar el dump en un
   PostgreSQL aislado con `pg_restore --exit-on-error` y comprobar que parta de
   `0021_salary_deletion`. Ejecutar `copycmd alembic upgrade 0022_restock` con el
   candidato, según el arranque aislado del paso 3 de esta guía. Comparar filas,
   referencias y secuencias de tablas existentes antes y después del ensayo.
   Los seis conjuntos nuevos deben estar vacíos. Ensayar la reversión en una
   copia y el flujo funcional en otra base con datos ficticios. La limpieza H15
   queda fuera de la ventana de esta actualización.
3. En una ventana acordada, comprobar que no haya una emisión fiscal en curso.
   Detener solo FastAPI, tomar el respaldo del corte y repetir restauración y
   migración sobre la copia del corte. Con el manifiesto efectivo apuntando a la
   imagen ARM64 probada, ejecutar:

   ```sh
   dc run --rm --no-deps fastapi alembic upgrade 0022_restock
   dc up -d --no-deps --force-recreate fastapi
   ```

4. Comprobar `/health`, Alembic `0022_restock` y el acceso a Facturación, Gestión,
   proveedores, Resumen, Sueldos, Fiados y las cuatro vistas de Faltantes desde
   la LAN. Revisar logs de arranque, estado de cola y conectividad del webhook
   existente con observaciones de solo lectura. Comparar la configuración
   efectiva y los IDs de los demás contenedores con el inventario. Mantener los
   montajes, redes y configuración del túnel vigentes. Las comprobaciones en
   producción usan páginas y consultas de lectura, con las pruebas de escritura
   reservadas a la base simulada.

### Reversión de 0022

- Antes de migrar, volver a la imagen y manifiesto anteriores si la base conserva
  `0021_salary_deletion`.
- Después de migrar, el arranque de la imagen anterior requiere `0021_salary_deletion`.
  Con FastAPI detenido y respaldo actualizado, ejecutar **con la imagen nueva**
  `dc run --rm --no-deps fastapi alembic downgrade 0021_salary_deletion` solo si
  las seis tablas nuevas siguen vacías. El guard de la migración comprueba esa
  condición bajo bloqueo y aborta si encuentra cualquier fila. Cambiar a la
  imagen anterior después de confirmar la revisión y recrear solo FastAPI.
- Si Faltantes ya tiene datos, conservar `0022_restock` y usar una imagen
  correctiva compatible. Restaurar un respaldo en una base separada para
  investigar o conciliar. Conservar las operaciones posteriores al respaldo,
  incluidas las fiscales, al decidir cualquier recuperación.

## Catálogo 0023

La imagen nueva requiere `0023_restock_catalog`. Desde `0021_salary_deletion`,
`alembic upgrade 0023_restock_catalog` aplica también `0022_restock`. Verificar
las dos revisiones sobre el respaldo restaurado antes del corte. Antes de crear
fichas o pedidos se puede ensayar `alembic downgrade 0021_salary_deletion` para
volver a la imagen original. Los guards preservan el módulo si ya hay filas.
Si se cargaron datos, mantener el esquema con una imagen compatible.

Sumar el archivo versionado `docker-compose.catalog.yml` al Compose efectivo de
ARCA. Este override incorpora únicamente FastAPI a la red externa existente
`dys-arca-catalog`, además de su red actual. Verificar con `docker network inspect`
que sea un bridge interno. Usar un archivo privado legible por el operador de
Compose, con permisos `0600`, que contenga la variable `DYS_ARCA_CATALOG_TOKEN`
provista por Dulce y Salado. La ruta predeterminada del override es
`/home/pi/.config/arca-dys-access/catalog.env` y se puede indicar otra con
`DYS_ARCA_CATALOG_ENV_FILE`. Verificar el manifiesto resultante en el host y
mantener el valor del token en el canal de secretos.

Con FastAPI creado desde la imagen ARM64 publicada, comprobar `/health`,
las rutas privadas de Faltantes, la conectividad y el alcance de la API al
servicio interno. Hacer la primera carga con **Sincronizar catálogo** o con
`dc exec -T fastapi python -m app.manage sync-restock-catalog --full`.
Contrastar los conteos por estado y la fecha de sincronización.
Desde el 18/12/2026 el worker repite la sincronización solo cada 15 minutos
(primera lectura un minuto después de arrancar). Se cambia con
`DYS_CATALOG_SYNC_MINUTES` (0 la apaga). El último éxito o error se ve en
Faltantes → Productos; un fallo conserva la copia y se reintenta en la próxima vuelta. Repetir una
lectura completa para verificar que las fichas conservan su ID y versión en
ausencia de cambios. Los productos locales se comprueban en el ensayo aislado.
