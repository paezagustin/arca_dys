# Arquitectura

Python 3.11, FastAPI, SQLAlchemy 2.0, Jinja2, PostgreSQL 17.8 y Docker Compose.
Monolito modular: una aplicación y un worker del mismo proceso, sin broker, SPA,
frontend compilado ni framework adicional. La base coordina transacciones y trabajo
durable. Servicios de negocio sin HTML; rutas presentan resultados y validan acceso.

```mermaid
flowchart LR
    U[Usuaria] --> W[Web local / admin]
    MP[Notificaciones MP] --> I[Inbox persistente]
    I --> Q[Worker local]
    W --> F[Solicitudes fiscales]
    F --> Q
    Q --> A[Adaptadores ARCA y MP]
    Q --> C[Cobros MP]
    W --> G[Gestión y proveedores]
    X[Tres JSON privados] --> V[Script de consola puntual]
    V --> G
    G --> R[Métricas]
    F --> P[PDF local]
    R -. consulta separada .-> F
    R -. consulta separada .-> C
```

## Responsabilidades
| Área | Archivos principales | Datos y garantías |
| --- | --- | --- |
| Web | api/, web.py, templates/, assets/ | Sesión, CSRF, filtros, confirmaciones, paginación SQL y mensajes. |
| Facturación | services/billing.py, fiscal_gateway.py, arca/ | Solicitud, snapshot, reserva exclusiva y bloqueo por punto/tipo. |
| Comprobantes | services/invoices.py | ReportLab local, QR dinámico, total exacto 50/50, sin reemisión. |
| MP | services/mp.py, mp_inbox.py, payments.py | Inbox antes de ACK, GET canónico con timeout, identidad externa e historial. |
| Gestión | services/business.py | Ventas manuales independientes, egresos En Blanco/En Negro y proveedores. |
| Sueldos | services/registers.py, api/registers.py | Registros simples, ENUM nativos, UUID/versión, CSRF y baja lógica de Sueldos con bloqueo; listados/Resumen/Excel comparten vigencia. |
| Fiados | models/credits.py, services/credits.py, api/credits.py | Personas/celular, movimientos enteros, correcciones trazables/baja lógica, saldo global, UUID/versión/bloqueos y CSRF. Vínculos explícitos a customer_credits sin modificar sus originales. Mensaje WhatsApp local, sin API. |
| Faltantes | models/restock.py, services/restock.py, services/restock_catalog.py, api/restock.py | Necesidad única activa, N:M con proveedores, confirmación y recepción transaccionales, snapshots de pedidos y proyección local del catálogo. Ver [FALTANTES.md](FALTANTES.md). |
| Carga inicial | scripts/import_business_json.py | JSON privados, transacción, recibo idempotente, claves explícitas y conciliación mensual. |
| Reportes | services/metrics.py | SQL/Decimal, datos vigentes, fuentes separadas y gráficos SVG. |
| Configuración | services/settings.py, access.py | Roles, sesiones revocables, límites/emisor versionados. |

## Mostral POS

El contrato v1 especifica los mensajes privados de venta, caja y Fiados para
puestos Windows. Incluye esquemas y casos de prueba independientes del servidor.
[Contrato Mostral POS v1](MOSTRAL_POS_API_V1.md)

