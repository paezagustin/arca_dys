# Listas CSV de proveedores

Ingresá con una cuenta administradora y abrí **Listas de proveedores → Importar
CSV**. Buscá un proveedor activo, indicá la fecha de la lista, elegí el archivo
y pulsá **Guardar**. Podés registrar su origen, por ejemplo el correo del que
provino. Guardar valida y registra el lote para revisión.

La pantalla del lote muestra la fecha de carga, la cuenta, el archivo, la huella
SHA-256, los totales y el resultado de cada fila. **Solo observaciones** muestra
las filas con errores, duplicados o conflictos. Desde el mismo detalle se puede
descargar el original. El historial conserva las listas anteriores y sigue
mostrando las de proveedores archivados.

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
de bytes y traen fecha de lista. Sigue disponible **Importar CSV**.

Para los XLS de [Casa Alberto][acceso] usá el conector específico al final de esta guía.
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

El recargo inicial es 40% sobre costo. Antes de redondear, equivale a un
margen bruto de 28,57% sobre venta. Se sugiere el siguiente múltiplo de $100
hacia arriba, conservando el precio si ya es múltiplo. Por ejemplo, $4.614,73
más 21% de IVA por una unidad da $5.583,82 visibles. Aplicar 40% sin recortar
la precisión intermedia y redondear al final da $7.900.

Para Alberto se preselecciona IVA adicional del 21% que integra el costo.
Se usa el ID configurado y, si falta, el nombre exacto Cotillón Alberto
normalizado. Cada equivalencia permite cambiar el tratamiento y la alícuota.
Las condiciones guardadas tienen prioridad. **Costo + IVA** muestra la
mercadería con descuento e IVA computable antes de flete y conversión.

**Usar solo esta vez** recalcula la vista con el porcentaje ingresado.
**Guardar** confirma un cambio de recargo para esa presentación, incluso si
después se elige otro proveedor. Con un 60% guardado, $1.000 de costo sugiere
$1.600 y una lista posterior de $1.100 da $1.760 antes de redondear y $1.800 después. **Volver al 40 %**
registra la vuelta al predeterminado. Cada cambio rige desde la fecha de la
lista usada, conserva el valor anterior, la cuenta administradora, la hora de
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

## Conector de Casa Alberto

El conector usa `CASA_ALBERTO_USER` y `CASA_ALBERTO_PASSWORD` del entorno privado. Lee el formulario, conserva campos ocultos y cookies durante la sesión y exige una página restringida antes de descargar. Sólo acepta enlaces HTTPS del portal para CambiosPrecios, Precios o Bultos del día de Buenos Aires. Limita cada página a 512 KiB y el XLS a 6 MiB. En pruebas se inyecta una sesión sintética. Falta cotejar el formulario y las redirecciones con acceso autorizado.

### Formatos de Alberto

`xlrd==2.0.2` lee el formato binario BIFF8 que openpyxl no admite. `xlwt` se usa sólo en desarrollo para generar libros ficticios en memoria. La conversión busca los títulos en la hoja correspondiente, omite separadores y secciones y rechaza estructuras inesperadas. Conserva los códigos de texto y el precio sin IVA por empaque. En Cambios conserva la última fecha por código, elimina repeticiones idénticas y separa los valores contradictorios. Las variantes viajan en la misma parte para que queden como conflictos en Observaciones. Cada parte lleva encabezado y respeta ambos límites del CSV.

### Prueba de disponibilidad sin base de datos

Con acceso autorizado, exportá sólo `CASA_ALBERTO_USER` y
`CASA_ALBERTO_PASSWORD` en una terminal privada. Desde la raíz del proyecto
con las dependencias instaladas, ejecutá la prueba explícita del portal real.

```bash
umask 077
python -m scripts.probe_casa_alberto --out "$HOME/privado/alberto"
```

No requiere `DATABASE_URL`, IDs ni activar el modo productivo del backend.
Lista los nombres y fechas reconocidos en `descarga.php` y guarda los tres
XLS del día de Buenos Aires en la carpeta privada. Si repetís la prueba,
reemplaza archivos del mismo nombre. Informa bytes, filas válidas, códigos
en conflicto y cantidad de partes CSV en memoria. Si falta una lista indica
las fechas disponibles, continúa con las otras y devuelve 1. Repetí la prueba
a distintas horas para elegir el horario de cada tarea.

### Importación programada de Alberto

La revisión `0038_supplier_xls` incorpora los libros originales por SHA-256 y las partes CSV de cada intento. El historial privado **Descargas** permite bajar el XLS y abrir cada lote, incluso si ya existía por SHA-256. El intento conserva la fecha del XLS aunque un CSV repetido conserve su primera fecha de carga. Los informes de Cambios y los CSV fraccionados quedan fuera del cálculo de ausentes, tanto al consultar la lista como al buscar una referencia anterior.

En el host, usá una cuenta con acceso a Docker y `flock`. Verificá que el
contenedor tenga la revisión indicada y el importador. En simulación el
importador rechaza el acceso real. Prepará el archivo privado fuera del
repositorio, con directorio 700 y archivo regular de modo 600. Por defecto
se lee `/home/pi/.secrets/casa-alberto.env`. Usá el formato de Docker,
sin `export` ni comillas. Reemplazá los cuatro valores de ejemplo.

```dotenv
CASA_ALBERTO_USER=usuario_del_portal
CASA_ALBERTO_PASSWORD=clave_del_portal
CASA_ALBERTO_SUPPLIER_ID=ID_DEL_PROVEEDOR_ACTIVO
SUPPLIER_CSV_USER_ID=ID_DE_LA_CUENTA_ADMINISTRADORA
```

Confirmá ambos IDs en destino (Cotillón Alberto figura con ID 25 en producción).
El wrapper pasa el archivo a `docker exec --env-file` y bloquea ese mismo
archivo con `flock` para evitar solapamientos. Podés definir en el crontab,
antes de las tareas, `CASA_ALBERTO_ENV_FILE` para cambiar la ruta,
`CASA_ALBERTO_CONTAINER` para cambiar `fastapi_app` y `CASA_ALBERTO_LOG`
para cambiar `$HOME/logs/casa-alberto.log`. El log registra fecha, tipo y
resultado. Se omite la salida de Docker para proteger los secretos y se
devuelve su código de salida.

Horarios tentativos del host en Buenos Aires, a confirmar con la prueba real.
Reemplazá la ruta por la del repositorio en el host. La primera tarea corre
todos los días y la segunda los domingos. Para desactivarlas, comentá ambas
líneas con `#` en `crontab -e`.

```cron
15 2 * * * /bin/bash /ruta/al/repositorio/arca_dys/deploy/cron/casa-alberto.sh cambios
15 3 * * 0 /bin/bash /ruta/al/repositorio/arca_dys/deploy/cron/casa-alberto.sh precios
```

Las dos tareas comparten el bloqueo transaccional por proveedor con la descarga CSV. Un intento simultáneo sale con código 1 y estado `busy`. Una falla de sesión, formato, conexión o configuración también devuelve 1. Los errores previos a identificar un proveedor válido sólo se informan por consola. La importación no aprueba ni publica precios.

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
