# Estado de ejecución

## 25/12/2026 · MOST-46

QR atendido opcional, reserva por puesto y caja, verificación por inbox y
simulación local. Revisión 0060 sobre 0058 pendiente de coordinación con 0059.
Suite completa con PostgreSQL y migración de ida y vuelta sin fallas.
Pendiente la prueba con credenciales de prueba de MP. Sin conexiones reales ni despliegue. Ver [guía](MOSTRAL_POS_API_V1.md).

## 24/12/2026 · ARCA-99

Importador por consola, ensayo por defecto y auditoría en 0058 sobre 0057. Mostral exporta por puesto con evidencia de identidad. Suite local de Mostral con 252 pruebas, 13 omitidas y sin fallos. Pendientes PostgreSQL, migraciones y ensayo integrado en Docker. Sin despliegue. Ver [guía de recuperación](MOSTRAL_POS_ACCESO.md).

## 24/12/2026 · ARCA-100 y ARCA-101

Cambios locales con `0057_background_recovery` sobre `0054_credit_daily_sale`.
Se incorporaron pruebas de búsqueda y recuperación MP, consulta sin emisión,
esperas, antigüedad, monitor, migración y puente MP. Pasaron la compilación
en memoria de Python, el análisis de plantillas y ensayos aislados con dobles
de paginación, recuperación fiscal y bloqueo de hilos. Pendientes Docker,
PostgreSQL y navegador. Sin despliegue ni llamadas a integraciones reales.
## 24/12/2026 · ARCA-97 y ARCA-98

Cambios locales con `0055_pos_recovery` sobre `0054_credit_daily_sale`.
Caja Mostral permite conciliar por ID y cerrar excepcionalmente con baja de
un puesto. El downgrade se detiene si hay datos que 0054 no representa.
Pruebas de PostgreSQL y web pendientes del supervisor. Sin despliegue.
## 24/12/2026 · MOST-57, MOST-58, MOST-60 y MOST-61

La revisión `0056_pos_backups` incorpora copias de Mostral y auditoría de descargas.
La sesión POS agrega hora del servidor, vencimiento del puesto y máxima secuencia
del turno por puesto. Mostral 0.8.0 puede ignorar los campos nuevos. Las pruebas
de API, autorización, retención y migración quedan para PostgreSQL descartable.
Sin despliegue ni ensayo con datos reales.

El puesto autenticado consulta su identidad y sube el archivo binario por
`GET` y `POST /api/mostral/pos/v1/backups`. El límite es 32 MiB por archivo.
La primera línea contiene puesto, versión de esquema, secuencias y SHA-256
del gzip. El servidor calcula además el SHA-256 del archivo completo, conserva
las diez últimas copias y la última de cada día de Buenos Aires durante 14 días.
Se incluyen en el respaldo de PostgreSQL. La descarga requiere administrador
y CSRF en **Caja Mostral → Estado de los puestos → Copias operativas**.
La auditoría conserva administrador, fecha, puesto, identificador y hash incluso
después de la rotación. Los archivos tienen datos de clientes.

## 20/12/2026 · MOST-56 · Corregir pagos y fiado en la venta del día

Los pagos a proveedores se corrigen o anulan sin límite de tiempo ni permisos,
también con el turno cerrado, sin cambiar el arqueo. La revisión
`0054_credit_daily_sale` agrega el fiado a la venta del día y vincula los abonos
con su cobro de MP. Desplegar ArcaDyS antes que Mostral. Pasó la suite completa
con PostgreSQL 17 descartable. Sin despliegue.

## 20/12/2026 · MOST-45 · Cobros declarados

Transferencia, débito y crédito admiten referencia opcional y repetida.
El snapshot guarda `declared` para las ventas nuevas. Los comandos anteriores
con `confirmed` conservan su contenido y se interpretan según el medio.
El detalle de caja identifica la declaración. Mercado Pago mantiene el control
de la operación acreditada. Sin migración de PostgreSQL. Contrato probado
localmente, integración con PostgreSQL pendiente.
## 20/12/2026 · MOST-52 y MOST-53

La revisión 0052_pos_expenses vincula los egresos con el turno y la operación
del puesto. El puente MP reconoce 0051 y la nueva cabeza. La API incorpora
altas, pagos y anulaciones con recibo, y un detalle optativo de cierre.
Gestión y Caja Mostral muestran el origen y el desglose correspondiente.

Se verificaron el contrato v1, la cabeza de Alembic y el renderizado de la
plantilla del turno con datos ficticios. Sin Docker ni PostgreSQL en esta
sesión, quedan pendientes los pytest de integración y el ensayo de migración.
No se desplegó ni se operó sobre datos reales.
## 20/12/2026 · MOST-49 y MOST-48 · Fiados en el puesto

Revisión `0053_offline_credit` sobre `0051_chat_operators`. Al integrar la otra
rama, encadenar 0053 después de 0052 y revisar las revisiones reconocidas por
el puente MP. Se verificaron el contrato v1, la generación del SQL de migración
y la sintaxis Jinja. Quedan las pruebas pytest con PostgreSQL y la revisión web.
Sin despliegue.

## 20/12/2026 · ARCA-95 · Compra de Mostral en Fiados

La ficha de Fiados y el mensaje de WhatsApp muestran los productos de cada compra
cargada desde Mostral, con cantidad o peso, precio e importe. Sin migraciones ni
cambios en Mostral. Pruebas en `tests/test_credit_purchase_detail.py`. Sin despliegue.

## 19/12/2026 · DYS-55 · Operadores de chat

Después del Bearer se valida el operador por canal. La revisión 0051 activa
las cuentas existentes y agrega una referencia opcional al creador del egreso.
El retroceso se bloquea si perdería autores o reactivaría cuentas. El puente
MP reconoce el nuevo head y conserva 0050 entre las revisiones conocidas.

En Windows con PostgreSQL 18 descartable, integraciones simuladas y sockets
de Python limitados a 127.0.0.1 pasaron las 11 pruebas de chat, incluidos
egresos, atribución, reintentos y listas independientes por canal. También
pasaron las pruebas de migración 0051, preservación del egreso histórico
y bloqueo de acceso web de cuentas inactivas. Docker rechazó el acceso
al motor. Quedan pendientes la suite completa en PostgreSQL 17 y la prueba
con el conector Django. Sin despliegue.

## 18/12/2026 · Proveedores, paso 3

Configuración administrativa por proveedor con CSRF, control de versión y
migración 0050. Se comparten los valores iniciales entre listas y pedidos.
Se conserva la aprobación manual y el circuito de publicación existente.

Compilación Python y sintaxis de los dos JS verificadas. Chrome a 1366 y 390 px
con plantillas Jinja, datos ficticios y respuestas simuladas para navegar a la
configuración y cambiar de proveedor en un pedido manual. Pendientes la suite
Docker, la migración en PostgreSQL y la prueba con el servidor real de ensayo.

## 18/12/2026 · Proveedores, paso 2

Se agregó /proveedores con pestañas, contadores por proveedor y preselección en
las altas. Se reutilizan las aprobaciones existentes. Pruebas de integración en
tests/test_suppliers_hub.py pendientes de ejecución en Docker por el supervisor.
Compilación Python y renderizado Jinja con datos ficticios correctos.
Sin verificación visual en navegador.

## 18/12/2026 · Listas y pedidos, paso 1

Se incorporó la lectura de costos aprobados y recargos vigentes por ficha
en la revisión y la carga de pedidos. Se corrigió el IVA de equivalencias
sin ajuste. Se mantienen la aprobación manual y la publicación existente.
Sin migraciones. Se agregaron casos en `test_supplier_price_review.py` y
`test_received_orders.py`. Pasaron la compilación Python, la comprobación de
sintaxis de JavaScript y el análisis de la plantilla Jinja. Quedan pendientes
la suite Docker con PostgreSQL y la verificación en navegador.

## 17/12/2026 · Be Natural

Lista diaria y cron preparados sobre 0049, sin cambios de esquema. El historial
y el filtro de revisión comparten la comparación de costos. El aviso Web Push
se intenta después de confirmar el lote y solo para administradores suscriptos.

En Windows con Python 3.14 y PostgreSQL 18.1 descartable pasaron 64 pruebas
distintas de listas, descargas, Alberto, revisión, migración, PWA y avisos.
Se usó pytest con addopts vacío para permitir sockets locales, con integraciones
mock, CSV sintético, HTTP y push simulados. Se probó el wrapper con dobles y
el enlace al filtro en Chrome a 1366×844 y 390×844 con la aplicación de prueba.
Docker no pudo conectar al motor. Quedan pendientes la suite oficial, la
planilla real, la entrega en dispositivo y la instalación en Raspberry.

## 16/12/2026 · ARCA-92

