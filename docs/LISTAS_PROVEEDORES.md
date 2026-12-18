# Listas de proveedores

## Página por proveedor

Con una cuenta administradora, entrá en **Proveedores** y elegí un proveedor
activo con listas o pedidos. El contador de pedidos cuenta cada pedido una vez,
aunque tenga varias propuestas sin aprobar.

Si hay cambios pendientes se abre **Cambios de precio**. Se toma la última carga
no rechazada y se muestran enlaces por lote si la descarga tiene varias partes.
Las candidatas sin vincular son filas pendientes sin equivalencia a la fecha de lista.
La aprobación sigue siendo manual. En **Pedidos** podés abrir la planilla o cargar
lo recibido con el proveedor ya seleccionado.

Una aprobación en la planilla de un pedido con ficha cuenta como último costo
aprobado para la misma presentación y unidad. También se recuerda el recargo.
Si la lista siguiente trae el mismo costo a centavos, la fila queda fuera de
**Cambios de costo pendientes**.

En **Configurar** elegí **Automática**, **Subida manual** o **Solo pedidos**.
Podés escribir el horario y agregar notas. El modo y el horario son informativos.
No programan descargas ni aprueban precios. Hasta que guardes la configuración,
**Actualiza** se deduce de las descargas y listas registradas.

El IVA se propone al crear equivalencias y al cargar pedidos sin equivalencia.
Si el precio ya incluye IVA, elegí **IVA incluido en el precio** para evitar
sumarlo dos veces. Sin configuración, Alberto suma 21 % y Be Natural queda sin
ajuste. Los pedidos de Be Natural ya no suman 21 % por defecto.

El recargo se usa cuando falta un valor recordado. Dejá el campo vacío para
usar 40 % o escribí 0 para trabajar sin recargo. Guardar la configuración
conserva los pedidos, equivalencias y precios anteriores. Si otra persona guardó
antes, volvé a abrir la ficha y revisá sus cambios.

La migración `0050_supplier_price_settings` crea la tabla vacía. La reversión a
0049 se bloquea si hay configuraciones guardadas.

## Subir una lista

Ingresá con una cuenta administradora y abrí **Listas de proveedores → Subir lista**. Buscá un proveedor activo, indicá la fecha de la lista, elegí el archivo
y pulsá **Guardar**. Podés registrar su origen, por ejemplo el correo del que
provino. Guardar valida y registra el lote para revisión.

La pantalla del lote muestra la fecha de carga, la cuenta, el archivo, la huella
SHA-256, los totales y el resultado de cada fila. **Solo observaciones** muestra
las filas con errores, duplicados o conflictos. Desde el mismo detalle se puede
descargar el original. El historial conserva las listas anteriores y sigue
mostrando las de proveedores archivados.

## Be Natural · planilla de Google

El comando `python -m scripts.import_be_natural` descarga la planilla pública
sin sesión. Solo se ejecuta por invocación explícita. Acepta hasta cinco
redirecciones HTTPS entre subdominios de google.com y googleusercontent.com.
Aplica 3 segundos de conexión, 5 de lectura y 20 en total. El límite es 2 MiB.

1. Definí `SUPPLIER_CSV_USER_ID` con el ID de una cuenta administradora.
   Sin `BE_NATURAL_SUPPLIER_ID` se busca un único proveedor activo con nombre
   normalizado Be Natural. Si indicás un ID, configurá el mismo en la web y el
   cron, especialmente si el proveedor cambió de nombre. Para cambiar la URL
   publicada, configurá `BE_NATURAL_SHEET_URL` en el contenedor.
2. El wrapper permite sobrescribir los dos ID mediante
   `/home/pi/.secrets/be-natural.env`, archivo opcional regular de modo 600,
   con una asignación numérica por línea. Sin archivo usa el entorno del
   contenedor `fastapi_app`. No se interpreta código de shell.
3. Para programar la descarga, verificá que el servidor use hora de Buenos
   Aires y agregá la línea de `deploy/cron/be-natural.crontab` al crontab de
   pi. Corre todos los días a las 04:00. El wrapper usa flock y registra el
   resultado en `~/logs/be-natural.log`.
4. Revisá **Listas de proveedores → Descargas**. El lote guarda el CSV PREC-6
   convertido. El SHA-256 de ese CSV identifica repeticiones y enlaza al lote
   anterior aunque cambien los encabezados. Si cambia el contenido con la misma
   fecha de vigencia, se usa el día de Buenos Aires y se anotan ambas fechas.
   Siguen vigentes los límites para aprobar dos veces en la misma fecha.

