# Roadmap y condiciones de salida

## 25/12/2026 · MOST-46

Coordinar 0060 con 0059, ensayar migración y concurrencia en PostgreSQL 17
y verificar el [QR atendido](MOSTRAL_POS_API_V1.md) en Mostral con simulación.
La habilitación de cajas queda a cargo de una persona.

## 24/12/2026 · ARCA-99

Ensayar la restauración 0057 → 0058 con ambos planes, repetir el proceso y conciliar Caja y Fiados antes del piloto. Ver [guía de recuperación](MOSTRAL_POS_ACCESO.md).

## 24/12/2026 · ARCA-100 y ARCA-101

Implementadas la búsqueda de cobros sin aviso, la consulta de facturas inciertas,
las esperas y alertas fiscales y la separación de tareas. Antes de integrar,
validar la revisión 0057, la suite en PostgreSQL descartable y las pantallas.
## 24/12/2026 · ARCA-97 y ARCA-98

Probar la migración 0055, la conciliación por ID con turno abierto y la pérdida
de un puesto en PostgreSQL descartable. Verificar el arqueo congelado tras
recuperar una venta tardía. Actualizar ArcaDyS antes de aprovechar la prueba
de origen en Mostral.
## 24/12/2026 · Continuidad de Mostral

Antes del piloto, verificar `0056_pos_backups` en PostgreSQL descartable y
ensayar descarga y restauración por puesto con datos ficticios. Actualizar
ArcaDyS primero. Verificar la numeración de efectivo y fiado y el control
de Caja compartida tras recuperar una copia atrasada.

## 20/12/2026 · MOST-45 · Cobros declarados

Actualizar primero ArcaDyS y después Mostral. Desde Historial, el operador
original puede seleccionar la venta rechazada por acreditación y usar Reenviar.
Si el turno ya cerró, se mantiene la conciliación de ventas tardías.
## 20/12/2026 · MOST-52 y MOST-53

Pagos a proveedores y resumen de cierre implementados. Quedan por ejecutar
las pruebas de integración y de migración en PostgreSQL descartable.
## 20/12/2026 · MOST-49 y MOST-48 · Fiados en el puesto

Fiados admite altas, ventas y abonos diferidos de Mostral. El puesto copia la
lista completa y filtra al escribir. Pendiente de integración con la rama 0052
y de validación conjunta en PostgreSQL.

## 19/12/2026 · DYS-55 · Cuentas por persona en el chat

Vencimientos y egresos aceptan un operador activo por solicitud, con lista
opcional por canal y compatibilidad con el usuario predeterminado. La revisión
0051 agrega el estado de cuenta y la autoría de los egresos nuevos por chat.
Quedan fuera de esta corrida la configuración en Django y el despliegue.

## 18/12/2026 · Catálogo de DYS sincronizado solo

El worker repite cada 15 minutos la sincronización incremental del catálogo
(y la completa semanal). Antes la copia sólo se renovaba con «Sincronizar
catálogo» y Vencimientos podía no encontrar fichas nuevas o renombradas.
`DYS_CATALOG_SYNC_MINUTES=0` la apaga. Un fallo conserva la copia anterior.

## 2026-12-18 · Configuración de precios por proveedor, paso 3

Ficha administrativa con modo, horario, IVA, recargo y notas. La migración
0050 protege las configuraciones guardadas. Listas y pedidos usan los valores
del proveedor cuando faltan condiciones específicas. La aprobación sigue siendo
manual. Pendiente la suite Docker con PostgreSQL.

## 18/12/2026 · Proveedores, paso 2

Consulta administrativa de pedidos y cambios por proveedor. El modo se deduce
de las descargas y listas registradas. El paso 3 permite configurarlo.

## 18/12/2026 · Costos y recargos compartidos, paso 1

Lectura por presentación desde listas y pedidos con aprobación manual.
Sin migración. Pendientes la suite Docker y la verificación en navegador.

## Be Natural · lista diaria

Implementación local sobre PREC-6 con aviso y revisión manual. Pendientes la
suite Docker, la comprobación operativa con la planilla pública y la instalación del cron.

## ARCA-92 · Aviso por lote y egresos por chat

Implementación local en 0049. Pendiente la actualización coordinada con DYS y la prueba en Claude.