0049 agrega el aviso por lote. Sugerencias de Mostral y egresos por chat opcionales.
Docker sin acceso. En Windows con PostgreSQL 18 descartable, integraciones simuladas
y sockets limitados a loopback pasaron 89 pruebas seleccionadas de ARCA y 4 de Node.
Edge a 375 px verificó alta, edición, borrado del plazo y filtro. Se probó el cliente
DYS contra FastAPI con transporte en memoria. Sin despliegue ni prueba en Claude
o de entrega Push real. Ver [activación](../README.md#egresos-por-claude-opcional).

## 16/12/2026 · ARCA-88

Cambios locales en Avisos, campana y Web Push opcional (0048, ver [PWA](PWA_LAN.md)).
Mostral suma la consulta de 15 días con `read_expiries`. Pasaron compileall,
5 pruebas Node, 14 pruebas del contrato y pip-audit. Se descargaron wheels para
Python 3.11 amd64 y arm64. En Chrome con datos ficticios se comprobó la campana
a 320, 559, 900 y 1200 px, incluida la barra contraída, sin desborde horizontal.
Se simuló el ciclo de activación, cambio de plazo, prueba y baja en Chrome,
y el avance de etapas del worker con envío y base simulados.
Sin Docker solo se recolectaron los pytest de integración. Quedan por ejecutar
PostgreSQL, migración y envío a celular. Sin claves generadas ni despliegue.

## 15/12/2026 · ARCA-81

Consulta privada de vencimientos por ficha con permiso explícito `read_expiries`.
Sin migración. Pasaron las 14 pruebas del contrato v1. Quedan pendientes las pruebas
con PostgreSQL y la verificación integrada en caja.

## 15/12/2026 · Vencimientos, etapa 2

Rama local `claude/vencimientos-recepcion`. La revisión `0047_expiry_entries` agrega
el vínculo y las omisiones por edición del pedido. Al reemplazarlo se empieza con
renglones nuevos. El downgrade elimina el progreso y los vínculos, conserva controles
y auditoría de fechas. Sin cambios en stock, precios ni permisos.
El lector carga el UMD de @zxing/library 0.21.3 (Apache 2.0, licencia en assets)
si falta detección nativa compatible. Chrome móvil emulado con EAN-13 simulado,
permiso denegado, carga parcial, recarga y vista previa de WhatsApp sin envío.
Pendientes dispositivos físicos y suite completa en Docker.

## 15/12/2026 · Precios de pedidos

Implementación local de la planilla y migración 0046 sobre 0045. Pruebas con
PostgreSQL 17 descartable, integraciones simuladas y Chrome a 1280 y 390 px.
Se verificaron el orden de las formas, los permisos, el guardado atómico,
la migración de ida y vuelta y la aprobación separada. Sin Docker ni despliegue.

## 15/12/2026 · Vencimientos, etapa 1

Cambios locales en `claude/vencimientos`. Revisión reversible `0043_expiries` sobre
`0042_supplier_drafts`. El puente MP conserva ambas revisiones. El downgrade
elimina los controles y sus eventos. No se desplegó ni se accedió a producción.

Ruff, compileall, sintaxis JS y generación de SQL Alembic sin conexión. Simulación con
SQLite en memoria para fechas, filtros, búsqueda, permisos, CSRF, coincidencias y auditoría.
Edge móvil emulado (375 px) con datos ficticios para alta, aviso de duplicado, edición y cierre.
Avisos de 30 y 7 días y vencidos por usuario y navegador. El filtro de 15 días no genera aviso.
Pasaron las 8 pruebas de tests/test_expiries.py en PostgreSQL 18 descartable con sesión UTC,
incluidas concurrencia y migración desde 0040. En Windows se permitieron sockets de loopback.
Node comprobó la no repetición (node --test tests/expiry-alerts.cjs). Edge a 375 px con
TestClient verificó el aviso en Faltantes, la recarga, el contador y el enlace agrupado.
Docker rechazó el acceso al motor. Quedan pendientes la suite completa en PostgreSQL 17
y la prueba en celular físico.

## Registro anterior

Actualizado el 21/11/2026 (America/Buenos_Aires).

Este registro conserva la evidencia de las entregas. Para pendientes, avance y
próxima acción, consultar el [proyecto ARCA de Lific](http://127.0.0.1:3456/ARCA/overview).

## CRUD y Sueldos · desplegado en Raspberry el21/11/2026

- Código en ejecución [5f21686](https://github.com/paezagustin/arca_dys/commit/5f21686c5e83c86b7e695ee369ec940824a56858).
  [CI44923949874](https://github.com/paezagustin/arca_dys/actions/runs/44923949874)
  aprobado en AMD64 y ARM64:402 pruebas, backup, runtime y auditoría.
- Corte de esquema terminado **16:24:47 UTC /13:24:47 Buenos Aires**. Alembic0021.
  Se conservaron **9 sueldos**, con deleted_atNULL para todos; **21 Fiados
  originales,11 personas,10 movimientos y13 vínculos** actuales sin cambios.
- Respaldo del corte restaurado en copia y **29 tablas/16 secuencias** cotejadas
  antes de migrar. Después, todas las columnas anteriores son idénticas; la única
  columna nueva es salary_payments.deleted_at, todaNULL. Después de los GET solo
  web_sessions refleja navegación. No se hicieron POST comerciales productivos.
- Respaldo, SHA, imagen anterior, entorno y Compose efectivos privados en SSD:
  `/mnt/datos/docker/arca_dys/backups/deploy_crud_20261121.FIVX4s`.
- Imagen final ARM64 **arca-dys-local:crud-5f21686-assets**, misma revisión de código:
  `sha256:007f41721e5ebb8e7f57861ad0fc8d4ce430c1c2b6652593df6ebe9541ea3f64`.
  Los17 archivos publicados coinciden porSHA; se conservan dependencias/proveedores.
  El sufijo assets corrige únicamente las fechas de los dos CSS al timestamp del
  commit, para renovar sus URLs de caché. La imagen inicial había conservado mtime0.
  Se comprobó en el HTML/HTTP la nueva versión1795277971000000000 para ambos CSS.
- Solo FastAPI recreado; **20 contenedores originales preservados**. Comparación
  efectiva de Compose: únicamente imagen FastAPI; sin cambios de red, entorno,
  puertos, montajes, certificados o NGROK. No hubo resetH15 ni nueva vinculación.
- Health, Fiados, Gestión, Sueldos, Resumen, Facturación, login y manifiesto200;
  GET de edición de sueldo/registro y edición/confirmación de Fiados200, con
  Guardar/Eliminar uniforme y sin Eliminar en reportes. Cuenta y WhatsApp local200.
  HTTPS con certificado válido desde Windows/LAN200 en las siete rutas de control.
- Imagen sin reinicios. Se retiraron solo los dos PostgreSQL efímeros de ensayo;
  los respaldos permanecen. Prueba de teléfono físico/aceptación final enARCA-28.
  Evidencia operativa y recuperación:ARCA-40/41 y ARCA-PLAN-3.

## CRUD y Sueldos · preparación verificada del21/11/2026

El usuario autorizó publicar y desplegar todos los cambios pendientes de desarrollo.
ARCA-39 implementa Total fiado30px, lectura16px y tarjetas3/2/1, Guardar uniforme,
Eliminar rojo solo al editar Gestión/Sueldos y confirmación de baja lógica de sueldo.
Nueva revisión0021, sin modificar migraciones publicadas; originales preservados.
402 pruebas completas aprobadas166,47s y backup-test0021 con sueldo eliminado
restaurado. QA de navegador propio: sueldo321 y egreso123 creados y dados de baja,
sin modificar registros de la usuaria; botones iguales y sin desbordes390/320.

Raspberry inventariada: imagen52b3e17, esquema0020,9 sueldos, con importes conciliados en la evidencia privada,21 Fiados
originales,11 personas,10 movimientos y13 vínculos actuales. No se repite el plan
anterior ni se sobrescribe el trabajo humano. Respaldo privado en SSD:
`/mnt/datos/docker/arca_dys/backups/deploy_crud_20261121.FIVX4s`.
Ensayo/despliegue continúan en ARCA-40/41, plan ARCA-PLAN-3.

## Despliegue completado · Fiados A · 21/11/2026 02:15 Buenos Aires

- Código en ejecución: [52b3e17](https://github.com/paezagustin/arca_dys/commit/52b3e173407e741f1c461044f6cb9b8eb89419de).
  [CI 44869607942](https://github.com/paezagustin/arca_dys/actions/runs/44869607942)
  aprobado en AMD64 y ARM64 (suite, respaldo, runtime y auditoría).
- Imagen ARM64 `arca-dys-local:fiados-52b3e17`, revisión exacta comprobada:
  `sha256:d133dbf034db828ea51766b837989b3f8c03121c8153df68d990d5a31feca7bc`.
  42 archivos del commit cotejados por hash, pip check aprobado. Smoke sintético
  nativo: HTTP/caja/sueldos/fiados/worker/PDF simulado, sin accesos externos.
- Corte terminado **05:15:29 UTC**. Respaldo `database.at-cut.dump` y SHA en
  `/mnt/datos/docker/arca_dys/backups/deploy_credit_accounts_20261121.tkbwmM`.
  Restaurado en una copia aislada antes de migrar; **25 tablas/13 secuencias** iguales.
- Alembic **0016→0020**. Plan aplicado y repetido sin duplicación: **21 originales**,
  **8 bajas conservadas**, **8 vinculados**, **5 por revisión**, **cero pagos inventados**.
  Deuda incorporada **133.594** + anterior por revisar **70.437** = **204.031**.
  Todas las huellas originales coinciden tras la transición y antes de servir HTTP.
- Solo se recreó `fastapi_app`; **20 contenedores anteriores preservados**. Compare
  de Compose: únicamente imagen FastAPI; entorno/puertos/montajes/accesos sin cambios.
  Se conservó el checkout operativo como fuente de Compose; la versión real se
  identifica por imagen/label y manifiesto, no por el HEAD antiguo de ese checkout.
- GET internos: health, Fiados, anteriores, Gestión, Sueldos, Resumen, Facturación,
  login, manifiesto y assets, todos 200. Las ocho cuentas y sus tres vistas
  (actual/historial/WhatsApp) respondieron 200. **Sin POST comerciales**.
- HTTPS verificado desde Windows/LAN con certificado válido: health, Fiados,
  Gestión, Sueldos, Resumen, Facturación y manifiesto, todos 200. El intento desde
  la propia Raspberry a su IP LAN expiró; no se cambió la restricción de red.
- Tras esos GET, **24 tablas de negocio/control y 13 secuencias** siguen idénticas;
  solo `web_sessions` registró la actividad legítima de navegación. Servicios
  billing/MP y dependencias conservan sus hashes. Continúan **29 solicitudes
  autorizadas**, sin nuevas emisiones, reinicios de app ni operaciones MP.
- Pendientes humanos: **ARCA-35**, identidad de cinco registros anteriores visibles
  en `/fiados/anteriores`; **ARCA-28**, aceptación y teléfono físico. No se resolvieron
  homónimos por inferencia. Recuperación documentada en OPERACION_RASPBERRY.md;
  respaldos/configuración/plan privados permanecen en SSD. No hubo reset H15.

## Cierre de interfaz y ensayo productivo · 21/11/2026 · ARCA-31/32

El usuario autorizó expresamente publicación y despliegue preservando Fiados.
Nombres capitalizados por palabra (0020), referencia junto al nombre y lápiz,
celular oculto en la ficha, acciones CRUD uniformes, cabecera Gestión alineada,
lápiz primero en Sueldos y mensaje WhatsApp con emojis. Verificación visual real
en desktop y móvil: acciones en una fila, sin desborde; contraste de Eliminar corregido.

- **396 pruebas aprobadas, 156,17 s**, sin omitidas; una advertencia conocida
  Starlette/httpx. Node formato/cursor y diff-check aprobados.
- Backup-test restauró a **0020_credit_person_names**, saldo 7.500, vínculos y
  evidencia de corrección conservados.
- Raspberry real: runtime ARM64 otel-511ef85, Alembic 0016, PostgreSQL existente.
  Respaldo custom, imagen y configuración guardados privados en SSD:
  `/mnt/datos/docker/arca_dys/backups/deploy_credit_accounts_20261121.tkbwmM`.
- Restauración real aislada, sin certificados ni entorno productivo. Migración
  0016→0020 y plan aplicado dos veces: **21 originales**, **8 vinculados**,
  **5 por revisar**, **8 bajas intactas**. Deuda **133.594 + 70.437 = 204.031**.
  Iguales las huellas de **25 tablas y 13 secuencias** previas; cero pagos inventados.
- Los cinco nombres repetidos requieren respuesta humana mañana: **ARCA-35**.
  Siguen visibles en Fiados anteriores, con deuda separada; no se fusionaron.
- La revisión automática rechazó exportar datos reales a Windows. Se siguió con
  respaldos, plan y copia exclusivamente en Raspberry. También rechazó el smoke
  compartiendo servidor con la copia real: se preparó otro PostgreSQL vacío para
  sintéticos. No se transfirieron filas reales ni se ejecutó pytest sobre ellas.
- La publicación/despliegue y verificación final se registran por separado en
  **ARCA-33/34**, dentro de **ARCA-PLAN-2**. Los registros siguientes describen
  etapas anteriores y no sustituyen esta autorización.

## Reportes y celular argentino · ARCA-30 · 21/11/2026

Celular nacional de 10 dígitos en UI/servidor/DB; 549 solo al preparar WhatsApp.
0019 convierte los formatos anteriores inequívocos, incrementa versión y rechaza
cualquier formato ambiguo sin modificarlo. Backup local antes de migrar:
`artifacts/fiados-dev/before-0019.dump`. Sin cambios de datos en Raspberry.

Reportes por columnas, lápiz primero, último registrado arriba; sin horas, IDs ni
saldo por fila. Eliminar dentro de Editar; WhatsApp con icono en la cabecera del
reporte y deuda roja/saldada verde. Vista WhatsApp con acciones/destino/aviso sin
celular encima del texto; selector automático conserva documento, foco y scroll,
cancela respuestas anteriores y evita enviar el texto viejo durante la actualización.
Notificaciones globales flotantes arriba/centro, cruz y 2 segundos, también sobre
modales nativos. Ayudas y confirmaciones continúan como contenido de sus formularios.

Navegador 1366×900/390×844: caso propio ficticio #9, celular numérico, bloqueo de
espacio, avisos sobre modal/cierre/tiempo automático, orden de
carga retroactiva, eliminar desde edición, historial tabular, detalle sin celular
rojo arriba y cambios rápidos del select sin perder foco/scroll. Documento móvil
sin desborde; tabla desplazable por dentro. Sin errores de consola observados.
Capturas locales `report-columns-*.jpg` y `whatsapp-simplified.jpg` en artifacts/fiados-dev.
Sin envío ni apertura real de WhatsApp, sin dependencias, commit/push o despliegue.
Suite final **390 passed, 152,66 s**, sin omitidas y un warning conocido. Restauración
0019 con celular nacional, saldo 7.500 y evidencia de corrección aprobada. Imagen
con target production y smoke HTTP mock aprobados; sin dependencias nuevas ni ARM64.
Sintaxis JS, prueba Node de dinero/cursor y git diff --check aprobados.
Próxima acción humana: ARCA-28, aceptación y teléfono físico.

## Ajustes Fiados y navegación · ARCA-29 · 20/11/2026

Edición por lápiz de compras/pagos con importe, fecha y productos precargados;
eliminación confirmada por baja lógica. Cada cambio guarda antes/después por
trigger en credit_movement_changes inmutable. Se conservan identidad, secuencia,
tipo y hora original; comandos repetidos no duplican cambios. Se rechaza una
corrección si deja un saldo por secuencia negativo. Los saldos legados y movimientos
con anulación anterior mantienen su protección.

Celular opcional en la ficha, accesible por lápiz a la derecha del nombre. Revisión
local de WhatsApp con período actual/historial completo, fechas, importes y detalle
sin recortar. URL wa.me con destino internacional y texto codificado, partes
numeradas para mensajes largos; no API ni envío automático.

Saldo reorganizado en blanco/azul, sin borde fucsia; acciones Nuevo fiado/Crear
persona juntas sobre la tarjeta, sin título Personas. Breadcrumb común con lista,
separadores y página actual en Fiados, Gestión/Proveedores y páginas fiscales que
tenían retornos. No se modifican operaciones de caja, MP ni facturación.

- Suite completa: **380 passed, 149,91 s**, sin omitidas y un warning conocido.
  Incluye correcciones concurrentes, reenvíos/payload distinto, detalle en cuenta
  saldada, bajas, saldos, protección de evidencia, celulares y WhatsApp largo.
- Restauración 0018 aprobada: saldo 7.500, dos movimientos, una corrección
  antes/después inmutable y archivo legado sin fecha inventada. Solo bases efímeras.
- Imagen target production y smoke HTTP mock aprobados con 0018, servidor/cola/PDF
  simulados y DB efímera propia. Sin ARM64 ni cambios de dependencias.
- Desarrollo migrado tras backup local `artifacts/fiados-dev/before-0018.dump`.
  Se conservaron los datos de la instancia que ya estaba probando el usuario.
- Navegador 1366×900 y 390×844: cuenta nueva ficticia, edición de productos sin
  recargar los restantes, celular ficticio, mensaje/destino preparados, cancelar
  baja y confirmar (46.000 → 45.000), listado y breadcrumbs de Proveedores y
  Factura por importe. Sin desborde de documento en vistas móviles revisadas ni
  errores de consola observados. Capturas `artifacts/fiados-dev/*updated*.jpg`
  y `whatsapp-preview.jpg`. No se abrió ningún chat ni se envió un mensaje real.

Disponible en http://localhost:8001/fiados, solo esta PC. Pendiente ARCA-28:
aceptación de la usuaria, teléfono/teclado y apertura real de WhatsApp, sin enviar
como parte de la prueba automática. No hubo acceso/despliegue a Raspberry,
commit/push ni CI de estos cambios. Guía vigente: [FIADOS.md](FIADOS.md).

## Fiados A · desarrollo del 20/11/2026

ARCA-27 / ARCA-PLAN-1. Cuentas por persona con ID estable, compras y pagos
independientes, saldo global, saldar e historial por períodos. NUMERIC entero,
UUID/huella, bloqueo/versión y anulaciones que conservan los originales. La nueva
0017 agrega estructura sin agrupar nombres ni modificar customer_credits; la
vinculación humana conserva pendientes/pagados y fechas desconocidas. No afecta
ventas, Ganancia, Mercado Pago ni emisión fiscal.

- Suite obligatoria: **364 passed**, sin omitidas, 139,71 s; una advertencia
  conocida de Starlette/httpx. Incluye dos conexiones concurrentes, rollback,
  respuesta perdida tras commit, preservación de históricos y rechazo por SQL
  de fracciones sin redondear. Revisiones publicadas anteriores intactas.
- Perfil backup-test aprobado: dump custom, SHA-256 y restauración en 0017,
  saldo 7.500/dos movimientos/vínculo pagado sin fecha inventada, con triggers
  de inmutabilidad activos. Solo bases efímeras propias.
- Imagen local `arca-dys-fiados-runtime` construida con target production.
  Smoke HTTP aprobado en mock/red interna/DB efímera: caja, Sueldos, nuevo Fiados,
  Resumen, login/CSRF, cola, factura y PDF simulados. RSS máximo hijo 111608 KiB,
  health promedio 2,9 ms en ese ensayo. No es una medición de la Raspberry.
- Node verificó formato/cursor y sintaxis JS. Navegador real a 1366×900 y
  390×844: altas, revisión/pago parcial, saldar, nuevo período, anulación,
  historial, nombres similares, búsqueda `perez` y filtros. Popup fijo, sin
  desplazamiento del importe (0 px); sin desborde horizontal en vistas revisadas.
  Escritura/pegado con miles y rechazo de comas comprobados. Dos registros
  legados ficticios vinculados visualmente, conservando una fecha desconocida.
  Capturas locales ignoradas por Git: `artifacts/fiados-dev/`.
- Instancia disponible en `http://localhost:8001/fiados`, proyecto
  `arca-dys-fiados-dev`, volumen nuevo `arca-dys-fiados-dev_pg_dev`, integraciones
  mock, proxy solo en loopback. Cuatro cuentas de ejemplo y una quinta de QA
  saldada; no se usó el volumen de desarrollo previo. Guía: [FIADOS.md](FIADOS.md).

Pendiente en ARCA-28 la aceptación de la usuaria y el teclado de un teléfono físico. Después,
solo con nueva autorización: inventario real, respaldo restaurado, conciliación y
ensayo privado de vinculación antes de preparar producción. Sin acceso/despliegue
a Raspberry, sin ARM64, sin cambios de dependencias, sin commit/push ni CI de esta
entrega. HEAD de partida: `448ce8bcf4547e35515db6dafe76d826bd43a62a`.

## H21 · PWA desplegada en la LAN por HTTP

El manifiesto estático abre `/page/invoice` en modo standalone. Incluye iconos
192×192 y 512×512, más Apple Touch Icon de 180×180. No incorpora service worker
ni caché offline. Se conservan sesión familiar, CSRF, `no-store` en datos y PDF,
y la protección de Administración. No requiere migraciones ni dependencias nuevas.

- La suite local aislada aprobó 288 pruebas en 107,75 s, con una advertencia
  conocida de Starlette/TestClient. Backup custom, checksum y restauración
  aprobados en 0013.
- En Chrome 156 se validó el manifiesto sin errores de instalabilidad. A 390 y
  1440 px se comprobó el menú, la sesión anónima persistente, el formulario con
  confirmación simulada y el error del navegador al desconectar la red. Chrome
  recibió el PDF completo con `no-store` e inició la descarga, que el perfil
  headless canceló al guardarla. La apertura instalada queda pendiente.
- Con certificado de ensayo en Docker interno, Traefik devolvió 200 al
  hostname y origen autorizados. El hostname ajeno, el origen fuera de la red y el propio host
  reciben 404 aunque envíen cabeceras de origen manipuladas. Se comprobó el bind
  IPv4 único, la ausencia de 443 en IPv6 y el redirect por HTTPS en el laboratorio.
  El digest incluye ARM64 y su binario se ejecutó en emulación sin red.
- Configuración de Compose validada. Se ensayó la imagen derivada con los archivos
  PWA y una plantilla anterior simulada, y compiló la plantilla Jinja resultante.
- El DNS público mostró delegación en Cloudflare y NXDOMAIN para el subdominio y
  el nombre de control. Para completar HTTPS quedan la revisión de Cloudflare y
  el router, el filtro de red, DNS de Pi-hole, emisión y renovación públicas, y
  comprobaciones externas. Ver [PWA y HTTPS en LAN](PWA_LAN.md).

### Actualización en la Raspberry del 07/11/2026

Con autorización explícita se comprobó que la imagen activa carecía del manifiesto
y que el puerto 8001 devolvía 404. La actualización derivó de esa imagen y aplicó
los recursos PWA de `3ddde5a`. El candidato pasó en ARM64 aislado y la comparación
del Compose efectivo mostró un único cambio en `services.fastapi.image`. El SSD
conserva el respaldo privado de la imagen y el overlay original, junto con el
script de rollback. El primer corte restauró la imagen anterior al detectar una
conexión interrumpida durante el arranque. El segundo corte esperó la disponibilidad
de FastAPI y pasó las comprobaciones.

Se recreó únicamente `fastapi_app`. La revisión `0013_mp_identity` permaneció
igual y la cola fiscal estaba inactiva al corte. Los otros 19 contenedores
conservaron identidad, estado y hora de arranque. Desde otra PC por LAN, el puerto
8001 devolvió 200 en el manifiesto, tres iconos, Facturación, Gestión y Resumen.
Administración siguió pidiendo login. Ngrok rechazó con 403 las solicitudes GET
al manifiesto y a Facturación. La instalación en teléfonos físicos y el acceso
HTTPS local quedan pendientes de comprobación.

## Acceso privado comprobado el 25/10/2026

Se restringió el agente ngrok existente a POST sobre la ruta heredada exacta
observada en Mercado Pago. Dominio y autenticación existentes conservados;
política y credenciales reales fuera de Git. Se limitaron los enlaces de
puertos a las direcciones privadas requeridas y el inspector a loopback.

El usuario autorizó y comprobó el ajuste de cookies para HTTP privado. Este
código fuente coincide con el ajuste desplegado: dos archivos de acceso
modificados y un helper nuevo, sin cambios fiscales, de pagos o de esquema.

Evidencia: 83 comprobaciones públicas aprobadas, siete pruebas del selector de
cookies y sesiones/CSRF desde otra PC por LAN y Tailscale. Un identificador
deliberadamente inválido llega a 422 con CSRF correcto; sin CSRF devuelve 403.
Datos comerciales comparados por huellas en nueve tablas. Solo se recrearon
fastapi_app y ngrok; los otros doce contenedores conservaron su estado.

El usuario confirmó funcionamiento posterior. No se generaron notificaciones
MP válidas ni operaciones fiscales para probar. La suite integral de esta
publicación se verifica mediante el CI del PR; no se ejecuta contra producción.
Ver [acceso privado](ACCESO_PRIVADO.md). Publicar estos fuentes no actualiza
automáticamente la imagen fijada en el overlay productivo.

### Dependencias autorizadas para el repositorio

El CI del primer commit aprobó 286 pruebas, respaldo/restauración e imagen
simulada, pero detectó 38 hallazgos en Certifi 2026.7.22 y Pillow 12.3.0.
El usuario autorizó actualizar exclusivamente el repositorio a Certifi
2026.10.19 y Pillow 13.0.0. La matriz de CI valida x86_64 y ARM64 con la suite,
restauración, PDF simulado, pip check y auditoría. El resultado vigente se
consulta en los checks del SHA. No se actualiza la imagen productiva de la
Raspberry mediante este push.

## Estado vigente
H18 implementado y comprobado localmente: Resumen con importes en una línea,
separadores/colores en desglose y sueldos, tablas alternadas y totales destacados.
Administración/sesión y ARCA DYS al pie de la barra lateral con margen; en móvil,
visibles al abrir el menú. Gestión: filtros permanentes sobre los totales y filtro
por proveedor, incluidos archivados y Sin proveedor, con sumas y páginas coherentes.
Eliminar ventas/egresos desde listado o edición, confirmación con fecha/importe y
baja lógica. Conserva originales, IDs y referencias; rechaza versiones desactualizadas,
no reactiva formularios antiguos y admite una carga nueva para esa fecha.
No requiere migración ni cambia las revisiones publicadas o los registros fiscales.

### Evidencia local H18
- Suite completa en PostgreSQL descartable/red interna: 279 passed, 1 warning
  conocido de Starlette/TestClient, sin omitidas, 114.80s. Diez casos nuevos cubren
  eliminación, doble envío, CSRF, concurrencia, preservación fiscal/importación,
  efecto en métricas/Excel y filtros de proveedor/fechas/paginación/inválidos.
- Backup custom/checksum/restauración aprobados en 0013_mp_identity.
- Navegador real con datos ficticios e importes de ocho dígitos: 320, 390, 560,
  900, 901, 1494 y 1920 px sin desborde exterior ni de los importes de la muestra.
  Cancelar conserva; confirmar un egreso y una venta desde edición los retira y
  actualiza totales. Filtro conservado tras eliminar; menú móvil y pie comprobados.
  Sin errores/advertencias de consola en Resumen. Capturas locales ignoradas en Git.
- Sin acceso a Raspberry, respaldo real o producción; sin cambios de credenciales,
  archivos privados ni DB dev. No se emitieron facturas ni se consultaron proveedores.
- Guías GESTION.md y GUIA_USUARIO.md actualizadas. git diff --check aprobado;
  sin archivos privados ni migraciones modificadas. Contenedores QA/test y visor
  localhost detenidos y retirados; dev conservado.
- Publicado en main: 096e757d00936c8001445eaf5ccd93c4bf30c06a. CI completo aprobado:
  https://github.com/paezagustin/arca_dys/actions/runs/39084144898.
  Evidencia: 279 passed, 1 warning, 80.64s; backup/checksum/restauración 0013,
  imagen de ejecución simulada, pip check y auditoría sin vulnerabilidades conocidas.

### Estado H17 publicado
H17 implementado y comprobado localmente: transición conservadora de históricos MP
repetidos a 0013_mp_identity, sin modificar 0001-0012/baseline ni consolidar filas.
Los 40 grupos ambiguos quedan preservados/bloqueados, sin representante elegido.
Nueva identidad por ID externo con protecciones transaccionales, snapshots de
pagos originales y evidencia completa antes/después de futuras actualizaciones.
Puente explícito desde 0001-0003, transaccional y con auditoría de integridad;
el upgrade ordinario sigue rechazando duplicados en la revisión histórica 0004.
Procedimiento manual: MIGRACION_MP_LEGACY.md y OPERACION_RASPBERRY.md.
Suite completa 269 passed, 1 warning, sin omitidas, 111.96s; backup/restauración y
ensayo adicional del conjunto sintético completo aprobados. Navegador QA revisado.
Publicado en main: 96c0758aaca742934e63f51c0b25f7c0efc932eb. CI completo aprobado:
https://github.com/paezagustin/arca_dys/actions/runs/39065791414.
No hubo acceso a Raspberry/backup real, cambios de credenciales/archivos privados,
actualización de dev ni operaciones productivas. El ensayo real y la conciliación
manual de los 40 grupos siguen pendientes para el usuario; no hay desbloqueo automático.

### Evidencia local H17
- 17 casos nuevos de transición y un caso de reintento MP; suite anterior completa
  conservada, 269 casos finales sin omitidos. Las 40 agrupaciones sintéticas
  reproducen exactamente 88/74/74/31 y diferencias 0/1/1/5/29, con 3876/3625/181/3624
  y 175 errores preservados. No se usaron registros del respaldo real.
- Backup custom/checksum/restauración estándar aprobados en 0013. Ensayo adicional
  del conjunto sintético completo: informe/huellas/secuencias/esquema iguales tras
  restaurar, 3876 snapshots, 40 grupos bloqueados, cero identidades inconsistentes
  y dos triggers activos. Comando check-mp-identities y SQL READ ONLY de la guía
  ejecutados con resultados esperados sobre esa restauración sintética.
- Navegador real QA: aviso de 40 referencias, casillas de repetidos deshabilitadas,
  filas normales habilitadas y marcas originales visibles. Resumen advierte sus
  87 registros repetidos aprobados; sin desborde exterior de escritorio ni errores
  de consola en esa vista. Visor GET local terminado; no POST ni emisión fiscal.
- Enlaces locales válidos, git diff --check aprobado y 29 bloques shell verificados
  con sh -n sin ejecución de los comandos. Baseline y migraciones 0001-0012 intactos.
  Sin nuevas dependencias. No se repitió ARM64 ni se certificó el hardware real.
- CI del commit 96c0758 aprobado: 269 passed, 1 warning, 67.45s; backup/checksum/
  restauración en 0013, imagen final con servidor/worker en mock, pip check aprobado
  y auditoría sin vulnerabilidades conocidas al ejecutar. No se contactaron
  proveedores reales. Entornos locales QA/test detenidos y eliminados al terminar.

### Estado H16 publicado
H16 implementado y comprobado localmente: adopt-legacy acepta exclusivamente la
equivalencia PostgreSQL UNIQUE invoices_invoice_number_key sobre
invoices(invoice_number) frente al índice explícito del baseline. Normalización
solo en memoria; la restricción original, su índice y las migraciones 0001-0012
permanecen intactos. Otras diferencias siguen bloqueando la adopción.
Suite local completa: 251 passed, 1 warning, sin omitidas, 82.55s.
Backup/checksum/restauración local aprobados. Corrección publicada en main:
cf43e13caf079c46f72ab4a29ece46b036300c07. CI completo aprobado:
https://github.com/paezagustin/arca_dys/actions/runs/39062048816.
El nombre correcto comprobado es paezagustin/arca_dys; arca_dysy devuelve 404.
No se proporcionó ni restauró un backup productivo: integridad comprobada solo
con datos sintéticos equivalentes en conteo. No se accedió a Raspberry/producción,
ni se modificaron credenciales o archivos privados.

### Estado H15 publicado
H15 preparado para ejecución MANUAL posterior por el usuario: guía de despliegue
conservando control de facturación/MP y configuración, limpieza restringida de
Gestión e inventario técnico completo. No ejecutar despliegue o limpieza real desde
este chat. Publicado en main: 5c2beb4a60f1f9823ad5fe477022d1b892fd21b0.
Suite local y CI completos de 231 casos, backup/restore, imagen final simulada y
auditoría aprobados: https://github.com/paezagustin/arca_dys/actions/runs/38994221748.
Ver OPERACION_RASPBERRY.md y
TECNOLOGIAS_Y_CONFIGURACION.md.

### Estado anterior publicado
H14 implementado: carga puntual por consola de los tres JSON y retiro del módulo
Importar Excel. Icono sencillo solo en el desplegable móvil, nombre activo y sin
flecha. La DB local fue respaldada, vaciada y cargada con los datos corregidos.
Publicado en main: cd59fb0301de2adbf9ae7c740a99d31fd52e2f31.
Suite local y CI completos aprobados (228 pruebas):
https://github.com/paezagustin/arca_dys/actions/runs/38992592914.

La carga y la limpieza NO se ejecutaron en la Raspberry. Los archivos privados
no se publican con el código; copiar normalizados/ por separado al SSD según
IMPORTACION_JSON.md. La exportación Excel sigue disponible en Resumen.

### Historial anterior
H13: flecha retirada del desplegable móvil y nombre derivado del enlace activo.
Publicado en main: 406ab740acb95babb2cdcdc5df8af570963476bd.
Navegador local y suite de 211 pruebas aprobados. CI completo aprobado:
https://github.com/paezagustin/arca_dys/actions/runs/38988173690.

H12 verificado localmente: montos vacíos con placeholder, menú móvil desplegable,
marca Dulce y Salado centrada y acceso de administración al pie. Publicado en main:
6a03a2c40095add356a886872531e983f353d918. Evidencia local: 211 pruebas aprobadas,
sin omitidas. CI completo aprobado:
https://github.com/paezagustin/arca_dys/actions/runs/38986920971.

H11 implementado y verificado localmente: acciones centradas y fecha automática
de pago de Fiados. Publicado en main: befdcc104e3621e5d1324ce2280a9da919fb64f6.
CI completo aprobado: https://github.com/paezagustin/arca_dys/actions/runs/38980673926.

H10 implementado y verificado localmente: caja por efectivo/MP editable, Sueldos
con Francisco/Juan Cruz, Fiados, tablas centradas y ampliación de Resumen/Excel.
Publicado en main: 7c9840e647e6f3b43a19ba227e22e90fa7662e4b.
CI completo aprobado: https://github.com/paezagustin/arca_dys/actions/runs/38978324468.
Las secciones de hitos anteriores conservan sus resultados históricos.

H0-H8 publicados. H9 incorpora las correcciones solicitadas: gestión simple,
acceso local sin login, diseño según PDF de Figma, ayudas mediante diálogo,
exportación de Resumen y generación privada del INSERT de proveedores.
H9 completado y publicado: implementación 20c8acf y ensayo final b849534.
CI completo aprobado: https://github.com/paezagustin/arca_dys/actions/runs/38942781766.
La puesta en producción está separada y no fue ejecutada en la Raspberry.

## Evidencia H16
- Reproducción previa a la corrección: RuntimeError con remove_constraint,
  add_index sobre la variante PostgreSQL con UNIQUE, en la DB descartable.
- Consulta de catálogos verifica tabla, nombre, única columna, restricción UNIQUE
  no diferible, NULLs distintos e índice asociado único/válido/listo/inmediato del
  mismo nombre, sin INCLUDE, expresiones ni predicado. Solo entonces se sustituye
  el índice por una UniqueConstraint en los metadatos temporales de comparación.
  La comparación completa de Alembic sigue aplicándose al resto del esquema.
- Veinte casos nuevos: adopción y migración completa hasta 0012_credit_paid_date
  tanto por API como por CLI; 18 variantes incorrectas/drift adicional rechazadas.
  Una adopción repetida se rechaza; no hay DDL de corrección ni stamp manual.
- Ensayo exclusivamente sintético con 3876 cobros, 3625 facturados, 181 facturas y
  3624 vínculos. Comparación fila por fila de todas las columnas originales
  conservadas (incluidas CAE/respuestas/fechas/importes/marcas), secuencias sin
  cambios y OIDs originales de restricción/índice preservados. Duplicados siguen
  rechazados y no se inventa el vínculo faltante del cobro facturado sin relación.
- Suite obligatoria Docker local completa: 251 passed, 1 warning conocido de
  Starlette/TestClient, 82.55s; sin omitidas. Los 31 casos de migración también
  aprobaron en la ejecución dirigida previa al último control de esquema head.
- Perfil backup-test aprobado después de la suite: dump custom, checksum SHA256
  y restauración en otra DB descartable; importe ficticio 12345.67 y revisión
  0012_credit_paid_date comprobados. git diff --check sin errores.
- CI del commit cf43e13 aprobado: 251 passed, 1 warning, 62.73s; backup/checksum/
  restauración, imagen final simulada con servidor/worker, pip check y auditoría
  sin vulnerabilidades conocidas al ejecutar. No implica conexión productiva.
  Entorno local arca-dys-test eliminado al terminar; desarrollo no se modificó.
- Guías de adopción, ensayo Raspberry y testing actualizadas. Baseline, fixture
  original, migraciones históricas, dependencias e integraciones sin cambios.
  Sin cambios de interfaz; no aplica revisión visual. ARM64 no se volvió a ejecutar.
- El respaldo real no está disponible como entrada de esta tarea; los conteos
  sintéticos no certifican sus datos. El ensayo con su copia restaurada permanece
  como operación manual del usuario, sin acceder desde este chat a producción.

## Evidencia H15
- El usuario descartó el vaciado total de producción y confirmó conservar el
  control de facturación, con comandos para ejecutar él después en la Raspberry.
  No se accedió a ese equipo ni se tocó su DB, NGROK, aplicación MP o ARCA.
- OPERACION_RASPBERRY reescrita con inventario de nombres/red/montajes antes de
  operar, reutilización del proyecto y PostgreSQL existentes, backup completo y
  archivo de configuración/imagen previos, restauración en contenedor temporal
  sin red, ensayo de adopción/migración, migración real y limpieza limitada posterior.
  La guía no borra el directorio del SSD ni reinicializa el cluster.
- scripts/reset-business-data.sql: lista cerrada de siete tablas, revisión 0012
  exigida, psql --single-transaction y ON_ERROR_STOP, RESTART IDENTITY solo de
  Gestión, RESTRICT sin CASCADE. No elimina ni modifica datos fiscales/MP/emisor.
  Comprobadas conservación completa, repetición sobre ensayo, rechazo por revisión
  errónea y FK inesperada con rollback. No se ejecutó sobre dev ni producción.
- TECNOLOGIAS_Y_CONFIGURACION describe versiones fijadas, funciones/archivos,
  flujos, prioridad de variables y configuración en DB, redes/puertos/volúmenes,
  servicios opcionales y Samba. Referencias oficiales de NGROK, MP, Afip SDK,
  Docker/PostgreSQL contrastadas; sin nuevas dependencias ni migraciones.
- Override opcional docker-compose.ngrok.yml: URL actual obligatoria y upstream
  http://fastapi:8000. Config validado con perfil public y valores ficticios;
  ausencia de URL rechazada. Sin arrancar agentes ni modificar el túnel existente.
- Suite completa: 231 passed, 1 warning conocido TestClient, 63.97s; sin omitidas.
  Backup custom/checksum/restauración descartable aprobados después de la suite,
  importe ficticio 12345.67 y revisión 0012_credit_paid_date.
- Enlaces locales válidos y 24 bloques shell extraídos de la guía comprobados con
  sh -n en contenedor sin red: solo sintaxis, nunca ejecución de los comandos.
  No se afirma ensayo integral en Raspberry ni conexión fiscal/productiva real.
- No cambios de interfaz, gateways o esquema. No repetición ARM64 en este hito;
  los comandos de respaldo/ensayo reales quedan para la ventana manual del usuario.
- CI del commit publicado aprobado: 231 passed, 1 warning, 63.77s; restauración
  comprobada, pip check y auditoría sin vulnerabilidades conocidas al ejecutar.
  El entorno dev mantiene sus 107 proveedores y 3113 movimientos: no se volvió
  a limpiar ni se importaron datos de ensayo allí. Preparación H15 completada.

## Evidencia H14
- Destino comprobado antes de limpiar: arca_dys_dev, servicio postgres, usuario
  arca_dev, volumen arca-dys-dev_pg_dev; sin /mnt ni DB productiva. Web detenida.
  Dump custom previo de 73807 bytes, catálogo pg_restore --list válido:
  artifacts/dev-before-json-reset.dump, SHA256
  7B150FD5232F8EE4F640095D97DB9784E3FCA5763B95DA3AB2E820946A090AEB.
  Se vaciaron 22 tablas conservando Alembic/esquema. No se entrega un reset productivo.
- Tres adjuntos preservados byte por byte (hash contra Downloads), originales y
  normalizados bajo data/private/importacion_negocio/. Una clave de proveedor con
  diferencia de acento y 18 referencias corregidas; no se fusionaron proveedores.
  Preparación privada con hashes y totales mensuales; git check-ignore aprobado.
- Carga local confirmada: 107 proveedores, 1349 ventas y 1764 egresos (743 En Blanco,
  1021 En Negro), 57 meses. Conciliación SQL por mes/tipo y comprobación posterior
  de los 3113 movimientos uno por uno contra los JSON. Repetición already_applied;
  resto de tablas vacío antes de arrancar web. Al iniciar se recrea solo la cuenta
  admin de simulación y las sesiones de navegación; no hay pagos/facturas ficticios.
- Ventas históricas con total, cash_amount/mp_amount NULL. No se inventaron medios,
  sueldos, fiados ni facturas. Proveedores vinculados por claves y IDs reales.
- Script aislado de app.main/worker/gateways, dry-run sin escrituras, transacción y
  bloqueo PostgreSQL, rechazo de otro conjunto/período ocupado y recibo idempotente.
  Conserva proveedores existentes, rechaza ambiguos y revierte todo ante fallo.
- Eliminadas API, plantillas, lectores y scripts de importación Excel. Rutas viejas
  y /dashboard/history devuelven 404. Tablas legadas se conservan por integridad;
  recibo JSON reutiliza import_batches, sin migraciones nuevas ni cambios de dependencias.
- Edge headless/Playwright con perfil temporal: cinco secciones públicas en
  390x844, icono de tres líneas visible con nombre activo, cerrado tras navegar,
  teclado Enter, sin flecha ni desborde. En 1280x850 el icono/summary están ocultos.
  Sin errores JavaScript. Captura privada revisada: artifacts/h14-menu.png.
- Navegador: 107 proveedores paginados, ausencia de enlaces del módulo retirado,
  Resumen septiembre 2026 conciliado con JSON (ventas/tipos/ganancia y Sin desglose).
  Descarga real de Excel, reapertura y sumas exactas de las tres columnas monetarias;
  tres hojas conservadas, efectivo/MP vacíos y Sueldos sin datos inventados.
- Suite final: 228 passed, 1 warning conocido de TestClient, 64.52s; sin omitidas.
  Incluye invocación real de CLI (validar/aplicar/repetir/error) y conservación de
  referencias legadas al eliminar proveedores. Backup/restauración descartable
  aprobados después de la suite con revisión 0012_credit_paid_date e importe
  ficticio 12345.67. CI del commit funcional también aprobó los 228 casos (62.00s),
  backup/restauración, pip check e imagen final con servidor/worker en simulación.
  pip-audit: sin vulnerabilidades conocidas al ejecutar este hito. Ensayo CI:
  RSS máximo hijo 109108 KiB y health promedio 2.6ms; no mide la Raspberry física.
- Imagen Docker comprobada sin data/private ni artifacts y sin lector/API Excel
  retirados. El script JSON sí está incluido. Enlaces locales de las guías válidos;
  git diff --check aprobado. No se publican registros privados ni resultados monetarios.
- Guía IMPORTACION_JSON con Windows/Raspberry, comandos sin/con --apply, archivos
  privados fuera de imágenes/Git, transferencia al SSD, respaldo y recuperación.
  Sin ARCA/MP real, despliegue físico ni repetición ARM64 en este ajuste.

## Evidencia H13
- Suite completa: 211 passed, 1 warning conocido de TestClient, 61.72s; sin omitidas.
- Backup/restauración descartable aprobados: checksum, importe 12345.67 y revisión
  0012_credit_paid_date. El esquema no cambió en este ajuste.
- Eliminados el icono y sus estilos; el rótulo usa el enlace con aria-current,
  sin duplicar reglas de rutas ni modificar permisos o navegación de escritorio.
- Edge headless con Playwright y perfil temporal, viewport 390x844: navegación
  por las cinco secciones públicas, rótulo coincidente, cerrado tras navegar,
  apertura/cierre con Enter y ausencia de flecha/icono. Escritorio 1280x850:
  navegación visible y rótulo móvil oculto. Sin errores JavaScript ni datos alterados.
  Captura privada revisada: artifacts/h13-menu.png. Sin nuevas pruebas unitarias
  que repliquen este ajuste visual; se ejecuta la suite existente exigida por AGENTS.
- Sin cambios de esquema o dependencias, pruebas productivas ni despliegue Raspberry.
- CI del código publicado aprobó suite, backup/restauración, imagen de ejecución
  en simulación y auditoría de dependencias. Documentación y roadmap cerrados.

## Evidencia H12
- Suite completa: 211 passed, 1 warning conocido de TestClient, 61.21s. Incluye
  cierre con sólo efectivo/MP, ceros explícitos y rechazo de ambos componentes
  vacíos. Se conservaron las pruebas fiscales, acceso, migraciones, importación,
  sueldos y fechas de pago. El simulador también rechaza un importe vacío.
- Backup/restore descartable aprobado: checksum, importe 12345.67 y revisión
  0012_credit_paid_date. No hay cambios de esquema en H12.
- Navegador real Edge en modo headless con Playwright local: montos vacíos y
  placeholder, sugerencia cero vacía al cambiar fecha, cálculo de ambos lados,
  total vacío al borrar todo y valores anteriores conservados al editar.
  Móvil 390x844: menú inicialmente cerrado, abrir/cerrar y navegación a Sueldos
  vuelven al estado esperado. Al redimensionar a escritorio queda visible.
  Logo y nombre centrados (diferencia 0px), nombre debajo, Administración fuera
  del encabezado e inmediatamente antes del footer. Sin errores JavaScript;
  clientWidth=scrollWidth=390. No se guardaron ni alteraron registros de negocio.
- Capturas privadas revisadas: h12-mobile.png, h12-menu-abierto.png y
  h12-escritorio.png, dentro de artifacts/. El navegador de pruebas usa un perfil
  temporal separado. No se usó el navegador embebido de entregas anteriores.
- Sin dependencias, servicios o migraciones nuevas. ARM64 no se repitió; no se
  desplegó en Raspberry ni se operó contra ARCA o MP productivos.
- CI 38986920971 del código publicado aprobó suite, backup/restauración, imagen
  de ejecución en simulación y auditoría de dependencias. Roadmap y guías cerrados.

## Evidencia H11
- Suite completa: 207 passed, 1 warning conocido de Starlette/TestClient, 63.00s;
  sin omitidos. Prueba fecha en marcado/formulario, idempotencia incluso al día
  siguiente, edición conservando fecha, vuelta a No y nuevo pago; histórico pagado
  sin fecha conservado y migración desde 0011 sin alterar importes/estado.
- 0012_credit_paid_date agrega paid_date DATE nullable y restricción para impedir
  fecha en fiados no pagados. No modifica las migraciones 0001-0011 publicadas.
- Backup previo de desarrollo: artifacts/dev-before-h11.dump, privado e ignorado.
  Desarrollo migrado sin borrar su volumen. Backup/restore de DB descartable:
  checksum, importe 12345.67 y revisión 0012_credit_paid_date aprobados.
- Navegador anónimo en simulación: crear un fiado ficticio, marcar pagado y ver
  fecha 16/10/2026. Fiados y Sueldos tienen acciones con margen 0; diferencia entre
  centro de botones y celda menor a 0.01px horizontal, 0px vertical. Consola sin
  errores. Capturas privadas h11-acciones.png, h11-fecha-pago.png y h11-sueldos.png.
- Sin dependencias/servicios nuevos, pruebas productivas ni despliegue Raspberry.
  ARM64 no se repitió; sigue disponible la evidencia H8 para ese entorno.
- CI del commit befdcc1: suite completa, backup/restore, imagen de ejecución en
  simulación y auditoría de dependencias aprobados. Documentación y roadmap cerrados.
  En móvil, Sueldos conserva margen 0 y acciones centradas; ancho y scrollWidth
  de 375px en viewport 390x844, sin desborde exterior.

## Evidencia H10
- Suite completa: 203 passed, 1 warning conocido de Starlette/TestClient, 60.94s,
  sin pruebas omitidas. Incluye migración desde 0010 con total conservado y
  efectivo/MP NULL, comparación ORM/Alembic y ENUM nativos; suite fiscal/MP intacta.
  Tras ajustar el error ante un total manipulado, los 58 casos de caja/gestión/
  exportación/métricas afectados volvieron a aprobar (17.73s). CI del código final
  aprobó 203 casos en 54.23s, backup/restore, imagen runtime y auditoría sin
  vulnerabilidades conocidas. No se omitieron pruebas.
- Caja: sugerencia local limitada a aprobados sin facturar de la fecha, límites
  de día, edición manual, suma exclusivamente en servidor, negativos/precisión/
  desborde rechazados y cierre guardado independiente de la facturación posterior.
- Sueldos: acceso anónimo/CSRF, mes actual, empleado/fechas/paginación, valores ENUM,
  doble envío y ediciones obsoletas; Ganancia resta sueldos una sola vez incluso
  con un período sin ventas. Totales por Francisco y Juan Cruz en Resumen.
- Fiados: todos los no pagados sin límite de fecha por defecto; nombre, monto,
  observación, fecha y pagó. Doble envío, marcado repetido, versiones y texto
  escapado comprobados. No crea ventas ni egresos ni altera Ganancia.
- Resumen diario/rango que cruza años y Excel de tres hojas reabierto y conciliado;
  primera hoja conserva seis columnas. Históricos sin desglose no se distribuyen.
- Backup previo de desarrollo: artifacts/dev-before-h10.dump (privado e ignorado).
  Migración local aplicada sin borrar el volumen. Backup/restore descartable aprobó
  checksum, importe 12345.67 y revisión 0011_sales_payroll_credits.
- Imagen final amd64: pip check aprobado; HTTP real en mock con caja, sueldos,
  fiados, Resumen anónimo, login/CSRF, confirmación, worker, factura simulada y PDF.
  DB temporal propia eliminada; RSS máximo hijo 112588 KiB y health promedio 3.0ms
  en este equipo, sin certificar rendimiento físico de Raspberry.
- Navegador anónimo: crear/editar caja 21000.10+10000.20=31000.30; sueldos de ambos
  empleados por 8000.07, filtro por empleado/fechas y Ganancia diaria 23000.23.
  Crear Fiado y marcar pagado, ayuda de Ganancia, navegación de cinco secciones.
  Las tres tablas fiscales tienen cabeceras/celdas centradas; consola sin errores.
  Móvil 390x844: Fiados y Resumen con clientWidth=scrollWidth=375, sin desborde.
  Capturas privadas h10-resumen.png, h10-sueldos.png, h10-fiados.png, h10-movil.png
  y h10-tablas.png en artifacts/. No se descargó por navegador el Excel en H10:
  se verificó su contenido con pruebas automatizadas; H9 conserva su prueba visual.
- Sin nuevas dependencias ni servicios. ARM64 no se repitió para este cambio de
  aplicación; se conserva la evidencia H8, sin afirmar otra prueba ARM aquí.
  No hubo acceso a servicios productivos ni despliegue o backup de la Raspberry.

## Evidencia H9
- Suite completa de 182 casos: 182 passed, 1 warning, 49.69s, sin omitidos.
  El warning conocido de Starlette/TestClient no afecta la ejecución y no se oculta.
  Los módulos afectados aprobaron de nuevo después del último ajuste de ayudas.
- Primer CI de 20c8acf: suite 182 passed en 46.09s y backup/restauración aprobados.
  El ensayo runtime detectó una aserción desactualizada del título anterior; se
  corrigió y amplió para recorrer las tres secciones sin login. Imagen final amd64
  ensayada localmente: acceso anónimo, admin, CSRF, confirmación, worker, factura
  simulada, PDF y Resumen aprobados; pip check aprobado. CI de b849534 completó con
  éxito suite, respaldo/restauración, imagen final y auditoría de dependencias.
- Migración 0010_simple_business probada desde cero/esquema original y desde 0009
  con egresos existentes: importes conservados, tipos inequívocos migrados, egresos
  sin tipo preservados y rechazo atómico si hay otros ingresos. Historiales de cambios
  de gestión/configuración eliminados; solicitudes y snapshots fiscales conservados.
- Backup/restore descartable: checksum y valor 12345.67, revisión 0010_simple_business.
  Antes de actualizar dev se guardó un dump local privado dev-before-h9.dump.
- Original Excel montado read-only: 9 meses, 493 registros, 30 revisiones, conciliación
  exacta y reimportación sin duplicados. Originales/históricos intactos, sueldos excluidos.
  Su hash permaneció intacto; la base privada efímera se eliminó después del ensayo.
- INSERT privado: 53 proveedores normalizados, 292 referencias conservadas en CSV.
  Ejecutado dos veces en DB efímera: 53 proveedores, ningún movimiento. No se cargó
  en producción ni se publicaron nombres, Excel, SQL o equivalencias privadas.
- Navegador local sin login: crear/editar venta con fecha/total, guardar egresos de
  ambos tipos, búsqueda y selección de proveedor, resumen, diálogo de ayuda y descarga.
  Archivo descargado reabierto y conciliado; render de seis columnas revisado, sin
  fórmulas ejecutables ni importes como texto. Encabezado azul y texto oscuro legible.
- Admin muestra ocho secciones en mock; al salir vuelve el menú de tres secciones.
  El historial de solicitudes sigue accesible sin login; otro navegador no puede
  confirmar una vista previa ajena. CSRF y doble confirmación fiscal cubiertos por tests.
- Móvil 390x844: ancho de documento 375px y scrollWidth 375px, sin desborde exterior.
  Logo completo, barra lateral en escritorio y navegación compacta en móvil.
  Capturas privadas: artifacts/h9-resumen.png, h9-movil.png y h9-export.png.
- Sin cambios de dependencias ni infraestructura. ARM no se volvió a ejecutar en
  esta entrega; H8 conserva su evidencia ARM. No se certifican operaciones productivas.

No quedan tareas funcionales pendientes de H9. La adopción productiva es una
operación separada con respaldo y ensayo en copia; no fue ejecutada en esta sesión.
El SQL privado se entrega con su CSV; no está en GitHub. Usarlo sobre suppliers ya
creado por las migraciones. Los nombres dudosos se mantuvieron separados.

## Entregas publicadas
| Hito | Commit de código | Evidencia |
| --- | --- | --- |
| H0/H1 | bc5ef9c2c33d06ff5f1e8bfa7334c0ac90377fa6 | Entorno aislado, baseline/adopción, 50 pruebas, backup/restore y navegador. CI 38810887827 success. |
| Preparación H2 | ddb345b803fff2910605ce796b2fbb4f63f5c750 | Limpieza autorizada 0002 y respuesta fiscal completa. CI 38814927347 success. |
| H2 | d7eb9a8253024cd008b13dd6840faab28494c0f5 | 76 pruebas; concurrencia, pérdida de respuesta/CAE/commit, recuperación y PDF sin reemisión. CI 38817262006 success. |
| H3 | 8bc2a3f8200c68354d95046cd7ff5b0b7ffedd19 | 94 pruebas; inbox, firmas, identidad, estados, reintentos y contratos MP. CI 38818564439 success. |
| H4 | e3228d77c75633ed4de40c4869bdcdb9964f4ff3 | 112 pruebas; acceso/roles/CSRF, ajustes/snapshot, factura independiente y QR leído desde PDF. CI 38820685646 success. |
| H5 | 89dc110c087495520e86c700eb4561526c53454c | 132 pruebas; paginación/filtros/TODO, confirmación estable y cola fuera de HTTP. CI 38823737655 success. |
| H6 | e6dde32fa171c2fab645ec88926d81053c0d7c67 | 150 pruebas; gestión/proveedores, auditoría y Float→NUMERIC conciliado. CI 38824494125 success. |
| H7 | 8d0e384555a1b85771c92874516fac5dfa11a87b | 161 pruebas + ampliación dirigida de 13 casos; Excel trazable y conflicto/XML. CI 38844309749 success. |
| H8 | 4febc14ecc7a397b018e7b36bbf9b72a64922ca6 | Métricas/operación/dependencias. CI 38846641742 success, incluidos suite, backup, imagen runtime y auditoría. |
| H9 | 20c8acf5bea4241ce7af666f6f26a393e34d9e5a + b849534533910812d907b091c21f61556acf8718 | Gestión simple, diseño, acceso local, exportación y SQL privado de proveedores. CI 38942781766 success; 182 pruebas y navegador. |
| H10 | 7c9840e647e6f3b43a19ba227e22e90fa7662e4b | Caja efectivo/MP, Sueldos, Fiados, Resumen/Excel y tablas centradas. CI 38978324468 success; 203 pruebas, backup/restore, imagen final y navegador. |
| H11 | befdcc104e3621e5d1324ce2280a9da919fb64f6 | Acciones centradas y fecha de pago automática de Fiados. CI 38980673926 success; 207 pruebas, restauración, imagen final y navegador. |
| H12 | 6a03a2c40095add356a886872531e983f353d918 | Montos sin ceros iniciales, menú móvil desplegable, marca centrada y Administración al pie. CI 38986920971 success; 211 pruebas, backup/restauración y navegador real. |
| H14 | cd59fb0301de2adbf9ae7c740a99d31fd52e2f31 | Carga JSON privada por consola, 107 proveedores/3113 movimientos conciliados en dev, retiro del módulo Excel e icono móvil. CI 38992592914 success; 228 pruebas, backup/restauración, imagen final y navegador. |
| H15 | 5c2beb4a60f1f9823ad5fe477022d1b892fd21b0 | Guía de despliegue y tecnologías, SQL manual de limpieza limitada conservando control fiscal y override NGROK opcional. CI 38994221748 success; 231 pruebas, backup/restauración, imagen final y auditoría. No ejecutado en Raspberry. |
| H16 | cf43e13caf079c46f72ab4a29ece46b036300c07 | Equivalencia UNIQUE específica de adopción legacy, sin editar restricciones ni migraciones históricas. CI 39062048816 success; 251 pruebas, backup/restauración, imagen final y auditoría. Integridad fiscal solo con datos sintéticos; sin backup productivo disponible. |
| H17 | 96c0758aaca742934e63f51c0b25f7c0efc932eb | Puente explícito de duplicados MP, identidad operativa y snapshots sin consolidar históricos; bloqueo fiscal y conservación de respuestas por intento. CI 39065791414 success; 269 pruebas, backup/restauración, imagen final y auditoría. Restauración sintética completa y navegador local comprobados; ensayo real y conciliación pendientes. |

## Evidencia vigente de H8
- Suite x86/Windows: 173 passed, 1 warning, 48.15s; cero pruebas omitidas. Se amplió
  después la protección de precisión fiscal para límites administrativos elevados;
  los 40 casos de métricas/operación/seguridad afectados aprobaron tras ese ajuste,
  y CI aprobó la suite completa de 174 casos del commit H8.
- Auditoría pip-audit 2.10.1: sin vulnerabilidades conocidas en requirements.txt.
  Resolución instalada con pip check aprobado. Sin pymysql/SDK MP innecesarios;
  SQLAlchemy sigue en 2.0 y PostgreSQL sigue en 17.8.
- Backup custom, catálogo, SHA256 y restauración con importe 12345.67/revisión
  0009_reports aprobados tanto en x86 como en ARM64. Ejecutar después de migrar y
  sin otra suite sobre la misma DB; una recreación de tmpfs elimina su esquema.
- Original Excel montado read-only, verificado otra vez con dependencias nuevas:
  9 meses, 493 registros, 30 revisiones; totales mensuales numéricos exactos,
  reimportación idempotente, originales/históricos íntegros, sueldos excluidos y
  hash del archivo intacto. DB privada efímera eliminada, sin datos reales en Git/dev.
- Imagen de ejecución ARM64 construida: 379878247 bytes. Su servidor real en mock
  completó login/CSRF, confirmación, worker, factura independiente, PDF y dashboard.
  RSS máximo hijo 169400 KiB; 10 health promediaron 20.3 ms bajo emulación/QEMU.
- Imagen de ejecución amd64: 343873208 bytes; mismo recorrido aprobado, RSS máximo
  hijo 110708 KiB y health promedio 3.0 ms. Sin reload en ambos ensayos. Son muestras
  locales, no mediciones del hardware Raspberry. No se iniciaron servicios productivos.
- Suite ARM64 completa: 173 passed, 1 warning, 624.66s; cero pruebas omitidas.
  El límite de un proceso de inspección se amplió de 15s a 60s por emulación y se
  volvió a ejecutar la suite entera, con resultado aprobado.
  Después, los 11 casos del módulo de métricas/operación pasaron también en ARM64,
  incluida la nueva protección fiscal de precisión (174 casos distintos cubiertos).
- Navegador: venta/egreso/proveedor, importación ficticia y revisión con motivo,
  históricos separados y filtro mensual/tabla/gráfico. Documento móvil 375px de
  ancho sin desbordamiento exterior en viewport 390x844. Consola sin errores.
  CSS/JS se versionan para renovar la caché al actualizar; colores/estructura verificados.
- PDF simulado revisado: una página, logo, C, Efectivo, 50/50 exacto y SIN VALIDEZ
  FISCAL. No se emitió ninguna factura real ni se consultó el QR en ARCA.

Capturas/resultados ignorados en artifacts/: h2-facturacion.jpg,
h4-factura-independiente.jpg, h5-todo-filtro.jpg, h5-seleccion-movil.jpg,
h6-gestion.jpg, h7-historicos.jpg, h8-grafico.jpg, h8-movil.jpg y
comprobante-simulado.pdf. H3 se verificó por navegador/DB; no se afirma captura de H3.

## Alcance H0-H8 y publicación posterior (ampliado por H9/H10 arriba)
Factura C, Efectivo y reparto 50/50; cobros completos sí/no, factura independiente,
ventas manuales reales separadas, proveedores simples, Excel sin sueldos y métricas
sin saldos pendientes. No se agregaron stock, cuenta corriente, salarios ni SPA.
Los originales SQL/Excel se conservan; solo se retiran las estructuras autorizadas.

Ningún push despliega la Raspberry. No se accedió al dispositivo ni se hizo su backup
real en el SSD; se dejó el comando manual validado. Montajes/locale/configuración
efectivos, ensayo del respaldo real y ejemplos anonimizados de la cuenta MP se
verifican antes de publicar allí, según OPERACION_RASPBERRY.md y MERCADO_PAGO.md.
Los contratos MP actuales están basados en documentación oficial/fixtures, sin
certificar que todos los medios de la cuenta notifiquen igual. No se certificó
homologación ni conectividad productiva ARCA/MP. CRON y rotación de claves quedan
para el usuario. La sesión no ejecuta esas operaciones como parte de las pruebas.

## Actualización de interfaz y proveedores del 14/11/2026

[Commit 07ffd06](https://github.com/paezagustin/arca_dys/commit/07ffd06f3282680477586029af35142030956ec5)
en `main`. ARCA-5 adoptó Resumen como referencia de las tarjetas de Gestión.
ARCA-15 a ARCA-20 cubren fechas en iOS, ficha y listado de proveedores,
confirmación de eliminación, tarjetas de Facturación y validación.
[Seguimiento en Lific](http://127.0.0.1:3456/ARCA/overview).

- Pasaron 312 pruebas en Docker, el perfil `backup-test` y las pruebas de imagen
  y restauración en amd64 y ARM64. Se verificaron persistencia tras reinicio y
  recorridos en WebKit y Chromium a 320, 375, 390, 768 y 1440 px. La prueba de
  iPhone 13 usó el perfil de Playwright a 390 px. Queda pendiente el teléfono físico.
- La auditoría de [GitHub Actions](https://github.com/paezagustin/arca_dys/actions/runs/43610543087)
  detectó `opentelemetry-api` 1.45.1, ya presente en la imagen anterior. La corrección
  publicada es 1.45.2. Se comprobó que el despliegue carece de un proveedor de
  trazas configurado y que la extracción afectada requiere trazas activas. La
  actualización de dependencias quedó pendiente, fuera de esta entrega.
  [CVE-2026-126360](https://github.com/open-telemetry/opentelemetry-python/security/advisories/GHSA-mf5v-w3w3-f6cg).
- [ARCA-21](http://127.0.0.1:3456/ARCA/issues/ARCA-21) se desplegó a las 12:39
  de Buenos Aires. Se verificó el SHA-256 del dump `database.at-cut.dump`, su
  restauración aislada y el arranque de ambas imágenes con
  `0015_supplier_bank_details`. Coincidieron 38 huellas de tablas y secuencias
  antes y después de migrar. Los campos nuevos quedaron en NULL para los 107
  proveedores previos. Respaldo, imagen previa, configuración y evidencias en
  `/mnt/datos/docker/arca_dys/backups/deploy_proveedores_07ffd06_eXrSPR`.
- Se recreó únicamente `fastapi_app`. Los otros 21 contenedores conservaron su
  identidad, estado y hora de inicio. Respondieron health por HTTP y HTTPS, Sueldos,
  Facturación, Resumen, Gestión y Proveedores. Se creó, editó y retiró una ficha
  ficticia temporal en producción. La comprobación fiscal y de MP fue de lectura.

## Encabezados y filtros de reportes del 14/11/2026

- El [commit 4886882](https://github.com/paezagustin/arca_dys/commit/48868829444df53b087e5eb0e109b9dd50a3dcbd)
  incorpora los encabezados de reportes y la actualización parcial de los GET
  existentes. En Resumen se retira el período debajo de los filtros. ARCA-8 y
  ARCA-9 se reutilizaron. ARCA-22, ARCA-23 y ARCA-24 registran estilo, pruebas y
  despliegue respectivamente. [Lific](http://127.0.0.1:3456/ARCA/overview).
- Pasaron 312 pruebas Docker y el perfil `backup-test`. Se probaron nueve rutas
  en Chromium y WebKit, con perfiles de Pixel 7 e iPhone 13 y vista de escritorio.
  Con FastAPI y PostgreSQL simulados se compararon las filas de Fiados con su GET
  normal y se descargó el Excel del rango seleccionado. Se verificaron Enter y
  Buscar, foco, desplazamiento, totales, paginación independiente, Atrás y
  Adelante, errores, consultas sucesivas y envío GET con JavaScript deshabilitado.
  [GitHub Actions](https://github.com/paezagustin/arca_dys/actions/runs/43646915306).
- Desplegado a las 19:13 de Buenos Aires con Alembic `0015_supplier_bank_details`.
  En el SSD quedó el respaldo `database.at-cut.dump`, con SHA-256 y restauración
  aislada verificados, junto con la imagen previa y la configuración en
  `/mnt/datos/docker/arca_dys/backups/deploy_reportes_4886882_2UlC6P`.
  Arrancaron ambas imágenes sobre la copia. Después de recrear FastAPI coincidieron
  39 huellas de tablas y secuencias. Los otros 21 contenedores conservaron su
  identidad, estado y hora de inicio. Producción se verificó mediante GET por HTTPS
  en Fiados, Resumen, Facturación, Gestión, Sueldos y Proveedores.

## Fiados e interfaz del 15/11/2026

- El [commit 9bd9929](https://github.com/paezagustin/arca_dys/commit/9bd99293a4bae436aa750ff09e6084dd361a2bb7)
  agrega la baja lógica de Fiados con confirmación. El aviso indica que marcar
  un fiado como pagado lo conserva en el historial. La baja excluye el registro y
  su importe de los listados y totales. Las pantallas de uso diario incorporan
  mayor contraste, encabezados neutros y una barra lateral colapsable en escritorio.
  [BookStack · Empezar aquí](http://raspberrypi5:6875/books/arca-dys/page/empezar-aqui) ·
  [Lific · ARCA-25](http://127.0.0.1:3456/#/ARCA/issues/ARCA-25).
- Pasaron 315 pruebas en Docker, la restauración con datos ficticios y el ensayo de
  la imagen de ejecución en simulación. En Chromium y WebKit con iPhone 13 emulado
  se comprobó el flujo de baja. En escritorio también se verificaron el menú
  colapsable, los filtros, los totales y la exportación a Excel. La suite, la
  restauración y la imagen pasaron en AMD64 y ARM64. La auditoría de ese commit
  detectó `CVE-2026-126360` en `opentelemetry-api` 1.45.1.
  [GitHub Actions](https://github.com/paezagustin/arca_dys/actions/runs/43772890590).
- A las 20:27 de Buenos Aires se recreó FastAPI con la imagen ARM64
  `arca-dys-local:fiados-9bd9929`. Alembic avanzó de `0015_supplier_bank_details`
  a `0016_credit_deletion`. Se ensayaron la migración y su reversión en una copia
  aislada. Coincidieron 38 huellas de los datos originales y las secuencias.
  La verificación de solo lectura por HTTPS cubrió Facturación, Gestión, Resumen,
  Sueldos y Fiados, incluido el aviso de eliminación.
- El respaldo del corte se tomó con Alembic en `0015_supplier_bank_details`.
  Se comprobó su SHA-256 y se restauró en PostgreSQL aislado en la Raspberry.

  ```text
  /mnt/datos/docker/arca_dys/backups/deploy_fiados_9bd9929_KN0AoX/database.at-cut.dump
  ```

## Corrección de OpenTelemetry del 15/11/2026

- El [commit 511ef85](https://github.com/paezagustin/arca_dys/commit/511ef85cc441ccabd3a8c40ed6bfc222b18cb8e1)
  fija `opentelemetry-api` 1.45.2 en `requirements.in` y `requirements.txt`.
  [Aviso CVE-2026-126360](https://github.com/open-telemetry/opentelemetry-python/security/advisories/GHSA-mf5v-w3w3-f6cg) ·
  [Lific · ARCA-26](http://127.0.0.1:3456/#/ARCA/issues/ARCA-26).
- Pasaron 315 pruebas en Docker, la restauración con datos ficticios, `pip check`
  y el ensayo de la imagen de ejecución. `pip-audit` terminó sin hallazgos en
  local y la auditoría de GitHub Actions pasó en AMD64 y ARM64 antes del despliegue.
  [GitHub Actions](https://github.com/paezagustin/arca_dys/actions/runs/43777538077).
- A las 21:05 de Buenos Aires se recreó FastAPI con la imagen ARM64
  `arca-dys-local:otel-511ef85`, construida con las versiones auditadas, incluidas
  `certifi` 2026.10.19 y `Pillow` 13.0.0. Se comprobó la versión instalada de
  OpenTelemetry, `pip check`, Alembic `0016_credit_deletion` y la respuesta por
  HTTPS de health, Facturación, Resumen y Fiados.
- El respaldo del corte contiene Alembic `0016_credit_deletion`. Pasó SHA-256 y
  se restauró en PostgreSQL aislado en la Raspberry. Coincidieron 39 huellas de
  tablas y secuencias entre producción y la copia.

  ```text
  /mnt/datos/docker/arca_dys/backups/deploy_otel_511ef85_qHsrL6/database.at-cut.dump
  ```

Cada directorio de respaldo contiene `database.at-cut.sha256`, la imagen anterior
`fastapi.before.tar` y la configuración efectiva del despliegue.
[BookStack · Operación y acceso](http://raspberrypi5:6875/books/arca-dys/page/operacion-y-acceso).

### ARCA-73 · Conector de sesión y descarga de XLS de Casa Alberto.

13 pruebas sintéticas aprobadas en Python 3.14 y PostgreSQL 18.1 descartable en Windows. Docker no encontró el motor. Sin conexión al portal real.

### ARCA-74 · Normalización BIFF8 y partición de CSV por filas y tamaño.

11 pruebas de libros sintéticos aprobadas en Windows, incluido el recorrido por parse_price_list. pip check aprobado y pip-audit sin hallazgos en requirements.txt. Sin archivos reales.

### ARCA-75 · Importación transaccional, XLS original e historial por partes.

22 pruebas aprobadas en PostgreSQL 18.1 descartable, con conector simulado y comunicaciones Python limitadas a loopback para asyncio en Windows. Migración 0038 desde 0037. Cron sólo propuesto.

### ARCA-76 · IVA por proveedor, sugerencia a $100 y comparación con DYS.

21 pruebas aprobadas de precios y equivalencias. Chrome 158 con backend de prueba y DYS simulado a 1366×900 y 390×844. Equivalencia, bandeja, lápiz y previsualización sin desborde del documento ni errores JavaScript. $4.614,73 con IVA de 21%, factor 1 y recargo de 40% da $7.900. La comparación sin conexión requiere volver a verificar la ficha para aprobar.

### ARCA-77 · Sugerencias por código, nombre y empaque con exclusión reversible.

Se aprobaron 77 pruebas seleccionadas de Alberto, listas, revisión, catálogo, concurrencia y migraciones en Windows, Python 3.14 y PostgreSQL 18.1 descartable. Una advertencia conocida de Starlette/httpx. Se usaron libros y servicios simulados. Se verificó Chrome 158 en 1366×900 y 390×844, incluida la exclusión y reactivación, la selección y la previsualización. Se confirmó el ejemplo de Moldatte con factores 1 y 12. Se eligió un mínimo orientativo de 75/100 para el nombre.

Alembic check, pip check y pip-audit aprobados. Se comprobó la disponibilidad de la rueda de RapidFuzz para CPython 3.11 Linux ARM64. Sin motor Docker en esta sesión, quedan pendientes ambas suites Docker y la ejecución en ARM64. No se contactaron Casa Alberto ni DYS reales.

### ARCA-78 · Preparación del cron de Alberto

Prueba explícita sin configuración del backend y wrapper del host documentados
en `LISTAS_PROVEEDORES.md`. En Windows se aprobaron 18 pruebas de conector y
probe sin DATABASE_URL y 11 de normalización con configuración ficticia,
sin conexión a PostgreSQL (`pytest --noconftest` con sockets deshabilitados).
Git Bash aprobó `bash -n` y se verificaron argumentos, bloqueo, permisos y
código de salida con stat, flock y Docker simulados. Sin ShellCheck ni suite
Docker. Pendientes el cotejo autorizado del portal, los horarios y la prueba
en Raspberry. No se instaló el cron.

### Casa Alberto · subida manual del XLS

El portal exige reCAPTCHA. Cron en pausa. La web y el comando comparten
registro de evidencia y partes. Se conserva la identificación por nombre
exacto normalizado cuando falta el ID. En Chrome local con datos ficticios
se verificó la selección del proveedor, la subida de Precios, la apertura
del intento y la navegación al segundo lote. Sin acceso real ni Docker.
Python 3.14 y PostgreSQL 18.1 descartable con integraciones simuladas. Pasaron 49 pruebas de importación, XLS, CSV y conector.

### ARCA-78 · Reutilización de sesión manual

El cron opcional usa cookies por stdin, valida «Mi cuenta» y conserva las
renovaciones incluso ante fallos posteriores del XLS. La ventana de publicación
incluye los siete días anteriores. El mantenimiento evita la base. El wrapper
serializa las ejecuciones y registra los vencimientos sin valores de cookies.
Activación y reversión en LISTAS_PROVEEDORES.md.

En Windows pasaron 50 pruebas de test_import_casa_alberto, test_alberto_session,
test_casa_alberto y test_alberto_xls con PostgreSQL 18 descartable, migraciones
hasta head e integraciones simuladas. También pasaron 42 de ellas sin red ni
base. Git Bash aprobó test_casa_alberto_cron.sh con Docker, flock y stat
simulados. Pendientes Docker, permisos y bloqueo Linux, portal y medición de
la renovación efectiva. No se instaló el cron.


## Vincular en lote · 15/12/2026

Cambios locales sin publicación. La revisión 0041 incorpora el código de fábrica
nullable con índice no único. La selección se revalida contra la copia de DYS
y pasa por `approve_cost`. La bandeja de precios conserva la aprobación separada.

Con Python local, PostgreSQL 18 descartable e integraciones simuladas pasaron
30 casos de `test_supplier_prices.py` y `test_restock_catalog_http.py` mediante
un entorno temporal con una base por prueba. Incluyen 130 pares, reenvío,
cambio entre vista y envío, rollback y cero publicaciones. También pasaron dos
casos del puente MP (0039 y 0040). Chrome a 360 y 1366 px, con datos ficticios,
permitió comprobar la selección, cambio de factor, guardado y acceso a la bandeja.
Pendientes las suites Docker. No se accedió a producción.

## Pedidos y borradores DYS · 15/12/2026

Implementación local sin publicar ni desplegar. El detalle permite cruzar JSON
o tabla con la lista y guardar intenciones antes de enviar altas privadas.
0042_supplier_drafts sigue a 0041 y el puente MP admite ambas revisiones.
La ficha requiere activación en DYS, sincronización y confirmación del vínculo.
Orden de despliegue y configuración en [Listas](LISTAS_PROVEEDORES.md).

Python 3.14 y PostgreSQL 18 descartable en Windows, ENV=test y modo mock.
Pasaron 78 casos seleccionados de pedidos, listas, revisión de precios, catálogo
HTTP y transición MP, incluido el reintento sobre 0041. Alembic sin diferencias.
Chrome local a 375 y 1366 px con datos ficticios y transporte de prueba.
En DYS, 388 de 408 pruebas pasaron, 16 omitidas y 4 fallos de archivos en
Windows (bloqueos, enlaces simbólicos y separadores de ruta). Pendientes las
suites Docker y la comprobación del proxy en contenedores.

## 15/12/2026 · Vencimientos por chat

API opcional en `claude/vencimientos-chat`, sin migración ni despliegue. Cuatro casos
locales con SQLite y bloqueos PostgreSQL simulados. Pendiente suite Docker con PostgreSQL.


## ARCA-82
Lectura agregada sin migración. Pruebas de acceso y fechas escritas, pendientes en PostgreSQL.


### MOST-54 · Venta diaria

El alta muestra las devoluciones en efectivo solo si hay importe y compara los cobros electrónicos de turnos cerrados por fecha comercial. Incluye ventas netas y cobros de fiados. MP sigue usando los pagos recibidos por webhook y la venta se confirma con Guardar. Pendiente la prueba con PostgreSQL.

## ARCA-94 · Puntos de miles en el efectivo de la venta diaria (20/12/2026)

El campo agrupa los miles mientras se escribe con el componente de Fiados (`credit-money.js`, ahora cargado desde `base.html`). El servidor acepta `1.000` como mil pesos y rechaza puntos ambiguos (`1.00`, `1.000,50`). Mercado Pago, egresos y sueldos siguen con campos numéricos. Suite Docker sobre `main` 06680fd: 768 pruebas. Chrome a 1366 y 375 px con datos ficticios: escribir, borrar, pegar, guardar y editar. Sin migración ni despliegue.