La planilla requiere cinco columnas, fecha «Vigente al dd/mm/aaaa» y al menos
200 filas con precios válidos. Se lee el texto de B y el precio de E. Se
reconocen presentaciones por cantidad, unidad o envase con multiplicador.
Un producto con precio propio conserva su nombre sin sufijo. Los códigos BN
dependen del nombre y la presentación. Un cambio de nombre puede exigir una
equivalencia nueva. Revisá los conflictos antes de aprobar.

Aunque el encabezado diga sin IVA, el precio coincide con lo abonado en los
cuatro remitos X verificados por el negocio. Se propone **Sin ajuste de IVA**.
Se puede modificar en cada equivalencia y conservar el recargo por presentación.

**Revisar precios** muestra los cambios pendientes del lote más reciente con
equivalencia vigente. Compara el costo efectivo con el último aprobado o con
una lista anterior comparable. Excluye las filas ya decididas e ignoradas.
Con Web Push configurado se intenta un aviso por dispositivo administrador
suscripto al guardar cada lote nuevo con cambios. Puede llegar a las 04:00.
No consume el aviso diario de vencimientos. Una falla de entrega no revierte
el lote ni genera reenvíos al repetir el archivo. El indicador sigue disponible.
La publicación en Dulce y Salado requiere revisión y confirmación manual.

## Formato de la muestra PREC-6

CSV plano de tres columnas, con este encabezado y orden en la primera línea.

```csv
Codigo Barra;Descripcion;Precio
0000123;Guirnalda de prueba;1.100,00
000B12;Caja de prueba x12;12.000,00
```

- UTF-8 con o sin BOM, o Windows-1252, detectados en ese orden. Las comillas
  de CSV permiten incluir un punto y coma o salto de línea en la descripción.
- Los códigos son texto y conservan ceros y letras. `Precio` se conserva como
  costo de lista positivo en ARS por presentación de compra, con coma y dos
  decimales. El separador de miles con punto es opcional. Se admiten hasta 16
  dígitos enteros y se usa `Decimal` al leer.
- El límite es 2 MiB por archivo y 10.000 filas de datos. Los archivos vacíos o
  que superan el límite de bytes se rechazan antes de guardar el lote. Un CSV
  recibido con encabezado distinto, estructura ilegible o exceso de filas queda
  como lote rechazado con el original y el motivo.
- Un archivo idéntico vuelve a abrir el lote guardado para ese proveedor, aun
  con otro nombre o fecha. Los mismos bytes se pueden cargar para otro proveedor.
- Para códigos con descripción y costo iguales, la primera fila válida queda
  como candidata y las siguientes quedan como repetidas. En un conflicto de
  valores, todas las filas afectadas requieren revisión. Una fila candidata
  todavía espera vinculación con una presentación y revisión comercial.

El perfil corresponde a la [muestra sintética de PREC-6][muestra]. El cotejo con
la exportación real sigue en [PREC-8][cotejo]. Las fechas identifican las listas.
Cargar una lista anterior u omitir un código no modifica fichas, costos
aprobados ni precios de venta en Dulce y Salado.

## Descarga programada

**Listas de proveedores** muestra el último intento y el último éxito por
proveedor. **Descargas** abre el historial y enlaza el lote cuando se guardó
un archivo. El aviso identifica una sesión vencida, un cambio de formato,
un error de conexión o un problema de configuración. Un archivo repetido
figura sin novedades y lleva al lote existente. Los errores conservan el
último éxito. El importador conserva los CSV rechazados que cumplen el límite
de bytes y traen fecha de lista. Sigue disponible **Subir lista**.

Para los XLS de [Casa Alberto][acceso] seguí la sección de subida manual al final de esta guía.
El comando genérico de CSV directo se mantiene para proveedores compatibles.

El comando ejecuta un GET sin seguir redirecciones y acepta una respuesta
`200` con CSV plano y encabezado `X-List-Date: AAAA-MM-DD`. La fecha debe
corresponder al archivo de origen. Una respuesta `204` cuenta como consulta
correcta sin novedades. El límite es de 2 MiB, 3 segundos de conexión, 5 de
lectura y 20 para la descarga completa. PostgreSQL evita ejecuciones
simultáneas para el mismo proveedor. El lote y el resultado se confirman
juntos. Cada fila candidata queda pendiente de revisión.

Después del cotejo y de migrar a `0037_supplier_price_download`, completar en
la configuración privada del backend `SUPPLIER_CSV_URL` con la URL HTTPS,
`SUPPLIER_CSV_SUPPLIER_ID` con el ID del proveedor activo y
`SUPPLIER_CSV_USER_ID` con el de la cuenta administradora que figura en el
lote. Si el acceso directo admite una cookie de sesión, guardarla sólo en
`SUPPLIER_CSV_COOKIE`. Dejar la URL vacía deshabilita las descargas.

