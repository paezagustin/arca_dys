# Gestión del negocio

Se usa sin login en la red local. Ventas y egresos son independientes de MP y de
las facturas. No se crean ventas al emitir un comprobante ni al recibir un pago.

## Ventas del día
Fecha (hoy en Buenos Aires, editable), monto en efectivo, monto de Mercado Pago y
fiado del día.
El efectivo se sugiere desde los turnos cerrados de Caja Mostral con esa fecha
comercial (MOST-37): ventas en efectivo de todos los puestos menos reintegros en
efectivo, del mismo diario del cierre. No suma abonos de fiados ni el efectivo
contado, que se muestra aparte como referencia. Los turnos
abiertos se informan y no se suman. Si los reintegros superan lo vendido, el
efectivo queda vacío. Al editar no se recalcula. El turno cerrado enlaza al alta
con su fecha, o a la venta ya registrada.
El fiado cuenta como venta el día en que se vende (MOST-54). Se sugiere con las
ventas fiadas de los turnos cerrados, menos las devoluciones que bajaron deuda,
más las compras cargadas a mano en Fiados con esa fecha. Su cobro posterior no se
suma: los abonos cobrados en Mostral con Mercado Pago se descuentan de MP. Los
cobrados por transferencia o tarjeta y los cargados a mano en Fiados no se pueden
reconocer entre los cobros de MP: el formulario los informa para restarlos a mano
si entraron por ahí.
MP se sugiere desde los cobros locales aprobados de esa fecha, incluidos los
facturados. Los cobros históricos repetidos pendientes de conciliación se excluyen.
El importe sugerido se puede modificar. El servidor suma los tres importes y el
total visible es de solo lectura. Al cambiar la fecha vuelve a sugerir MP.
Los formularios aceptan pesos enteros. Si un importe histórico tiene centavos,
se muestra truncado sin cambiar el registro al abrirlo. Al guardar una edición
se registran los importes enteros del formulario.
En altas, efectivo queda vacío con el indicador 0. MP queda vacío si no hubo
cobros elegibles y muestra 0 si el total aprobado es menor a un peso.
Un componente vacío equivale a cero cuando se completó otro.
Todos vacíos se rechazan. Escribir 0 explícito registra una caja de cero.
Una venta por fecha; cero es válido, un día sin registrar sigue sin información.
El icono de lápiz abre Editar con fecha e importes. No exige motivo.
Eliminar permite retirar una carga equivocada, por ejemplo un domingo sin ventas.
Después se puede registrar nuevamente esa fecha con un formulario nuevo.

## Egresos
Fecha, importe positivo, tipo En Blanco o En Negro, proveedor opcional y descripción
opcional. La búsqueda consulta hasta 20 coincidencias por nombre; permite escribir,
seleccionar con clic o flechas/Enter y borrar para dejar Sin proveedor.
Los pagos hechos desde la caja se corrigen o eliminan en cualquier momento, también
el medio de pago. Si el turno ya cerró, el arqueo queda como se confirmó (MOST-52).
No hay medios, categorías adicionales, estados de registro ni otros ingresos.

## Filtrar y eliminar cargas equivocadas
Gestión abre desde el primer día del mes hasta hoy en Buenos Aires y muestra
ventas y egresos. Si guardás un movimiento fuera de ese rango, se abre su fecha.
Los filtros quedan siempre visibles encima de Ventas y Total Egresos. Se combinan
Mostrar, proveedor y fechas; Buscar actualiza listado y totales de todo el filtro,
incluidas sus otras páginas. El proveedor se aplica a egresos: si se combina con
Mostrar ventas, no habrá coincidencias. Sin proveedor busca solo egresos sin asignar.
Los proveedores inactivos siguen disponibles para consultar sus registros anteriores.

En el listado o al editar una venta/egreso, pulsar Eliminar. La confirmación muestra
fecha e importe; Cancelar no cambia nada. Al confirmar se retira de Gestión,
Resumen y Excel. Se conservan internamente la fila, ID, importes, desglose,
proveedor, descripción, origen y referencias de importación mediante active=false.
No se borran pagos MP, facturas, vínculos ni evidencia fiscal. No se ofrece borrado
fiscal ni eliminación de Sueldos/Fiados en esta pantalla.
Si otra ventana editó el registro, la eliminación se rechaza y hay que revisar la
versión actual. Repetir una eliminación no vuelve a modificarlo; reenviar un alta
antigua no lo reactiva. No hay recuperación desde la interfaz: revisar antes de
confirmar y usar una carga nueva para reemplazar un registro equivocado.

## Proveedores
La ficha admite nombre, contacto, notas, CBU y alias. El CBU y el alias son opcionales.
El CBU se guarda como texto de 22 dígitos y el alias admite entre 6 y 20 caracteres,
con letras sin acentos, números, puntos y guiones medios. Borrar el valor y guardar
deja el campo vacío. El listado muestra Notas, CBU y Alias. Contacto se conserva en la ficha.

Un proveedor inactivo queda fuera del selector al cargar nuevos egresos. Su ficha y
los egresos anteriores siguen disponibles, incluso al editar esos egresos.
Eliminar borra la ficha tras confirmar y solo procede si el proveedor carece de
egresos y asignaciones de importación vinculados. El botón ? abre la ayuda correspondiente.
Los nombres comparan mayúsculas y espacios; dos nombres parecidos no se fusionan solos.

Para la unificación puntual de Casa Alberto en Cotillón Alberto, respaldar la base
y ensayar `scripts/merge-alberto-suppliers.sql` en una copia de la revisión
`0014_credit_timestamps`. Ejecutarlo con `psql -X -f scripts/merge-alberto-suppliers.sql`
contra la copia ensaya los cambios y termina en `ROLLBACK`. El aviso informa los
IDs y la cantidad de referencias reasignadas.

