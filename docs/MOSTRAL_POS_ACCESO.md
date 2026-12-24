# Acceso privado de Mostral POS v1

ARCA DyS verifica dos identidades independientes. Cada puesto tiene un UUID y un
token aleatorio de 256 bits. Cada operador tiene un UUID, una contraseña propia
y permisos explícitos. El servidor guarda huellas SHA-256 de los tokens y
PBKDF2 con sal de las contraseñas. Una sesión de operador sólo funciona con el
puesto que la inició. [ARCA-53](https://lific.dulceysalado.ar/ARCA/issues/ARCA-53)

## Red privada

La API queda deshabilitada si faltan `MOSTRAL_POS_HOSTS` o
`MOSTRAL_POS_CLIENT_NETWORKS`. Configurá ambos valores en el proceso de ARCA
para habilitarla. El primero enumera nombres de destino exactos y el segundo
enumera las redes CIDR de los clientes autorizados. Ambos aceptan valores
separados por comas. Una red inválida o fuera de los rangos privados deja el
prefijo deshabilitado. En producción exige HTTPS y una dirección cliente de
LAN privada, Tailscale o IPv6 local. El loopback se admite en desarrollo y
pruebas. Un pedido fuera de esas condiciones obtiene `404`.

Al habilitar la API, enrutar el prefijo sólo desde el ingreso HTTPS privado.
Si el proxy termina TLS, debe reemplazar las cabeceras reenviadas por los
valores verificados de la conexión. Uvicorn debe confiar exclusivamente en
los proxies privados declarados. El filtro de la aplicación utiliza el esquema
y cliente del servidor ASGI. El túnel público de Mercado Pago debe conservar
su política de aceptar únicamente el `POST` del webhook exacto. El acceso web
de Fiados en el celular utiliza su sesión y CSRF habituales. [Acceso privado de ARCA](ACCESO_PRIVADO.md)

## API de sesión

Todas las rutas usan `/api/mostral/pos/v1`, cuerpos JSON y respuestas `no-store`.
Enviar el token de puesto exclusivamente en `X-Mostral-Station-Token`.

| Método | Solicitud | Respuesta |
| --- | --- | --- |
| `POST /session` | Token del puesto y `{"username":"vendedor-prueba","password":"<contraseña>"}` | `201`, estado de sesión y `operator_token` opaco |
| `GET /session` | Token del puesto y `Authorization: Bearer <operator_token>` | `200`, estado de sesión |
| `DELETE /session` | Las mismas dos credenciales | `204`. Revoca esa sesión y su ventana de efectivo |

El estado incluye `station_id`, `operator_id`, `permissions`, `expires_at` y
`offline_cash`. Para permisos de venta o de caja, `cash_register_id` identifica
el cajón asignado y `active_cash_shift` contiene su `shift_id`, `opened_at` y
`business_date`. Estos campos pueden ser `null` si no hay cajón o turno,
respectivamente, o si falta permiso. Los IDs son UUID v4. Las fechas se devuelven
con zona horaria.
`offline_cash` es `null` si falta `sell`. Con ese permiso contiene
`authorization_id`, `supports_sale_origin`, `valid_from` y `valid_until`. El ID identifica la ventana
y carece de valor como credencial. La respuesta de alta es la única que devuelve
el token de operador.

Un puesto vence a los 90 días. La sesión de operador dura hasta 12 horas, con
tope en el vencimiento del puesto. Para renovarla, volver a iniciar sesión en
línea con la contraseña. A partir del décimo intento fallido dentro de una
ventana de 10 minutos, se bloquean los nuevos ingresos desde ese puesto hasta
que venza la ventana. Las credenciales ausentes, incorrectas, vencidas o
revocadas reciben `401 authentication_required`. Identidad declarada distinta
de la autenticada y permisos insuficientes reciben `403 forbidden`. Los errores
devuelven `{"code":"…","message":"…"}`. [Contrato POS v1](MOSTRAL_POS_API_V1.md)

## Permisos

Asignar a cada persona sólo los permisos que necesita. Las cuentas de prueba
pueden compartir un puesto y un operador puede entrar en dos puestos con sesiones
distintas. Una cuenta web administradora se autentica por su propio flujo.

| Permiso | Operación |
| --- | --- |
| `sell` | Registrar ventas y consultar o reportar el estado de catálogo del puesto. Habilita la ventana de efectivo |
| `sell_on_account` | Agregar un componente fiado. Requiere también `sell` |
| `read_expiries` | Consultar avisos a 15 días y el resumen de vencimientos urgentes por ficha |
| `read_credit` | Consultar cuentas y movimientos de Fiados |
| `create_credit_customer` | Dar de alta personas en Fiados y recuperar los recibos de alta propios |
| `collect_credit` | Cobrar saldos existentes |
| `bill_sale` | Solicitar, consultar al proveedor y reintentar la misma solicitud fiscal en ventas propias. Requiere también `sell`. |
| `report_shortage` | Registrar avisos de faltante de fichas comerciales y recuperar sus propios avisos |
| `void_sale` | Anular una venta |
| `open_cash` | Abrir turno de caja |
| `move_cash` | Registrar ingresos y retiros manuales |
| `close_cash` | Cerrar turno de caja |
| `read_costs` | Consultar costos |
| `approve_prices` | Aprobar propuestas de precios |

Los puestos y operadores existentes conservan sus permisos. Para habilitar el aviso,
usá `set-permissions` con el UUID del operador, **todos** sus permisos actuales y
`read_expiries`. Por ejemplo, si solo tenía `sell`, usá
`set-permissions UUID sell read_expiries`. El operador debe volver a iniciar sesión.
Los permisos son cadenas en la base y el comando los valida contra `Permission`.

Las próximas rutas POS deben exigir `Depends(require_permission(...))` en el
servidor. Usar `principal.require(...)` cuando el permiso adicional depende del
contenido. Comparar los IDs declarados con `principal.validate_ids(...)` y
verificar el alcance del recurso antes de consultar o persistir. Usar la misma
sesión de base de datos hasta confirmar toda la operación. Los permisos de esta
tabla se verifican en el servidor. Cada tarea de negocio incorpora su endpoint.

## Efectivo durante una caída de red

La ventana de efectivo dura hasta cuatro horas desde el ingreso en línea, con
tope en los vencimientos de sesión y puesto. Su inicio es inclusivo y su fin
exclusivo. Mostral deberá obtener en línea una misma respuesta de sesión con
`offline_cash` y `active_cash_shift`, y conservar `authorization_id`, `shift_id`,
`cash_register_id`, `station_id`, `operator_id`, `business_date` y los límites de
la ventana junto a la autorización local. El primer instante utilizable es el
mayor entre `valid_from` y `opened_at`. Si falta alguno de los dos objetos, el
puesto debe ponerse en línea antes de operar. Mostral exige además una revisión
válida del catálogo y secuencia local persistida. Durante la caída se
admiten efectivo y fiados o abonos sin medios electrónicos. Una ventana
vencida detiene nuevas ventas sin conexión. Los registros pendientes se conservan.

Para sincronizar, el mismo puesto y operador pueden recuperar acceso con otra
sesión. Si se anunció `supports_sale_origin`, Mostral adjunta
`offline_authorization_id` a la venta durante la ventana autorizada. ARCA exige
`sell` vigente y verifica la sesión de origen para la hora de la venta.
Cerrar o revocar la sesión corta su ventana a partir de ese instante.
Los pagos electrónicos siguen requiriendo conexión al cobrar. El flujo
de fiados diferidos mantiene `offline=true`. Ver [conciliación y cierre
excepcional](MOSTRAL_POS_API_V1.md#conciliación-con-el-turno-abierto).

## Alta, renovación y baja en desarrollo

Usar un proyecto Compose de desarrollo separado. En PowerShell, desde la raíz
del repositorio, migrar esa base local y dar de alta los ejemplos. La consola
pide la contraseña del operador sin eco. Conservar sus UUID para gestionarlos.
Copiar el token de puesto a un almacenamiento local protegido al recibirlo.

```powershell
docker compose -p arca-dys-pos-dev -f docker-compose.dev.yml run --build --rm fastapi alembic upgrade head
docker compose -p arca-dys-pos-dev -f docker-compose.dev.yml run --rm fastapi python -m app.manage_mostral_pos create-station "Puesto de prueba"
docker compose -p arca-dys-pos-dev -f docker-compose.dev.yml run --rm fastapi python -m app.manage_mostral_pos create-operator vendedor-prueba sell
```

Con el UUID devuelto, usar el mismo comando Compose y reemplazar la parte que
sigue a `python -m app.manage_mostral_pos` por la acción correspondiente.

| Acción | Efecto |
| --- | --- |
| `renew-station UUID` | Emite otro token para el mismo puesto y revoca sus sesiones anteriores |
| `renew-operator UUID` | Pide contraseña nueva, habilita el operador y revoca sus sesiones anteriores |
| `set-permissions UUID sell read_credit` | Reemplaza los permisos actuales y revoca las sesiones. Sin permisos después del UUID, retira todos |
| `revoke-station UUID` | Revoca el puesto y sus sesiones |
| `revoke-operator UUID` | Revoca el operador y sus sesiones en todos los puestos |
| `create-register "Cajón de prueba"` | Registra un cajón físico y devuelve su UUID |
| `assign-register UUID_PUESTO UUID_CAJÓN` | Asigna el puesto al cajón. Dos puestos pueden compartir el mismo UUID de cajón |
| `unassign-register UUID_PUESTO` | Retira la asignación del puesto |

Configurá los puestos antes de abrir el turno. La consola admite cambios de
asignación cuando los cajones involucrados están sin turno abierto. Los puestos
ya existentes reciben una asignación vacía al migrar a `0025_mostral_pos_cash`.

La migración `0024_mostral_pos_access` agrega cuatro tablas. La auditoría de
altas, renovaciones, bajas, permisos e inicio y cierre de sesión queda en
`pos_access_events`. Los rechazos se registran con motivos fijos e IDs
verificados cuando están disponibles. Tokens, contraseñas, datos de clientes y
cuerpos de solicitudes quedan fuera de la auditoría. El downgrade se admite
únicamente con las tablas POS vacías.

```powershell
docker compose -f docker-compose.test.yml run --build --rm test
```

## Recuperar la central desde dos puestos (ARCA-99, revisión 0058)

1. Aislá la restauración de las colas y conservá la central y ambas bases locales.
   Si falta un disco, recuperá la última copia del puesto con MOST-57. La copia
   sólo alcanza hasta su propia hora. Anotá qué quedó sin respaldo.
2. Cerrá Mostral. Desde el código de Mostral, exportá en cada netbook con la hora
   de inicio de la copia central o un corte anterior. Usá rutas y nombres distintos.
   El archivo contiene datos personales. Guardalo en privado junto al informe.
   El exportador lee SQLite y migra una copia temporal.

   ```powershell
   python -m mostrador.recovery "datos\operativa.sqlite3" "2026-12-24T03:00:00-03:00" "puesto1.json"
   ```

3. Ensayá sobre la copia restaurada, sin otros escritores. Dentro del contenedor
   de ArcaDyS, con el rol dueño de las secuencias, ejecutá por cada archivo

   ```sh
   python -m app.manage_mostral_pos import-recovery /tmp/puesto1.json --by "Encargada" --note "Ensayo copia 24/12 03 h"
   ```

   El ensayo usa las validaciones reales, bloquea temporalmente las tablas con
   numeración automática y revierte filas y secuencias al finalizar. Con
   `dry_run=true`, `imported` cuenta operaciones que se podrían guardar.
   `present` requiere el mismo UUID y huella. `operations` detalla cada resultado.
   `decisions` lista conflictos y faltantes. Si hay alguno, el comando termina con
   código 2. El código 1 indica un problema de ejecución o de archivo.
4. Empezá por el puesto que conserva la apertura y las altas. Si falta el comando
   de apertura en ambos, verificá el cajón, la fecha comercial y el fondo. Repetí
   con `--opening-cash UUID_DEL_TURNO=500` por cada fondo documentado, en pesos
   enteros. El turno reconstruido usa la primera hora disponible y la identidad
   de la operación que lo recupera. Una operación anterior del otro puesto puede
   adelantar la hora efectiva dentro de la fecha comercial. No se conoce la hora
   exacta ni quién abrió en ese caso.
5. Para guardar, repetí el comando con `--apply`. Cada operación se confirma con
   su auditoría en `pos_recovery_imports` o se revierte completa. El código 2
   puede acompañar éxitos parciales. Repetí ambos planes para resolver dependencias
   entre puestos, sin editar comandos ni generar otros UUID. Ante interrupción,
   repetí el ensayo para consultar lo ya presente.
6. Conciliá secuencias, caja, proveedores, saldos, comprobantes y revisiones
   antes de reconectar los puestos. No reenvíes colas con cuentas dudosas.

La API devuelve `creation_id` opcional. Para altas de Mostral es el UUID de la
operación. Para cuentas web es un UUID estable derivado de la clave del alta.
El plan conserva esa referencia, el nombre y el teléfono al cargar cada movimiento.
Sólo un UUID local pendiente puede resolverse al número devuelto por su alta.
Un número anterior ocupado por otra alta, una identidad incompleta o diferencias
de nombre o teléfono requieren decisión en Fiados. Los planes antiguos
`mostral-recovery/1` se aceptan. Sin identidad verificable sólo se reconocen
movimientos de cuenta ya presentes con la misma huella.

Las revisiones locales sin recibo coincidente quedan para conciliar. SQLite anterior
a la versión 13 no conservaba comandos retirados de altas, caja y correcciones.
Una marca de cierre sola no contiene el conteo ni las preparaciones. Para importar
un cierre hacen falta comando confirmado, conteo y todas las preparaciones válidas.
Tampoco se infieren autorizaciones offline faltantes, acreditaciones, devoluciones
ni facturas. Verificá las referencias originales sin cobrar ni emitir otra vez.