El comando se puede programar desde el cron del equipo que corre ARCA DYS.
Este ejemplo usa las 07:15 de la zona horaria del host. Ajustá el horario y
la ruta absoluta al Compose según la actualización del proveedor. Ejecutá el
comando dentro del contenedor existente con su configuración privada.

```cron
15 7 * * * cd /mnt/datos/docker/arca_dys && /usr/bin/docker compose --env-file .env.prod -f docker-compose.prod.yml exec -T fastapi python -m scripts.download_supplier_price_csv
```

El comando devuelve código 1 si hay un error para revisión. Los mensajes en
la salida omiten la URL, la cookie y el contenido de la respuesta. La tarea
usa sólo este proveedor y permanece separada del arranque web y del worker
de facturación.

## Equivalencia y costo efectivo

Desde una fila candidata, abrí **Revisar equivalencia**. Las coincidencias por
código de barras o nombre sirven para revisar. Elegí la ficha por su ID de
presentación de Dulce y Salado, aunque haya una sola sugerencia. La ficha debe
estar activa y tener una unidad de venta sincronizada. Si una ficha anterior
todavía no muestra la unidad, actualizá la copia desde **Faltantes → Productos →
Conciliar catálogo completo**. Los conflictos o importes inválidos deben
resolverse en un nuevo CSV.

Ingresá cuántas bases de venta contiene un empaque de compra. Por ejemplo, para
una caja de 12 a $12.000, ingresá 12 si la ficha vende por unidad. El costo
efectivo antes de los ajustes es $1.000 por unidad. Para 2,5 kg de un producto
que se vende por 100 gr, ingresá 25.

- **Descuento adicional** aplica un porcentaje al importe de mercadería de la
  lista. Cuando la lista ya refleja el descuento, dejá el campo vacío.
- **IVA** indica si está fuera del precio o incluido, y si es recuperable. Con
  IVA fuera del precio se agrega solo la parte que integra el costo. Con IVA
  incluido se retira solo cuando es recuperable. Si el importe de lista ya es
  el que corresponde usar íntegro para mercadería, elegí **Sin ajuste de IVA**.
- **Flete adicional final** es el importe ya prorrateado por empaque, con los
  impuestos de flete que correspondan incluidos. Si la lista ya contiene el
  cargo o el documento muestra un subtotal arrastrado, dejá el campo vacío.

El sistema divide la mercadería ajustada más el flete por el factor de
conversión. Conserva precisión decimal para los cálculos y muestra centavos
redondeados a mitad hacia arriba. En la muestra, sobre $1.000 netos con 10% de
descuento y $150 de flete, el costo es $1.050 si el IVA de 21% es recuperable
y $1.239 si integra el costo.

**Guardar** reutiliza o agrega el vínculo con el proveedor en Faltantes y
registra la equivalencia del código desde la fecha de la lista. Las listas
posteriores del mismo proveedor reutilizan la equivalencia si la descripción
coincide. Si cambia la descripción o unidad, revisá el empaque y confirmá el
factor. Si cambia el empaque pero el proveedor mantuvo la descripción, abrí la
fila y registrá el factor en la nueva lista. Cada cambio confirmado requiere
una fecha posterior a la última equivalencia del código. Las listas
anteriores siguen mostrando su costo de lista y el costo efectivo histórico
cuando tienen una equivalencia aplicable.

Podés asociar varios proveedores a una misma presentación. **Elegir este
proveedor en Faltantes** cambia la preferencia de esa ficha de forma explícita.
Guardar una equivalencia por sí solo conserva la preferencia existente.
Quitar el vínculo desde Faltantes deja el costo histórico visible y la fila
pendiente de revisión.

## Recargo y precio sugerido

La misma fila muestra el cálculo con el costo efectivo de la presentación. Si
hay un único proveedor activo, usa ese costo. Si hay varios, seleccioná
explícitamente uno en Faltantes. La fila muestra cuál se usa y sólo calcula
con ese proveedor.

Sin configuración ni historial, el recargo es 40% sobre costo. Equivale a un
margen bruto de 28,57% sobre venta. Se sugiere el siguiente múltiplo de $100
hacia arriba, conservando el precio si ya es múltiplo. Por ejemplo, $4.614,73
más 21% de IVA por una unidad da $5.583,82 visibles. Aplicar 40% sin recortar
la precisión intermedia y redondear al final da $7.900.

Sin configuración, para Alberto se preselecciona IVA adicional del 21% que integra el costo.
Se usa el ID configurado y, si falta, el nombre exacto Cotillón Alberto
normalizado. Cada equivalencia permite cambiar el tratamiento y la alícuota.
Las condiciones guardadas tienen prioridad. **Costo + IVA** muestra la
mercadería con descuento e IVA computable antes de flete y conversión.

