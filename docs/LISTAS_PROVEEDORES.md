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

El recargo inicial es 40% sobre el costo efectivo. El precio sugerido resulta de
multiplicar el costo por 1,40; el margen bruto se calcula sobre ese precio y
resulta 28,57%. Los centavos se muestran a mitad hacia arriba. El redondeo
comercial queda sin aplicar hasta definir su regla.

**Usar solo esta vez** recalcula la vista con el porcentaje ingresado.
**Guardar** confirma un cambio de recargo para esa presentación, incluso si
después se elige otro proveedor. Con un 60% guardado, $1.000 de costo sugiere
$1.600 y una lista posterior de $1.100 sugiere $1.760. **Volver al 40 %**
registra la vuelta al predeterminado. Cada cambio rige desde la fecha de la
lista usada, conserva el valor anterior, la cuenta administradora, la hora de
aprobación y un enlace a la fila de origen. Una lista anterior a la última
vigencia conserva su recargo histórico y no puede reemplazar la decisión
posterior. Estos controles calculan precios sugeridos. La aprobación de filas de
precios y su publicación se realizan en pasos posteriores.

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

[muestra]: https://lific.dulceysalado.ar/PREC/pages/28
[cotejo]: https://lific.dulceysalado.ar/PREC/issues/PREC-8