La aplicación requiere una ventana de mantenimiento, un respaldo vigente
restaurado en una copia y destino comprobado. El parámetro `-v apply=true` confirma
la transacción. La operación verifica cada egreso y cada asignación de importación
antes de retirar el proveedor de origen. Si hay datos de contacto o notas
distintos en ambos proveedores, revisar esos valores antes de volver a ejecutar.

## Garantías internas
UUID de formulario e índice único impiden duplicados. El bloqueo y número de versión
evitan sobrescribir una edición de otra ventana. Los importes siguen en NUMERIC(18,2).
No se guardan historiales de cambios, motivos ni copias anterior/posterior de gestión
o configuración. El historial fiscal de solicitudes permanece intacto.
El indicador interno active conserva excluidas las anulaciones heredadas y las
eliminaciones confirmadas; no se expone como campo editable del formulario.

## Migración 0010_simple_business
Agrega expense_type y copia solo clasificaciones inequívocas del Excel a white/black.
Los egresos heredados sin tipo conservan importe y proveedor, se incluyen en Total
Egresos/Ganancia y se editan para clasificarlos antes de exportar. Nunca se les asigna
un tipo por defecto. Las categorías anteriores significativas pasan a la descripción.
Retira medium, category, classification, business_changes y settings_changes.
Si hay registros income, la migración se detiene sin perderlos: deben reclasificarse
en una copia revisada antes de actualizar. No elimina importes para ajustar el esquema.
Antes de actualizar producción, respaldo y ensayo en copia según DATOS_Y_OPERACION.
No hay downgrade destructivo; para retroceder se restaura el backup y su código.

0007_business conserva la conversión Float → NUMERIC y money_migration_audit para
conciliar importes originales. No se eliminan snapshots fiscales, respuestas ARCA,
identidades MP ni celdas originales del Excel.

## Carga inicial por consola
scripts/import_business_json.py carga los tres JSON corregidos en una transacción.
No hay módulo Importar Excel. Reutiliza proveedores por clave explícita, conserva
sus campos existentes y rechaza coincidencias ambiguas; no fusiona por similitud.
Las ventas históricas conservan total y desglose desconocido. El recibo interno
evita duplicados al repetir el mismo conjunto; los originales privados se conservan.
Comandos y procedimiento: [IMPORTACION_JSON.md](IMPORTACION_JSON.md).

## Sueldos
Acceso local sin login. Fecha (hoy por defecto), empleado Francisco/Juan Cruz,
monto positivo y tipo Efectivo/Mercado Pago (Mercado Pago por defecto). El reporte
debajo empieza en el mes actual; permite filtrar empleado, desde y hasta y pagina
25 filas. El total corresponde a todo el filtro. El lápiz permite editar sin motivo.
Los pagos reducen Ganancia una sola vez; no crean también un egreso en Gestión.
No calcula nóminas ni importa la hoja de sueldos/adelantos del Excel.

## Fiados
Opción A en revisión de desarrollo: cuentas por persona, compras, pagos parciales,
saldar e historial de períodos. ID estable, nombre corregible y referencia opcional;
búsqueda sin tildes en cualquier palabra y lista superpuesta. Los importes se
agrupan automáticamente con puntos y no admiten decimales ni comas.

Los pagos requieren revisión y confirmación; se revalida versión y saldo dentro
de un bloqueo. UUID/huella impiden duplicar un reenvío confirmado. Los errores se
corrigen por lápiz con campos precargados o eliminación confirmada mediante baja
lógica. La revisión 0018 conserva antes/después y valida todos los saldos del
período. No se permite eliminar una compra si deja pagos sin deuda suficiente.
La ficha permite celular; WhatsApp prepara fecha/importe/detalle/saldo para
revisión y apertura del chat, sin envío automático ni integración externa.
No genera un ingreso ni modifica ventas, caja, MP o Ganancia automáticamente.

La nueva migración 0017 no cambia customer_credits. La vinculación humana conserva
cada original y solo incorpora saldo si estaba pendiente. Los pagados quedan en
archivo sin inventar movimientos ni fechas. Se rechazan pendientes con fracciones
sin conciliación. Las migraciones 0011/0012 siguientes describen la fuente legada;
el formulario anterior de pagó sí/no ya no se usa en esta versión.
Comandos locales, garantías y preparación productiva pendiente: [FIADOS.md](FIADOS.md).

## Migración 0011_sales_payroll_credits
Agrega cash_amount/mp_amount NUMERIC nullable y exige pares completos cuya suma
coincida con amount. Conserva los totales anteriores con ambos campos NULL; se
muestran como Sin desglose en Resumen y celdas vacías en Excel. Al editarlos se
completan importes reales; no se inventan proporciones. La carga JSON también
conserva el total sin desglose. Crea salary_payments con ENUM nativos
salary_employee (Francisco, Juan Cruz) y salary_medium (efectivo, mercado pago),
y customer_credits con paid booleano. UUID/versión/bloqueos impiden duplicados y
ediciones perdidas; no hay historial ni motivos. Respaldo antes de migrar y ensayo
en copia; para retroceder se restaura el backup con su código compatible.

## Migración 0012_credit_paid_date
Agrega paid_date DATE nullable. Los fiados anteriores conservan importes, estado
y fecha de origen; no se asigna una fecha de pago ficticia. Un pagado histórico
sin fecha sigue sin fecha al editar otros campos o repetir Marcar pagado. La
restricción ck_credit_payment_date impide tener fecha en un fiado no pagado.
Requiere backup y ensayo en copia igual que las otras migraciones; no hay
downgrade que descarte fechas registradas.