**Usar solo esta vez** recalcula la vista con el porcentaje ingresado.
**Guardar** confirma un cambio de recargo para esa presentación, incluso si
después se elige otro proveedor. Con un 60% guardado, $1.000 de costo sugiere
$1.600 y una lista posterior de $1.100 da $1.760 antes de redondear y $1.800 después.
El botón para volver al predeterminado muestra el recargo del proveedor, por
ejemplo **Volver al 50 %**. Cada cambio rige desde la fecha de la lista usada, conserva el valor anterior, la cuenta administradora, la hora de
aprobación y un enlace a la fila de origen. Una lista anterior a la última
vigencia conserva su recargo histórico y no puede reemplazar la decisión
posterior. Estos controles calculan precios sugeridos.

## Revisar y confirmar precios

El historial muestra cuántas candidatas quedan para revisar. Entrá al lote y
abrí **Revisar precios**. Podés filtrar por código, descripción y estado. En
**Ausentes de la lista** se ven los códigos de la lista anterior que faltan en
ésta. La variación se calcula sobre el costo efectivo, comparando con el último
costo aprobado o, cuando todavía no hay uno, con una referencia comparable de
una lista anterior. Si indicás un umbral de revisión, la pantalla marca las
variaciones absolutas que lo superan.

La revisión también toma el costo de un pedido aprobado con ficha si la unidad
coincide y el pedido es más reciente que la referencia anterior. Usa la fecha
del pedido hasta el día de la lista inclusive y muestra el número, si existe.
El costo del pedido es el costo con IVA dividido por la cantidad que sale del
bulto. El de la lista conserva sus condiciones, incluido el flete. El filtro
**Cambios de costo pendientes** compara ambos a centavos cuando la referencia
es un pedido. Aprobar un pedido no bloquea la revisión de una lista del mismo día.

El recargo sugerido por presentación se toma del último pedido aprobado con
ficha o del último recargo recordado en una lista. A igual fecha de vigencia
prevalece la aprobación más reciente. Si no hay antecedentes, se usa
el recargo del proveedor o 40 % si quedó vacío.

Abrí una fila con el lápiz o marcá varias y pulsá **Revisar selección**.
**Seleccionar página** abarca sólo las filas visibles por el filtro y la
paginación. La bandeja consulta el precio minorista vigente de cada ficha
vinculada en el canal privado de precios de DYS. **Diferencia** compara
el sugerido con ese valor. Si es cero o falta se muestra un guion.
Al editar se puede cambiar el recargo, el múltiplo o la dirección. El
precio manual prevalece sobre el redondeo. Si DYS no responde, ingresá el
precio vigente en pesos enteros para comparar. Volvé a previsualizar con
conexión para verificar el precio y la revisión antes de confirmar.

Las filas con problemas pueden descartarse con motivo. Para aprobar una
candidata sin vínculo, primero revisá la equivalencia. Al previsualizar se
pueden cotejar el precio vigente consultado en DYS, el sugerido antes del
redondeo, el final y las variaciones. **Confirmar decisiones** vuelve a
consultar el precio y la revisión de cada ficha aprobada. Si cambió una ficha,
equivalencia o recargo desde la revisión, volvé a previsualizar la selección.

Las decisiones quedan en el historial del lote con cuenta, fecha, equivalencia
y origen. Una aprobación conserva el costo efectivo, el precio esperado en DYS
y el nuevo precio. **Recordar recargo al aprobar** aplica sólo a la presentación
que se confirma con esa opción. Guardar la selección y encolar el envío de las
filas aprobadas ocurre en una misma transacción.

## Envío a DYS

Cada fila muestra si está aprobada, pendiente de conciliación, aplicada, en
conflicto o con error. **Ver publicaciones** muestra los UUID de lote y
operación, la cuenta que aprobó, precios y la revisión de catálogo confirmada.
El precio del comprobante corresponde a ese momento. DYS sigue siendo la fuente
del precio vigente.

Si la respuesta se pierde o falla, al reintentar se consulta primero el
comprobante por UUID. Cuando DYS no encuentra el comprobante, el worker puede
enviar el mismo lote con idénticos valores e identificadores. La espera de
reintento crece de 30 segundos a 15 minutos. Los resultados de un comprobante
conciliado se conservan y el lote sale de la cola.

Para una aprobación anterior sin revisión, o una fila que DYS devolvió con
conflicto o error, abrí **Ver publicaciones** y elegí **Revisar y volver a
aprobar**. Verificá el precio vigente y confirmá el nuevo valor. El historial
conserva la decisión original y el nuevo lote lleva UUID nuevos. Si ya se
aprobó un costo posterior para la misma ficha, revisá esa lista.