La apertura bloquea el cajón y fija los puestos que comparten el turno. La
fecha comercial se calcula en Buenos Aires en el momento de recepción. El
registro `pos_operations` conserva la identidad, huella del comando y recibo.
El turno o movimiento se confirma en la misma transacción y un reenvío
autorizado recupera el recibo original. Los retiros pueden enlazar un egreso de
Gestión mediante una referencia única. [Configuración de cajones](MOSTRAL_POS_ACCESO.md#alta-renovación-y-baja-en-desarrollo)

`pos_sales` guarda el comando completo como snapshot junto al total y el
efectivo neto. La venta y su recibo en `pos_operations` se confirman en la misma
transacción. El bloqueo del turno coordina las altas y la combinación de turno,
puesto y secuencia es única. El esperado de caja suma el efectivo directamente
desde las ventas y los abonos de Fiados, y usa los movimientos manuales para
los ingresos y retiros.
Las ventas conservan la fecha comercial de su turno y el catálogo aplicado.

La API privada de Fiados consulta `credit_customers` y el saldo de sus
movimientos vigentes. El alta comparte la validación y el bloqueo de nombres de
la web, y confirma la persona y su recibo en una sola transacción. La persona
conserva el ID central entero. Los permisos de consulta y alta son independientes.

La venta fiada añade una compra por la parte adeudada en la transacción de la
venta. El abono guarda el reparto de una cobranza en `pos_credit_payments` y
debita la cuenta en la transacción de su recibo. Ambas escrituras bloquean el
turno y luego la cuenta. El diario enlaza el movimiento a `pos_operations`
y protege sus filas POS de correcciones manuales. La web y los puestos leen
el mismo saldo.

El cierre comparte el bloqueo del turno con ventas, abonos y movimientos.
`pos_cash_checkpoints` conserva los reportes de cada puesto y sus invalidaciones.
`pos_cash_closures` conserva el esperado calculado al cerrar y referencia el recibo
del arqueo. Las ventas recibidas después del cierre quedan en `pos_late_sales`
hasta que una cuenta administradora las concilia desde **Caja Mostral**. La
incorporación registra el operador original y la resolución administrativa,
y conserva el arqueo. El reporte SQL consolida importes por turno, puesto y
operador, con identificación de ventas conciliadas.

Las ventas Mostral verifican Mercado Pago contra la evidencia canónica del
inbox. `pos_sale_mp_payments` enlaza cada pago a una venta como máximo, en la
transacción de la venta. El vínculo conserva el historial comercial aunque
después cambie el estado del pago. Las consultas del puesto leen la base local.

Facturar una venta exige una acción explícita y el permiso `bill_sale`. La
solicitud única por venta usa el total comercial exacto y reserva todos sus
pagos MP completos en el circuito fiscal existente. La confirmación fiscal
persiste el comprobante, los vínculos y las marcas MP juntos. El PDF del POS usa
el comprobante fiscal guardado y puede descargarse después de renovar la sesión.

Las correcciones de Mostral agregan una operación compensatoria con líneas y
reparto, vinculada a la venta original y al turno que atiende la devolución.
El bloqueo de la venta coordina tanto los topes de corrección como el pedido
fiscal. El arqueo descuenta sólo los reintegros en efectivo de su turno. La
cuenta de Fiados usa un movimiento negativo propio para reducir deuda, y
protege el efectivo de abonos usados como respaldo de reintegros. Los pagos y
comprobantes originales conservan su historial.

**Ventas Mostral** agrega la consulta administrativa por fecha comercial.
El tablero comparte el diario SQL del cierre, y sus totales, paginación y
diagnóstico de puestos se leen en una transacción de sólo lectura con snapshot
estable. Los desgloses por cobro y presentación expanden los snapshots
confirmados. Una corrección toma presentación y medio originales, pero se
atribuye al turno, puesto y operador que la registró. El rubro histórico de la
venta libre está en su línea. El rubro de artículo se identifica como actual
cuando se encuentra la presentación en la copia local de DYS. Los reportes
usan los checkpoints del turno y el registro de ventas tardías para indicar
pendientes de confirmación y conciliación.

Cada puesto autenticado con permiso de venta puede informar su revisión
instalada, hora de aplicación y cantidades pendientes. `pos_catalog_status`
conserva una fila por puesto y acepta reemplazarla sólo con una secuencia
mayor. **Caja Mostral** avisa sobre revisiones distintas o desconocidas, falta
de reportes recientes y credenciales vencidas. La comparación usa la última
publicación conciliada según la fecha registrada en DYS. Los reportes se
mantienen independientes de los checkpoints y arqueos del turno.
[Contrato de reporte por puesto](MOSTRAL_POS_API_V1.md#revisión-aplicada-y-pendientes-del-puesto)

## Flujos fiscales
La web prepara una confirmación con sesión de navegador, IDs estables, cantidad, importe,
versión de ajustes y vencimiento. TODO resuelve todo el filtro en el servidor;
seleccionados revalida cada ID. Confirmar crea una solicitud durable y devuelve
rápidamente su página de estado. El worker procesa después, fuera de HTTP.

Antes de emitir se guardan snapshot, reservas, solicitud, número y payload. Un
bloqueo de sesión PostgreSQL por punto/tipo se conserva entre commits y llamadas,
y se libera antes de devolver la conexión al pool. La configuración se coordina
con un bloqueo compartido/exclusivo. El worker revalida pagos por posibles devoluciones.

Estados principales: queued → sending → authorized / rejected / uncertain.
prepared conserva intentos que no pudieron enviarse; check_queued y retry_queued
guardan acciones de recuperación. Un sending sin proceso dueño pasa a consulta;
no se reenvía automáticamente. Una incertidumbre bloquea otra emisión del mismo punto.
Consultar exige coincidencia de punto/tipo/número/fecha/documento/moneda/importe.
Solo ausencia inequívoca habilita reintento explícito del MISMO payload y número.

Factura, raw_afip_response, vínculos, todas las marcas facturado y resultado se
confirman juntos. Un CAE seguido de fallo DB/ACK no autoriza otra factura: se recupera
la operación original. La idempotencia vive en DB, no en un botón deshabilitado.
El PDF se genera de la factura y su snapshot inmutable, sin contactar al proveedor.
Los históricos incompletos se identifican y no se rellenan con información inventada.

El adaptador afip.py conserva respuestas estructuradas, con conexión 5s/lectura 45s,
sin redirecciones ni reintentos POST automáticos. Usa certificados ya instalados;
se retiraron automatizaciones de creación de certificados y seeds antiguos.

## MP y worker
POST firmado o entrada legacy validada confirma primero el inbox. Una clave de
evento evita entregas idénticas; el ID canónico de pago evita duplicación de efectos.
El worker toma filas con SKIP LOCKED, lee el proveedor y actualiza pago/historial de
forma atómica, con orden por timestamp. Fallos se conservan y reintentan con espera.
El procesamiento MP no importa ni invoca servicios fiscales. Worker fiscal y MP
comparten hilo con prioridades acotadas, sin sumar infraestructura.
Los contratos efectivos y sus límites están en MERCADO_PAGO.md.

## Gestión y originales
BusinessEntry conserva cierres independientes de pagos/facturas. day_closing.py
consulta solo la DB para sugerir los cobros MP aprobados de la fecha, incluidos
los facturados y con exclusión de los grupos históricos ambiguos. La usuaria puede
modificarlo. business.py valida efectivo/MP y calcula la suma en servidor; no se impone igualdad con otras fuentes. UUID de formulario, venta
vigente única por fecha y bloqueo/versión en ediciones sin historial.
Las anulaciones heredadas siguen excluidas; se pueden archivar proveedores. Proveedores sin stock ni cuenta corriente.
La carga inicial JSON valida los tres archivos y confirma todos los registros en
una transacción con bloqueo, comprobación de período vacío y conciliación mensual.
Los históricos de ventas conservan el desglose NULL. Un recibo con hash canónico
en import_batches impide repetir la carga. Las tablas import_rows/import_supplier_maps
legadas permanecen por integridad, sin funciones web Excel. Se eliminan rutas,
plantillas, lectores y scripts del importador anterior. No cambian migraciones
publicadas ni el esquema. Ver GESTION.md e IMPORTACION_JSON.md.

## Esquema
Las revisiones publicadas permanecen inmutables. El arranque comprueba head, sin
create_all ni migración automática productiva. Desarrollo/test migran explícitamente
antes del arranque. Baseline congelado independiente del ORM para adoptar el esquema
original sin recrearlo. La exportación Adminer contiene estructura y no datos.

| Revisión | Cambio |
| --- | --- |
| 0001_legacy | Cinco tablas originales, metadatos/exportación congelados. |
| 0002_cleanup | Campos de resolución, logs_invoice y payments.id_arca, con rechazo si contienen información. resolution_by no existía. |
| 0003_billing | Solicitudes, reservas y proveedor simulado persistente. |
| 0004_mp | Auditoría de duplicados antes de unicidad, inbox e historial. |
| 0005_settings | Acceso, configuración, auditoría y confirmaciones. |
| 0006_listings | Índices de listados y cola. |
| 0007_business | Gestión, proveedores y Float → NUMERIC con original y conciliación por fila. |
| 0008_import | Lotes/orígenes/celdas y decisiones del Excel. |
| 0009_reports | Índices de agregación por período. |
| 0010_simple_business | Egresos white/black, retiro de campos/historiales, sesiones anónimas y propietario de confirmaciones. |
| 0011_sales_payroll_credits | Desglose nullable de ventas, ENUM de empleados/medios, Sueldos y Fiados; sin alterar totales previos. |
| 0012_credit_paid_date | paid_date nullable en Fiados; no completa fechas anteriores y exige NULL si no está pagado. |
| 0013_mp_identity | Identidad MP separada, snapshots originales, evidencia de actualizaciones y protección de grupos históricos repetidos. |
| 0014_credit_timestamps | Hora de alta y pago de Fiados con zona horaria. Conserva las fechas históricas y deja nulas las horas desconocidas. |
| 0015_supplier_bank_details | CBU y alias opcionales en proveedores. Las fichas existentes conservan sus datos y reciben ambos campos en NULL. |
| 0016_credit_deletion | Marca de baja nullable en Fiados. Conserva el contenido de los registros, su UUID y sus fechas de alta y pago. |
| 0017_credit_accounts | Personas, movimientos inmutables y vínculos a históricos; no agrupa ni traslada datos automáticamente. NUMERIC entero sin redondeo por escala. Solo ensayada en desarrollo/pruebas. |
| 0018_credit_updates | Celular opcional, versión y baja lógica de movimiento. UPDATE controlado con evidencia antes/después por trigger en credit_movement_changes inmutable; conserva identidad/secuencia/tipo y fuente legada. |
| 0022_restock | Seis tablas aditivas para productos, proveedores asociados, faltantes, pedidos y estado de sincronización. El downgrade se admite con las tablas nuevas vacías. |
| 0023_restock_catalog | Estados de ficha y categoría de Dulce y Salado, descripción de origen en los pedidos y marcas de sincronización. Las columnas nuevas quedan en NULL para los registros anteriores. |
| 0024_mostral_pos_access | Puestos y operadores, sesiones ligadas al puesto con ventana de efectivo y auditoría de acceso. Migración aditiva. |
| 0025_mostral_pos_cash | Cajones, turnos, composición por puesto, recibos y movimientos manuales. La asignación de puestos existentes queda en NULL. |
| 0026_mostral_pos_sales | Ventas confirmadas con snapshot de líneas y cobros, secuencia única por turno y puesto y efectivo neto. Reversión limitada a una tabla de ventas vacía. |
| 0027_mostral_pos_credits | Origen POS nullable en el diario de Fiados y cobranzas por turno con desglose. Conserva los movimientos y las ventas anteriores. La reversión exige que no existan movimientos vinculados ni cobranzas POS. |
| 0028_mostral_pos_close | Confirmaciones por puesto, arqueos y ventas tardías. La reversión exige que las tres tablas nuevas estén vacías. |
| 0029_mostral_pos_billing | Vínculos únicos de venta a cobros MP y solicitudes fiscales. Conserva las ventas, pagos y solicitudes anteriores. La reversión exige ausencia de vínculos. |
| 0030_mostral_pos_corrections | Operaciones compensatorias de ventas, origen de reintegros de abonos y tipo aditivo en el diario de Fiados. Conserva las ventas y arqueos previos. |
| 0031_supplier_price_csv | Lotes de listas CSV, filas validadas y originales privados. La huella se deduplica por proveedor. La reversión requiere el historial vacío. |
| 0032_supplier_cost_revisions | Unidad de venta estructurada en la copia DYS y equivalencias fechadas con condiciones de costo y referencia a la fila CSV. La reversión requiere que no haya equivalencias aprobadas. |
| 0033_supplier_markup | Historial de recargos por presentación desde la fecha de lista, con porcentaje anterior, fila de origen y cuenta que confirmó. La reversión requiere el historial vacío. |
| 0034_supplier_price_review | Decisión única por fila, con identidad estable para las aprobaciones que se enviarán a DYS. Conserva costo, precio esperado, precio final y origen de revisión. La reversión requiere que la tabla de decisiones esté vacía. |
| 0035_supplier_price_publish | Cola transaccional de lotes DYS y operaciones por decisión con precio/revisión aprobados. Conserva el comprobante de DYS con sus resultados y revisión de catálogo. Reversión con el historial de publicaciones vacío. |
| 0036_pos_catalog_status | Último reporte de revisión aplicada, contacto y cantidades pendientes por puesto. Los puestos existentes parten sin reporte. La reversión requiere que la tabla de reportes esté vacía. |
| 0037_supplier_price_download | Historial de descargas programadas y vínculo al lote CSV cuando se guarda. La reversión requiere que el historial esté vacío. |
| 0021_salary_deletion | Agrega deleted_at nullable a Sueldos. Conserva todos los valores y rechaza downgrade si reactivaría pagos eliminados. |
| 0020_credit_person_names | Capitaliza cada palabra y recompone búsqueda, sin fusionar identidades ni modificar customer_credits. |
| 0019_credit_local_phone | Celular argentino de 10 dígitos. Convierte únicamente 549+10 dígitos y rechaza formatos ambiguos sin cambios; CHECK de formato y versión incrementada al convertir. |

El puente versionado de migrations/mp_legacy_bridge.py permite la transición
explícita desde 0001-0003 cuando 0004 rechaza duplicados, sin modificar revisiones
publicadas ni eliminar registros. DDL, validaciones de esquema, registro interno
de la etapa alternativa y avance a 0013 comparten una única transacción.
No equivale a un stamp manual. Ver [procedimiento y compatibilidad](MIGRACION_MP_LEGACY.md).
La identidad externa pasa a mp_payment_identities (PK); el índice de payments es
no único para conservar los IDs internos originales y todas sus relaciones.
Los grupos repetidos quedan disponibles en Auditoría con todas sus filas.
Facturación, Cobros MP, el total de cobros de Resumen y la sugerencia de Gestión
usan las identidades operativas. Los cierres guardados conservan sus importes.

Se conserva payments.bill por compatibilidad histórica; la elegibilidad usa estado,
registered_arca, reservas y vínculos. Otros campos históricos no se eliminan por
falta de escritura reciente. invoices.raw_afip_response queda poblado para nuevas
autorizaciones; no se inventan respuestas previas. Los importes usan NUMERIC(18,2).

## Formularios y navegación H12
base.html usa details/summary nativo para el menú, con icono de tres líneas y
span del nombre activo; actualizar el texto no elimina el SVG. app.js adapta su estado al
breakpoint de 900px. En móvil abre cada página con el menú cerrado. Las pantallas de
uso diario ofrecen un botón para contraer o expandir la barra lateral en escritorio.
La preferencia se guarda en el navegador. Administración y Salir aparecen antes del footer.
Los montos nuevos no traen cero precargado; MP positivo conserva la sugerencia local.
business.py exige al menos un componente del cierre y convierte el otro vacío a
cero. La suma y la validación siguen en servidor. No cambia el esquema de datos.

## Filtros de reportes

Los enlaces y formularios GET conservan sus rutas, parámetros y renderizado Jinja.
`reports.js` solicita el mismo HTML con `fetch`, y utiliza los bloques marcados con
`data-report-results` para actualizar los resultados y sus totales. La paginación
reemplaza únicamente el bloque de su listado y sincroniza las URL de los demás
paginadores. El historial del navegador conserva las consultas aplicadas. Si falla
una solicitud, la pantalla conserva los resultados anteriores y muestra el error.

## Entornos y acceso
Dev/test solo aceptan mock. Producción exige ENV=production, modo production y
ALLOW_LIVE_OPERATIONS=true. .env no se descubre automáticamente; APP_ENV_FILE debe
ser explícito. Ningún import, seed o arranque llama a proveedores.

API/DB de pruebas están en red interna, sin secretos ni certificados. Solo el proxy
dev expone 127.0.0.1:8001; no sirve de proxy genérico. Suite x86 y ARM usan proyectos
distintos y DB descartables. La simulación persiste comprobantes propios identificados
SIM/SIN VALIDEZ FISCAL y permite probar pérdida de respuestas y reinicios.

Sesiones opacas hasheadas, expiración, roles y CSRF; Facturación, Gestión, Resumen, Sueldos, Fiados y Faltantes
permiten uso anónimo; las demás secciones requieren admin. Health/assets públicos; webhooks usan su propio contrato. CSP sin
CDN ni scripts inline, límites de cuerpo, salidas HTML escapadas y
errores sin SQL/credenciales. CSS/JS versionados evitan estilos antiguos al actualizar.
La API Mostral POS exige transporte privado, dos credenciales y autorización
por operación. Sus sesiones y auditoría tienen tablas propias. [Acceso Mostral POS](MOSTRAL_POS_ACCESO.md)
No se agregan exportadores de telemetría ni servicios externos de observabilidad.
Dependencias directas en requirements.in y resolución fijada en requirements.txt;
se conserva SQLAlchemy 2.0 y se eliminan pymysql/SDK MP que ya no se utilizan.

Los sueldos se agregan por fecha/empleado en metrics.py y reducen Ganancia una sola
vez; no se insertan también en business_entries. Excel añade hojas de desglose y
sueldos sin alterar las seis columnas originales.

Fiados usa credit_customers como identidad y credit_movements como diario: compras,
pagos, saldos anteriores incorporados y anulaciones. El saldo y los períodos se
calculan por secuencia de registro con agregaciones y ventanas SQL; una fecha
anterior no reordena el historial confirmado. Cada escritura monetaria bloquea
la persona, revalida versión y conserva UUID/huella para reenvíos. Los triggers
rechazan DELETE físico y UPDATE sin versión/comando; las correcciones de compras
y pagos conservan snapshots completos antes/después en una tabla inmutable. La
baja conserva la fila y queda excluida de agregaciones/mensajes. Se valida que
ningún saldo por secuencia sea negativo al corregir importes. Los vínculos y
fuentes vinculadas permanecen inmutables. customer_credits permanece como
fuente histórica; una revisión humana crea credit_legacy_links y, si corresponde,
un saldo inicial, sin reconstruir pagos desconocidos. Los originales vinculados
quedan protegidos; los eliminados no se reactivan. Las operaciones manuales de
Fiados son independientes de la caja POS, Gestión, MP y Facturación.
Ver [Fiados](FIADOS.md).
No hay nuevas dependencias ni servicios de aplicación; el Compose adicional solo
aísla la instancia local de revisión y su volumen.

## Despliegue manual y limpieza inicial
La preparación H15 conserva íntegro el control fiscal/MP y configuración. El SQL
puntual de mantenimiento trunca solo siete tablas de Gestión con RESTRICT; requiere
la revisión 0013 y transacción. No admite 0017 ni se repite al actualizar Fiados.
No es una revisión Alembic ni se ejecuta al arrancar. El usuario
lo aplica después de backup/ensayo/migración y antes de importar los JSON.
NGROK puede mantenerse como agente externo; el override opcional fija su misma URL
cuando el Compose lo administre. No cambian gateways ni contratos de facturación.
Ver OPERACION_RASPBERRY.md y TECNOLOGIAS_Y_CONFIGURACION.md.
