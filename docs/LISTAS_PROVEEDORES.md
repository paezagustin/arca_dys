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

## Datos y operación

La revisión Alembic `0031_supplier_price_csv` agrega las tablas de lotes, filas
y originales. Los bytes del original se guardan en PostgreSQL junto con el lote
y sus filas en una única transacción. El respaldo lógico habitual de ARCA DYS
incluye estas tablas. Restringí el acceso a las copias igual que a la base de
datos. Las rutas de carga, historial, detalle y descarga requieren sesión
administradora. Guardar requiere además el token CSRF de la sesión.

[muestra]: https://lific.dulceysalado.ar/PREC/pages/28
[cotejo]: https://lific.dulceysalado.ar/PREC/issues/PREC-8