El backend usa `DYS_ARCA_CATALOG_URL` en la red privada del catálogo y
`DYS_ARCA_PRICE_TOKEN` con alcance exclusivo `prices`. Configurá la credencial
mediante el mecanismo de secretos del backend. La lectura del catálogo
continúa usando `DYS_ARCA_CATALOG_TOKEN`. El canal de precios requiere DYS-36
con su migración y proxy privado. Conservar el identificador de emisor en DYS
al rotar la credencial para poder consultar los comprobantes anteriores.

## Datos y operación

La revisión Alembic `0031_supplier_price_csv` agrega las tablas de lotes, filas
y originales. Los bytes del original se guardan en PostgreSQL junto con el lote
y sus filas en una única transacción. El respaldo lógico habitual de ARCA DYS
incluye estas tablas. Restringí el acceso a las copias igual que a la base de
datos. Las rutas de carga, historial, detalle y descarga requieren sesión
administradora. Guardar requiere además el token CSRF de la sesión.

La revisión `0032_supplier_cost_revisions` agrega la unidad estructurada a la
copia local del catálogo y registra las equivalencias por proveedor, código y
fecha de vigencia. Cada revisión conserva la fila fuente, la ficha DYS, su base
de venta, las condiciones y el usuario que confirmó. La migración conserva las
listas, originales y asociaciones existentes. Su reversión exige que el
historial de equivalencias esté vacío.

La revisión `0033_supplier_markup` agrega el historial de recargos sin
reescribir equivalencias, fichas, lotes ni originales. Su reversión exige
que el historial nuevo esté vacío.

La revisión `0034_supplier_price_review` agrega las decisiones por fila con un
UUID por decisión. Su reversión requiere que la tabla nueva esté vacía. La
revisión y la aprobación requieren la sesión administradora existente y los
formularios de decisión usan su token CSRF.

La revisión `0035_supplier_price_publish` agrega el historial de lotes y
operaciones de publicación. La migración conserva todas las decisiones
anteriores y espera una nueva aprobación para encolar sus precios. Revertir
esta revisión exige que el historial de publicaciones esté vacío.

[muestra]: https://lific.dulceysalado.ar/PREC/pages/28
[cotejo]: https://lific.dulceysalado.ar/PREC/issues/PREC-8
[acceso]: https://www.cotilloncasaalberto.com.ar/pedido/login.php

## Casa Alberto · subida manual del XLS

El [portal][acceso] exige reCAPTCHA v3 con respaldo v2. El ingreso lo hace
la dueña. La importación nocturna con login queda descartada.

1. Descargá **CambiosPrecios** a diario y **Precios** una vez por semana.
   También podés subir **Bultos**. Conservá el XLS original, sin convertirlo.
2. En **Listas de proveedores → Subir lista**, elegí **Cotillón Alberto**.
   Si el entorno web define CASA_ALBERTO_SUPPLIER_ID, debe coincidir con el
   proveedor activo elegido. Sin ese ID se exige el nombre exacto normalizado
   Cotillón Alberto. La hoja identifica el tipo de lista.
3. Elegí el .xls de hasta 6 MiB y pulsá **Guardar**. Se usa la fecha de
   Nombre_DDMMAAAA_n.xls, en su defecto la del título (dd/mm/aaaa) y por
   último la del formulario. El origen queda como «subida manual Casa Alberto».
4. Revisá el lote. Si hay varias partes se abre el intento en **Descargas**,
   con enlaces a cada lote. La subida no aprueba ni publica precios.

La revisión `0038_supplier_xls` incorpora los libros originales por SHA-256 y las partes CSV de cada intento. El historial privado **Descargas** permite bajar el XLS y abrir cada lote, incluso si ya existía por SHA-256. El intento conserva la fecha del XLS aunque un CSV repetido conserve su primera fecha de carga. Los informes de Cambios y los CSV fraccionados quedan fuera del cálculo de ausentes, tanto al consultar la lista como al buscar una referencia anterior.

### Formatos de Alberto

`xlrd==2.0.2` lee el formato binario BIFF8 que openpyxl no admite. `xlwt` se usa sólo en desarrollo para generar libros ficticios en memoria. La conversión busca los títulos en la hoja correspondiente, omite separadores y secciones y rechaza estructuras inesperadas. Conserva los códigos de texto y el precio sin IVA por empaque. En Cambios conserva la última fecha por código, elimina repeticiones idénticas y separa los valores contradictorios. Las variantes viajan en la misma parte para que queden como conflictos en Observaciones. Cada parte lleva encabezado y respeta ambos límites del CSV.

### Cron opcional con sesión guardada

El ingreso y reCAPTCHA siempre los hace una persona. Para activar o renovar,
pausá las tres entradas y esperá el fin del proceso en `~/logs/casa-alberto.log`.
Iniciá sesión a mano, verificá «Mi cuenta» en Descargas y exportá únicamente
la lista `cookies` de Playwright storageState (JSON UTF-8, máximo 128 KiB,
campos name, value, domain, path, expires y httpOnly). Usá solo cookies de
www.cotilloncasaalberto.com.ar y cotilloncasaalberto.com.ar.