## Avisos de vencimientos · ARCA-88

Centro de avisos, Web Push opcional y consulta de 15 días para Mostral.
Pendientes el ensayo en PostgreSQL aislado y la recepción con la app cerrada en un celular.

## Vencimientos · ARCA-81

Aviso opcional en Mostral al agregar una ficha. Pendiente validar con PostgreSQL y en caja.

## Vencimientos · Etapa 2

Carga parcial desde pedidos guardados, cámara y resumen manual. Queda probar la cámara
en Chrome Android y Safari iPhone con HTTPS y validar la suite completa en Docker.

## 15/12/2026 · Precios de pedidos

Planilla por producto, formas de venta agrupadas, guardado de propuestas en lote
y revisión administrativa separada. Ver [Listas de proveedores](LISTAS_PROVEEDORES.md#planilla-de-un-pedido).

## Vencimientos · Etapa 1

Alta por presentación de Faltantes, revisión de abiertos, edición y cierre auditados.
El menú y los avisos agrupados incluyen abiertos a 30 y 7 días y vencidos.
Para validar la entrega quedan la suite con PostgreSQL 17 y el recorrido en celular físico.

Referencia de hitos y criterios registrados. El estado vigente y la próxima acción
se consultan en el [proyecto ARCA de Lific](http://127.0.0.1:3456/ARCA/overview).

## Cierre de interfaz y transición productiva · ARCA-PLAN-2 · 21/11/2026

- [x] ARCA-31: nombres, acciones, cabeceras, Sueldos y WhatsApp; 396 pruebas y navegador.
- [x] ARCA-32: respaldo/restore real, ensayo 0016→0020, huellas originales intactas.
- [x] ARCA-33: publicar y desplegar solo FastAPI preservando configuración/datos.
- [x] ARCA-34: verificar producción, recuperación y evidencia del commit efectivo.
- [ ] ARCA-35 (humano): revisar cinco filas con nombres repetidos, sin fusionar por inferencia.

El usuario autorizó el despliegue el 21/11. El seguimiento vigente está en Lific;
los apartados anteriores de desarrollo que exigían nueva autorización quedan
satisfechos por esta instrucción. No se repite la limpieza H15.

## Reportes y avisos · ARCA-30 · 21/11/2026

- [x] Celular nacional estricto y conversión conservadora 0019; prefijo solo en WhatsApp.
- [x] Reportes tabulares, lápiz primero, último registro arriba y eliminar dentro de editar.
- [x] WhatsApp con icono en reporte y actualización automática del mensaje.
- [x] Avisos globales flotantes, cierre manual y 2 segundos, incluso sobre modales.
- [x] 390 pruebas completas, restauración 0019 e imagen simulada aprobadas.
- [x] Navegador de escritorio/móvil con datos ficticios propios y conservación de foco/scroll.
- [ ] Aceptación y uso en teléfono real (ARCA-28); producción requiere pedido posterior.

## Ajustes de Fiados · ARCA-29

- [x] Editar productos/fecha/importe sin recargar la compra; baja lógica confirmada.
- [x] Evidencia antes/después, versiones y saldos validados en nueva 0018.
- [x] Ficha con celular, lápiz junto al nombre y detalle preparado para WhatsApp.
- [x] Saldo reorganizado, acciones sobre la tarjeta y breadcrumbs compartidos.
- [x] 380 pruebas, respaldo/restauración 0018, imagen mock y navegador escritorio/móvil.
- [ ] Probar apertura en WhatsApp y aceptación de la usuaria (ARCA-28).

## Fiados A · desarrollo del 20/11/2026

- [x] Personas con identidad estable y diario entero inmutable, migración aditiva 0017.
- [x] Compras, pagos parciales, saldar, períodos y anulaciones con concurrencia/idempotencia.
- [x] Revisión humana de registros anteriores sin modificar fuentes ni inventar pagos.
- [x] Interfaz A con estilos actuales, miles automáticos y combobox superpuesto sin tildes.
- [x] 364 pruebas, restauración, imagen de ejecución simulada y navegador escritorio/móvil.
- [x] Desarrollo local con volumen nuevo y datos ficticios; guía en [FIADOS.md](FIADOS.md).
- [ ] Aceptación de la usuaria y prueba con teclado en teléfono físico.
- [ ] Autorización posterior, respaldo real restaurado y ensayo privado antes de producción.

Implementación local sin commit/push ni despliegue en Raspberry. No repetir la
limpieza H15 para actualizar Fiados. Seguimiento: ARCA-27 y ARCA-PLAN-1.

## H21 · PWA en la LAN

- [x] Manifiesto, iconos y arranque en Facturación. Operación en línea.
- [x] Suite aislada, respaldo y restauración.
- [x] Manifiesto reconocido por Chrome y navegación móvil y de escritorio ensayada.
- [x] DNS público consultado y proxy candidato probado en red Docker interna.
- [x] Inventario efectivo de Raspberry y actualización acotada de FastAPI.
- [x] Manifiesto e iconos HTTP 200 en la LAN, con acceso web bloqueado por ngrok.
- [ ] Revisión de Cloudflare y router antes del corte HTTPS.
- [ ] DNS local, certificado público y exclusión de rutas externas.
- [ ] Instalación en teléfonos físicos y confirmación del primer ciclo de renovación.

Guía de inventario, despliegue y recuperación en [PWA y HTTPS en LAN](PWA_LAN.md).

## H20 · Acceso privado y webhook público

- [x] Inventario efectivo de Raspberry, ngrok, redes, puertos y autenticación MP.
- [x] Política exacta por método y ruta; dominio y validaciones conservados.
- [x] Acceso por LAN/Tailscale y ajuste de cookies privado autorizado.
- [x] 83 comprobaciones públicas, siete pruebas de cookies y verificación CSRF.
- [x] Respaldos y recuperación concretos, sin modificar datos comerciales.
- [x] Código desplegado incorporado al repositorio sin archivos privados.
El CI integral de cada SHA se consulta en los checks del PR.


## H18 · Lectura de Resumen y correcciones en Gestión
- [x] Signo e importe unidos y tarjetas adaptables; reportes con colores/separadores.
- [x] Administración/sesión y ARCA DYS abajo de la barra lateral, con margen.
- [x] Filtros permanentes antes de totales; proveedor incluido en listado y sumas.
- [x] Eliminar venta/egreso con confirmación, baja lógica, CSRF y control de versión.
- [x] Originales/importaciones/evidencia fiscal preservados; reenvíos y concurrencia.
- [x] 279 pruebas locales, backup/checksum/restauración y navegador real QA.
- [x] Publicación y cierre de CI.
Completado: 096e757d00936c8001445eaf5ccd93c4bf30c06a; CI 39084144898 aprobado:
279 pruebas, restauración, imagen final simulada, pip check y auditoría.
Sin migraciones nuevas ni cambios de revisiones publicadas. Sin operaciones reales.

## H17 · Transición conservadora de pagos MP históricos repetidos
- [x] Conservar 0001-0012 y baseline; documentar compatibilidad del puente explícito.
- [x] Nueva 0013: identidad separada, snapshots y evidencia, sin consolidar filas.
- [x] Bloqueo de grupos ambiguos en webhook, preview, facturación, cola y sugerencia.
- [x] Migración atómica, recibo, auditoría READ ONLY y verificaciones de integridad.
- [x] 269 pruebas locales, respaldo/restauración y copia sintética completa comprobados.
- [x] Navegador QA y guía manual con ensayo restore_check previo a producción.
- [x] Publicación y cierre de CI comprobados.
Completado: 96c0758aaca742934e63f51c0b25f7c0efc932eb; CI 39065791414 aprobado con
269 pruebas, respaldo/restauración, imagen final simulada y auditoría.
La conciliación de los 40 grupos y el ensayo del respaldo real quedan para el
usuario. No son autorización de operación por el agente ni prueba de producción.

## H16 · Equivalencia PostgreSQL en adopción legacy
- [x] Reproducir remove_constraint/add_index de la variante con UNIQUE.
- [x] Aceptar solo invoices_invoice_number_key en invoices(invoice_number), sin DDL.
- [x] Rechazar otras variantes y drift adicional sin marcar la base.
- [x] Adopción y migración a head por API/CLI; integridad fiscal con datos sintéticos.
- [x] Guías de adopción y ensayo manual actualizadas; migraciones publicadas intactas.
- [x] Suite completa: 251 pruebas, sin omitidas; backup/checksum/restauración aprobados.
- [x] Publicación en main y CI completos comprobados.
Completado: cf43e13caf079c46f72ab4a29ece46b036300c07; CI 39062048816 aprobado con
251 pruebas, backup/restauración, imagen final simulada y auditoría.
No se proporcionó el respaldo productivo en esta sesión. Los conteos del ensayo
son sintéticos; no se ejecuta producción ni se accede a Raspberry.

## H15 · Guía de despliegue manual y tecnologías
- [x] Decisión confirmada: conservar control fiscal y limpiar solo Gestión.
- [x] Comandos para inventario, respaldo, ensayo en copia, migración, limpieza e importación.
- [x] Rutas /mnt/datos/docker/arca_dys y preservación de infraestructura existente.
- [x] SQL de limpieza restringida probado con rollback y conservación fiscal/MP/configuración.
- [x] NGROK: agente externo preservado u override opcional con la misma URL explícita.
- [x] Catálogo de tecnologías, implementación, variables, redes y volúmenes.
- [x] 231 pruebas locales y backup/restore; sintaxis de comandos y Compose comprobados.
- [x] Publicación y cierre de CI.
Completado: 5c2beb4, CI 38994221748 aprobado con 231 pruebas, restauración, imagen
final en simulación y auditoría de dependencias.
El despliegue en la Raspberry y la limpieza real los ejecutará el usuario después,
manualmente. No son trabajo pendiente de ejecución por este agente.

## H14 · Carga inicial JSON y menú móvil
- [x] Icono de tres líneas solo en móvil; nombre de sección y ausencia de flecha conservados.
- [x] Respaldo y limpieza completa de datos SOLO en la DB dev local.
- [x] Tres JSON privados analizados/normalizados; originales intactos.
- [x] Script de consola con dry-run, transacción, conciliación e idempotencia.
- [x] Carga local: 107 proveedores, 1349 ventas y 1764 egresos, 57 meses conciliados.
- [x] Retirado el módulo web Importar Excel y sus scripts; exportación conservada.
- [x] Navegador móvil/escritorio, métricas y Excel descargado comprobados.
- [x] Guías actualizadas para Windows y carga manual posterior en Raspberry.
- [x] Cierre de suite final, backup/restore y publicación/CI.
Completado: cd59fb0, CI 38992592914 aprobado; 228 pruebas, restauración, imagen
final simulada, auditoría de dependencias y navegador. Sistema dev funcionando
en localhost:8001 con los históricos cargados; sin despliegue en Raspberry.

H14 reemplaza el importador de H7 y la precarga SQL de H9. Las secciones inferiores
conservan la evidencia y las decisiones de cada hito anterior, no el alcance vigente.

## H13 · Nombre de sección en el menú móvil
- [x] Sin flecha; el texto del desplegable sigue la sección activa.
- [x] Navegación móvil y teclado comprobados en navegador real.
- [x] Suite completa, documentación y publicación verificadas.
Completado: 406ab74, CI 38988173690 aprobado; 211 pruebas y navegador móvil/escritorio.

## H12 · Montos vacíos, menú móvil y marca
- [x] Montos manuales sin valores iniciales, placeholder y edición conservada.
- [x] Menú móvil desplegable, logo/nombre centrados y Administración al pie.
- [x] Pruebas aisladas, navegador y documentación.
- [x] Publicación y evidencia final de CI.
Completado: 6a03a2c, CI 38986920971 aprobado; 211 pruebas y navegador en móvil y
escritorio. Sin nuevas dependencias ni cambios de esquema.

## H11 · Acciones centradas y fecha de pago de Fiados
- [x] Controles de acciones centrados sin margen superior en tablas.
- [x] Fecha de pago automática, conservada al editar y vacía si no está pagado.
- [x] Migración sin fechas históricas inventadas, pruebas y navegador.
- [x] Documentación y publicación con evidencia.
Completado: befdcc1, CI 38980673926 aprobado; 207 pruebas, backup/restore y revisión
en navegador. La migración conserva sin fecha los pagos históricos desconocidos.

## H10 · Caja desglosada, Sueldos y Fiados
- [x] Alineación centrada de las tablas.
- [x] Efectivo/MP sugerido editable, suma validada, conservación de históricos.
- [x] Sueldos con ENUM PostgreSQL, reporte mensual, filtros y métricas por empleado.
- [x] Fiados con formulario simple, listado y marcado de pago.
- [x] Resumen/exportación, migración, pruebas, navegador, documentación y push.
Completado: 7c9840e, CI 38978324468 aprobado con 203 casos, backup/restore e imagen
final; evidencia detallada en EXECUTION_STATUS.md. No despliega la Raspberry.

## H9 · Ajustes solicitados el 16/10/2026
- [x] Formularios simples de ventas y egresos, proveedores buscables y sin cambios auditados.
- [x] Acceso local anónimo con CSRF; resto de módulos solo para admin.
- [x] Resumen por tipo de egreso y exportación Excel equivalente a la primera hoja.
- [x] Script privado de proveedores normalizados y equivalencias.
- [x] Diseño según PDF de Figma, ayudas al pulsar y logo sin recorte.
- [x] Migración, pruebas aisladas, navegador, documentación y publicación comprobada.

Trabajar en este orden. Un casillero requiere evidencia ejecutada en EXECUTION_STATUS;
no marcarlo por existir código. Se permiten commits pequeños dentro de cada hito.

## H0 · Alcance y base de trabajo
- [x] Registrar todas las decisiones de ALCANCE y reglas de AGENTS.
- [x] Documentar modelo, campos candidatos y exclusiones.
- [x] Publicar README, guías y estado reanudable.

## H1 · Entorno seguro y versionado inicial (primer entregable)
- [x] Compose dev/test/prod separados y datos locales aislados.
- [x] Simulación de MP y ARCA sin SDKs externos ni claves; pantalla para crear pagos.
- [x] Recorrido pagos -> selección -> factura simulada -> PDF verificable.
- [x] Baseline Alembic desde exportación 17.8; adopción de esquema existente validada.
- [x] Ensayo de adopción con datos ficticios, rechazo de drift y conservación de registros.
- [x] Backup lógico y restauración comprobados en entorno descartable.
- [x] Suite aislada, verificación de navegador y CI; push directo a GitHub.


## H2 · Facturación confiable y separación de casos de uso
- [x] Preparación: limpieza autorizada mediante 0002_cleanup y respuesta completa
  del SDK guardada; pruebas de conservación/rollback y restauración ejecutadas.
- [x] Completar el caso de uso y las garantías fiscales que se describen a continuación.

Requisitos F01-F03/F08. Extraer lógica de las rutas; unificar resultado y errores;
operación local atómica; solicitud persistente antes de emisión; identidad y snapshot
de solicitud; serialización por punto/tipo y exclusión del mismo pago concurrente.
Estados que distingan rechazo, autorización y resultado incierto. Consultar el
comprobante intentado antes de reemitir. PDF recuperable sin nueva factura.
Pruebas: doble envío, concurrencia, respuesta perdida, DB falla después del CAE,
rechazo y PDF fallido. Sin entorno productivo. Conservar facturado sí/no.

## H3 · Integración MP idempotente
- [x] Inbox persistente, worker local, identidad única con auditoría previa,
  historial/orden temporal, firmas y adaptadores de lectura probados con fixtures.

M01-M03. Contratos por origen basados en ejemplos anonimizados; recepción persistente,
validación por producto y respuestas HTTP correctas. Restricción de identidad externa
solo después de auditar duplicados heredados. No borrar por importe repetido.
Actualizar estados y conservar cambios; ignorar eventos viejos de manera definida.
Pruebas de reentrega/concurrencia/fallos/reinicio y refunds sin emisión automática.

## H4 · Configuración y comprobantes
- [x] Sesiones/roles/CSRF, configuración auditable, factura independiente con
  confirmación, snapshot inmutable, PDF local sin Chromium y QR leído desde PDF.

F04-F07/O04. Acceso autenticado y formularios protegidos; emisor configurable y límites
editables con validación; mantener Factura C y condición de venta fija. Factura
independiente por importe, sin vínculo obligatorio con ventas/MP. Conservar 50/50
con reparto al centavo. QR dinámico, snapshot fiscal e histórico inmutable.
Unificar generadores PDF; medir costo de Chromium y elegir la alternativa más simple
que conserve impresión y QR. Validación visual y lectura del QR en pruebas.

## H5 · UI y paginación
- [x] Listados SQL, filtros independientes, confirmación del filtro completo,
  cola fiscal persistente, mensajes y selección verificados en navegador móvil.
U01-U02/F02. Logo en navegación, formularios accesibles/mobile, mensajes claros,
POST/redirect/GET y enlaces de descarga. Filtros, totales del filtro y paginación SQL
estable independiente por listado; TODO mantiene alcance completo del filtro.
Pruebas de selección, navegación y errores desde navegador. Mantener URL heredada
reports-stadistics compatible si se corrige el nombre público.

## H6 · Gestión y proveedores
- [x] Gestión independiente, proveedores, correcciones/anulación recuperable y
  conversión monetaria auditada; suite, navegador y restauración ejecutados.
G01-G02. Ventas diarias manuales independientes; movimientos con categorías y medio,
proveedor opcional/seleccionable y altas simples. Fechas e importes validados,
correcciones trazables. Decimal/NUMERIC; migración del Float heredado con conciliación.
No introducir stock, deuda de proveedores, sueldos ni cuenta corriente.

## H7 · Importación del Excel
- [x] Vista previa/revisión/orígenes, proveedores explícitos, históricos separados,
  idempotencia y conciliación del archivo original en base efímera comprobados.
G03. Ingresos/egresos + dashboard. Preservar originales, lote/hoja/fila, clasificación,
históricos manuales y valores ambiguos. Vista previa, errores revisables, sugerencias
de proveedores sin fusiones silenciosas, lote repetido sin duplicación y totales por
mes coincidentes. No importar sueldos. No convertir blancos/errores a cero.

## H8 · Métricas y operación
- [x] Dashboard conciliado, fuentes separadas, suite x86/ARM64, imágenes de ejecución,
  consumo de ensayo, backup/restore y publicación coordinada documentados.
G04/O03. Ventas, egresos, resultado registrado, proveedores y comparación entre meses.
Separar cobros MP y facturas; sin métricas de saldos pendientes. No afirmar ganancia
neta si faltan costos. Verificar consultas contra detalle/importación.
Ensayar build/funcionamiento en ARM, consumo, backup/restore y migraciones en copia;
documentar publicación coordinada para Raspberry sin dos PostgreSQL sobre un volumen.
No automatizar despliegue, CRON ni rotación de claves.

## Listas de Cotillón Alberto · diciembre de 2026

- ARCA-73 · Conector de sesión y descarga de XLS de Casa Alberto.

- ARCA-74 · Normalización BIFF8 y partición de CSV por filas y tamaño.

- ARCA-75 · Importación transaccional, XLS original e historial por partes.

- ARCA-76 · IVA por proveedor, sugerencia a $100 y comparación con DYS.

- ARCA-77 · Sugerencias por código, nombre y empaque con exclusión reversible.

- ARCA-78 · Prueba sin base y wrapper de cron del host. Cron opcional con sesión iniciada a mano y medición de vencimientos, pendiente de validación real. Subida manual de XLS desde Listas de proveedores.


## Listas de proveedores · 15/12/2026

Implementada en el árbol local la vinculación por código de fábrica de DYS con
confirmación por página y revisión individual. La aprobación y publicación
continúan en la bandeja de precios. Ver `LISTAS_PROVEEDORES.md`.

### Listas de proveedores · pedidos y borradores (15/12/2026)

Implementado localmente el cruce de pedidos y el alta privada con reintento
por línea (0042). Activación manual en DYS y vinculación posterior separada.
Ver [guía de listas](LISTAS_PROVEEDORES.md). Sin despliegue.

## Vencimientos por chat

API privada para ambos MCP implementada. Pendientes PostgreSQL y prueba de red con Django.
Configuración en [README](../README.md#vencimientos-por-chat-opcional).


## ARCA-82 · Ofertas por vencimiento
Lectura privada de sugerencias de 1 a 15 días. DYS decide precio y vigencia con aprobación humana.


### MOST-54 · Venta diaria

El alta muestra las devoluciones en efectivo solo si hay importe y compara los cobros electrónicos de turnos cerrados por fecha comercial. Incluye ventas netas y cobros de fiados. MP sigue usando los pagos recibidos por webhook y la venta se confirma con Guardar. Pendiente la prueba con PostgreSQL.