1. Guardá el JSON por un canal privado en `/home/pi/.secrets/casa-alberto-sesion.json`.
   En la misma carpeta creá `casa-alberto.env` con `SUPPLIER_CSV_USER_ID` de un
   administrador y, opcionalmente, `CASA_ALBERTO_SUPPLIER_ID` (una línea
   `NOMBRE=número` por ID). Sin ID de proveedor se exige un único Cotillón Alberto
   activo por nombre normalizado. Carpeta 700, archivos regulares 600 de pi,
   sin enlaces, usuario ni contraseña del portal. Nunca subirlos a Git.
2. Con la imagen actualizada, Bash, flock y Python 3.9+ en el host, probá
   `bash /mnt/datos/docker/arca_dys/deploy/cron/casa-alberto.sh mantener`.
   El wrapper pasa la sesión por stdin a `fastapi_app` y guarda el JSON de stdout
   por reemplazo atómico incluso si falla el XLS tras validar. No ejecutes el
   comando interno con stdout en pantalla. Si vence, conserva el archivo y pide
   otro ingreso manual. Compará los vencimientos Unix de clients y relogin_token
   entre visitas en el log. Un valor -1 indica que no se informó vencimiento.
3. Tras un código 0, incorporá las líneas de `deploy/cron/casa-alberto.crontab`
   con `crontab -e` de pi, conservando las demás tareas. Verificá ruta y hora
   de Buenos Aires. Cambios diario 02:15, Precios domingo 03:15 y mantenimiento
   cada dos horas al minuto 45. Mantener solo visita descarga.php, sin base.
   Las importaciones registran el intento en **Descargas**, buscan la última
   publicación del tipo entre hoy y siete días atrás inclusive y reutilizan
   duplicados por SHA-256. La aprobación sigue siendo manual.

Para desactivar o volver atrás, quitá las tres líneas, esperá el fin del proceso
y retomá la subida manual del XLS. Podés cerrar la sesión desde el portal y
retirar el JSON del host. No hay cambios de esquema ni que borrar lotes.

### Sugerencias y códigos ignorados

Desde **Revisar equivalencia** se busca el código de Alberto tal como llegó
y, para 12 dígitos, la variante con verificador EAN-13. Para 14 dígitos se
prueba además la base de los dígitos 2 a 13 con verificador recalculado.
El contrato de lectura usa `DYS_ARCA_CATALOG_URL`, `DYS_ARCA_CATALOG_TOKEN`
y el filtro `barcode`. Sólo se ofrecen fichas activas presentes en la copia
local. Si el filtro no está disponible se identifica la coincidencia local.
Un verificador calculado por sí solo no acredita identidad.

RapidFuzz compara la descripción sin código final con nombre y marca de la
copia mediante `token_set_ratio`. Se muestran hasta tres coincidencias desde
75/100. Es un umbral orientativo. La presentación y el factor se eligen a
mano. Por ejemplo, para vender por unidad, verificá si corresponde 1 para
la unidad y 12 para el bulto de 12 envases de 500 g. El precio cargado sigue
siendo por empaque. Un texto ambiguo como «20 x 50» no sugiere cantidad.

**Ignorar este código** lo quita de las candidatas pendientes de este proveedor
en las listas existentes y futuras. Se conserva en **Todas**, con la opción
**Volver a incluir este código** dentro de la equivalencia. Esto no borra
filas, vínculos ni aprobaciones. La revisión `0039_supplier_ignored_codes`
guarda la preferencia con cuenta, fecha y fila de referencia. Las reversiones
de 0039 y 0038 se bloquean si se perderían preferencias o evidencia de descarga.


## Vincular en lote por código de fábrica

Para habilitar el cruce, actualizá la API privada de DYS y aplicá en ARCA
`python -m alembic upgrade head` (0041 o posterior). Con la conexión privada habitual
configurada, ejecutá una vez en el entorno de ARCA
`python -m app.manage sync-restock-catalog --full`. Así se recuperan también
las fichas sin cambios recientes. Después alcanza la sincronización habitual.
Una API anterior que omite el campo conserva la última copia. Un valor nulo o
vacío explícito borra el código local. El cruce usa la última copia sincronizada.

En el detalle de la lista, abrí **Vincular en lote**. El código debe coincidir
exactamente con el de fábrica de DYS, incluidos ceros y mayúsculas. No se
transforman códigos de barras ni se sube otro archivo.

- **Listos para confirmar** muestra hasta 50 filas por página. Verificá que
  correspondan al proveedor. El mismo código puede existir en distintos orígenes.
  Si se vende el pack cotizado (por ejemplo, manga x10u en pack), el factor es 1.
  Para venta por unidad se propone 10 y la fila queda sin marcar. Podés editar
  cada divisor y seleccionar todos los visibles, incluidas las filas sin marcar.
  Costo e IVA corresponden al empaque. El precio sugerido por base de venta usa
  el IVA del proveedor y el recargo recordado o, si falta, el predeterminado
  del proveedor. El precio se redondea hacia arriba a $100.
- **Ya vinculados** conserva equivalencias vigentes utilizables.
- **Para revisar uno por uno** muestra el motivo, por ejemplo códigos ausentes
  o múltiples, conflictos, ficha inactiva, unidad desconocida, empaque dudoso,
  proveedor preferido distinto o similitud de nombre inferior a 75/100.
  Abrí la línea candidata para revisar la equivalencia y sus condiciones.

**Guardar** revalida la selección y guarda equivalencias y costos en una
transacción. Informa las líneas que cambiaron o ya se procesaron y las omite.
Un factor inválido cancela la operación completa. No cambia preferencias.
Para aprobar o publicar precios, continuá por **Revisar precios**.

## Cargar pedido y crear borradores

En el detalle de la lista vigente, abrí **Cargar pedido** con cuenta administradora.
Elegí una sola entrada (hasta 1000 renglones por pedido).

- Subí el JSON de pedidos (hasta 4 MiB, UTF-8) y elegí número y fecha. Se espera
  una lista de objetos con `numero` y `renglones`, cada uno con `codigo_alberto`.
  Se muestran avisos, conteo real y cantidad indicada si existe.
- Pegá una tabla con encabezados en cualquier orden, por ejemplo
  `Descripción;Código;Cantidad;Precio`. Se reconocen tabulaciones, punto y coma
  o coma. Sin encabezados poné primero el código o pegá solo un código por línea.
  Conservá los códigos como texto para no perder ceros en la planilla.

El cruce es temporal. ARCA ignora enlaces y archivos referenciados. Agrupa los
repetidos sin sumar cantidades, identifica renglones sin código y compara los
datos opcionales con la lista. Comprobá qué recibiste. Los códigos ausentes o
con precio inválido quedan pendientes hasta contar con una lista válida.
Se conservan los vínculos vigentes. Para coincidencias de fábrica, incluso
inactivas o múltiples, revisá la línea o entrá a **Vincular en lote**.

En **Guardar para los empleados**, revisá número, fecha, cantidades, unidades y
precios. Quedan afuera los pendientes sin precio. Guardar otra vez con el mismo
proveedor y número pide confirmación si hay propuestas pendientes.
En **Precios de pedidos** se ven los costos sin cuenta. **Cargar lo que llegó**
crea un pedido sin reemplazar otro.

### Pegar la tabla de una factura

Para facturas que llegan por correo o WhatsApp, en **Cargar lo que llegó** abrí
**Pegar la tabla de la factura**, pegá las filas copiadas de la planilla, el PDF
o el mensaje y pulsá **Agregar estas filas**. Se reconocen los encabezados
Producto/Descripción/Detalle, Código, Cantidad y Precio/Costo/P. Unit., separados
por tabulación, punto y coma o barra. Sin encabezado se lee Producto, Cantidad y
Precio (con Código al principio si hay cuatro columnas). Las columnas Importe o
Total y las filas Subtotal/Total se ignoran. Los importes aceptan `$`, punto de
miles y coma decimal; los centavos se redondean hacia arriba al peso entero. El
precio es el costo por bulto. La planilla muestra los importes intermedios sin
centavos, redondeados hacia arriba. Las filas se agregan al
formulario sin guardar: revisá cuántos salen del bulto, IVA y precio, y pulsá
**Guardar pedido**. Un precio ilegible queda vacío y se avisa.
`node --test tests/order-paste.cjs` prueba el lector.

Al cargar desde lista se usa el recargo vigente a la fecha de esa lista.
La equivalencia sin ajuste de IVA deja 0 % y la casilla de IVA incluido sin
marcar. Sin equivalencia se propone el IVA del proveedor.
En un pedido manual, si el historial identifica una ficha, se propone su
recargo a la fecha del pedido. Podés reemplazarlo, incluso por 0 %.

### Planilla de un pedido

Buscá por nombre largo, nombre corto o código. Tocá el nombre para ver la cantidad
completa, editar el nombre corto, costo e IVA y consultar la vinculación y el estado.
En celular también se editan ahí **Salen** y **Se vende por**. El nombre largo se
conserva. Enter avanza a la misma columna del producto siguiente.

**Hoy** muestra el precio vigente y su unidad si cambió. Las flechas y el signo
igual comparan **Final** con ese precio. **Final** parte de la propuesta guardada
o del costo con IVA por unidad más el recargo, redondeado hacia arriba a $100.
Podés escribir un precio exacto. Cambiar costo, IVA, cantidad que sale del bulto
o recargo vuelve a calcularlo. **Recargo para todos %** respeta las filas ocultas
y los recargos o precios finales ajustados a mano.

Usá **+** para agregar una forma de venta por unidad debajo del producto.
Por ejemplo, si salen dos packs x10, propone 20 unidades. **×** permite quitar
solo formas agregadas sin precio aprobado ni operación de publicación. Si tienen
propuesta, pide confirmación. Agregar y quitar se guardan en el momento.

**Sin guardar** muestra las filas editadas. **Deshacer todo** revierte las
ediciones locales. **Guardar cambios** guarda todas juntas, incluso las ocultas
por filtros, hasta 1000 filas. Si hay conflicto, se conserva lo escrito y no se
guarda ninguna. Revisá el pedido en otra pestaña antes de recargar.
**Falta aprobar** muestra las propuestas guardadas. Solo administración puede
usar **Revisar propuestas** y aprobar hasta 25 por vez. Con ficha se encola
la publicación en Dulce y Salado. Sin ficha queda solo en ARCA.

También cuentan las formas agregadas aprobadas con ficha. Si guardás otra
propuesta sobre un precio vigente, la fila conserva el precio anterior pero
sus condiciones ya son las editadas. Hasta que apruebes de nuevo, esa fila
queda fuera de las referencias compartidas de costo y recargo.

La migración 0046 trata las filas anteriores como originales. Volver a 0045
conserva las formas como filas independientes y pierde el vínculo con la fila
original y el nombre corto.

La migración 0045 conserva precios vigentes. Antes de volver a 0044, terminá los envíos
y hacé un respaldo. Se pierden pedidos manuales, propuestas, formas sin precio vigente
y operaciones de publicación de pedidos. Se conserva el historial de la bandeja.

En **Nuevos**, revisá las coincidencias por barras y nombre en la copia local.
Corregí el nombre y elegí categoría y unidad. Podés aplicarlas a las filas
marcadas. Verificá cuántas bases de venta rinde el empaque. El factor sugerido
sale de la descripción y comienza en 1 si es dudoso. Para un empaque completo
usá 1. Con Alberto, $774,66 × 1,21 × 1,40 da $1.400 por pack o $200 por unidad
con factor 10. Se aplican el IVA predeterminado del proveedor, el recargo
configurado (40 % si se dejó vacío) y el redondeo superior a $100. El precio del pedido y la
cantidad pedida nunca reemplazan el costo ni el factor.

**Crear borradores** guarda primero la selección completa en ARCA. Cada línea
del lote tiene un único UUID, actor, factor y contenido. DYS recibe una alta por
vez y devuelve el ID. Si falla la conexión, reabrí **Cargar pedido** en el mismo
lote y usá **Reintentar** en cada pendiente, sin subir el archivo de nuevo.
Se reenvía el mismo contenido. Ante un código existente, revisá el ID informado.
Un UUID con contenido diferente exige revisar el recibo. No cambies el emisor
mientras haya pendientes. Si falla la lectura de categorías se ofrece la última
copia local. DYS vuelve a validar la categoría activa al crear.

En el admin de DYS revisá foto, precio, presentación y categoría. Activá la
ficha cuando corresponda y decidí por separado si se verá en la web.
Sincronizá el catálogo y confirmá la equivalencia en **Vincular en lote**.
La creación no aprueba vínculos ni encola publicaciones de precios.

### Habilitación

1. Con respaldo y ensayo previo, primero DYS. Aplicá `python manage.py migrate`
   (catalog 0031), actualizá web y el nginx interno. GET y POST de
   `/api/internal/v1/product-drafts/` usan el host privado y la credencial de
   publicación de precios. GET lista categorías activas. El token de lectura
   no sirve. Para deshabilitar solo altas y categorías, retirá la ubicación
   exacta del nginx interno y recargalo. El proxy público bloquea /api/internal/.
2. Después ARCA. Aplicá `python -m alembic upgrade head` (0042). Reutilizá
   `DYS_ARCA_CATALOG_URL`, `DYS_ARCA_PRICE_TOKEN` y el token habitual de lectura
   para sincronización. En el archivo privado del servicio configurá
   `DYS_ADMIN_URL=https://dominio-del-catalogo/admin/` para los enlaces.
   Sin esa variable se muestra el ID. En test/mock no se consulta ni escribe
   por el canal de borradores. Las intenciones locales quedan pendientes.
3. Reiniciá ARCA y ejecutá `python -m app.manage sync-restock-catalog --full`
   si la copia aún no tiene códigos de fábrica. Mantené la sincronización habitual.
