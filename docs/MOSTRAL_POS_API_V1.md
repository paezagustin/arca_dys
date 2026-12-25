# Contrato privado Mostral POS v1

ARCA DyS será el registro central de ventas, turnos de caja y Fiados. Mostral
generará las operaciones de mostrador y conservará sus IDs hasta confirmarlas.
POS 02 definió los mensajes de negocio. POS 07 implementó las sesiones privadas,
POS 08 la apertura y los movimientos manuales, POS 09 las ventas en efectivo y
POS 10 la consulta y el alta de personas en Fiados, POS 11 las ventas fiadas y los abonos, y
POS 20 el reporte, el arqueo coordinado y la conciliación de ventas tardías, y
POS 22 el vínculo de cobros Mercado Pago y la facturación recuperable,
POS 24 las anulaciones y devoluciones trazables, POS 27 los avisos de faltantes
y POS 37 el reporte de revisión aplicada y pendientes por puesto.
[Acceso de puestos y operadores](MOSTRAL_POS_ACCESO.md)
[ARCA-52](https://lific.dulceysalado.ar/ARCA/issues/ARCA-52)

## Vencimientos en caja

`GET /api/mostral/pos/v1/expiries` requiere `read_expiries`. Devuelve `ExpiryList`
(ejemplo `expiry_list`), con `days_limit` fijo en 15 y `total` de controles abiertos
vencidos o que vencen hasta hoy + 15 días inclusive, también de productos locales.
`items` contiene los primeros 100 por fecha e ID ascendente. Cada fila incluye
`name`, `presentation`, `expires_on` (AAAA-MM-DD), `days` (diferencia en días
respecto de hoy en Buenos Aires) y `lot`. Los textos sin cargar son cadenas vacías.
Sin controles se devuelven cero y una lista vacía. Sin permiso se devuelve 403.

`GET /api/mostral/pos/v1/expiries/{presentation_id}` requiere `read_expiries`.
El ID es el de la ficha de Dulce y Salado en texto decimal positivo, igual que en
Faltantes. Se consulta la copia local por origen y código externo.

El 200 devuelve `presentation_id`, `count` (controles abiertos con vencimiento
hasta hoy + 7 días inclusive), `expires_on` (la fecha más temprana, AAAA-MM-DD)
y `days` (días desde hoy en Buenos Aires, negativo si ya venció).
Sin coincidencias, incluso si falta la ficha, devuelve cero y ambos campos de fecha
y días en `null`. Esta consulta opcional no condiciona la venta ni cambia sus mensajes.

## Intercambio y compatibilidad

- Prefijo privado `/api/mostral/pos/v1`. Peticiones y respuestas JSON UTF-8.
  Cada operación y consulta requiere un puesto habilitado y permiso del
  operador. ARCA valida los IDs contra la identidad autenticada. La sesión
  anónima de la web y el token de catálogo tienen sus propios contratos.
  El inicio de sesión usa `POST /session` con el token del puesto. Las demás
  solicitudes envían ese token y el token de operador ligado al puesto.
- La versión mayor va en el prefijo. Los clientes deben tolerar campos de
  respuesta adicionales y preservar el comando enviado. En v1 se rechazan
  campos desconocidos de escritura. Un cambio que altera campos obligatorios,
  escalas, significados o la regla de reenvío requiere otra versión mayor.
- El paquete versionado publica los esquemas JSON Schema 2020-12 y los
  mensajes ficticios. Los nombres de la tabla apuntan a `#/$defs/<nombre>`.
  ARCA aplica las validaciones entre campos de los modelos compartidos.
  Mostral puede usar el esquema y los ejemplos para su transporte sin
  importar los servicios financieros de ARCA.
  [Esquema](../contracts/mostral_pos/v1/schema.json)
  · [Ejemplos](../contracts/mostral_pos/v1/examples.json)

| Método y ruta bajo el prefijo | Esquema de entrada | Resultado |
| --- | --- | --- |
| `POST /sales` | `SaleCommand` | `Receipt` con el ID de venta |
| `GET /sales/{sale_id}` | UUID de venta | `SaleRecord` con el snapshot confirmado y, si corresponde, el ID de movimiento de Fiados |
| `GET /payments/mercado-pago?reference=…&amount=…` | ID canónico de pago e importe ARS de dos decimales | `MPPaymentStatus` con evidencia local |
| `GET /payments/qr/status` | Sin cuerpo | `QrStatus` local |
| `POST /payments/qr` | `QrCommand` | `QrOrder` con 201 o 200 al repetir |
| `GET /payments/qr/{request_id}` | UUID del pedido del puesto | `QrOrder` |
| `POST /payments/qr/{request_id}/cancel` | Sin cuerpo | `QrOrder` con el resultado observado |
| `GET /sales/{sale_id}/payments` | UUID de venta | `SalePayments` con estado actual de sus pagos MP |
| `GET /sales/{sale_id}/invoice` | UUID de venta | `SaleInvoice` con el estado fiscal durable |
| `POST /sales/{sale_id}/invoice` | UUID de venta, sin cuerpo | `SaleInvoice` con la solicitud única de la venta |
| `POST /sales/{sale_id}/invoice/recover` y `/retry` | UUID de venta, sin cuerpo | `SaleInvoice` con el estado de esa misma solicitud |
| `GET /sales/{sale_id}/invoice/pdf` | UUID de venta | PDF fiscal guardado, si ya está disponible |
| `GET /sales/{sale_id}/corrections/options` | UUID de venta | `CorrectionOptions` con la venta original y los saldos por línea y por cobro |
| `GET /sales/{sale_id}/corrections?cursor=…` | UUID de venta y cursor opcional | `SaleCorrections` con historial paginado y cursor para la página siguiente |
| `POST /sales/{sale_id}/corrections` | `SaleCorrectionCommand` con venta, turno, motivo, líneas y reparto | `Receipt` de tipo `sale_correction` |
| `POST /cash-shifts` | `OpenShiftCommand` | `Receipt` con el ID del turno |
| `GET /cash-shifts/{shift_id}` | UUID de turno | `CashShift` con estado y arqueo |
| `GET /cash-shifts/{shift_id}/report` | UUID de turno | `CashShiftReport` por turno, puesto y operador |
| `POST /cash-shifts/{shift_id}/movements` | `CashMovementCommand` | `Receipt` con el ID del ingreso o retiro |
| `POST /cash-shifts/{shift_id}/checkpoints` | `CheckpointCommand` | `Receipt` con el ID del turno y tipo `cash_checkpoint` |
| `POST /cash-shifts/{shift_id}/close` | `CloseShiftCommand` | `Receipt` con el ID del turno |
| `POST /credit-customers` | `CreateCustomerCommand` | `Receipt` con el ID de la persona |
| `GET /credit-customers?q=…&cursor=…` | Texto de búsqueda y cursor opcional | `CreditAccounts` |
| `GET /credit-customers/{customer_id}` | ID de persona | `CreditAccount` con el saldo central |
| `GET /credit-customers/{customer_id}/movements?cursor=…` | ID de persona y cursor opcional | `CreditMovements` |
| `POST /credit-customers/{customer_id}/payments` | `CreditPaymentCommand` | `Receipt` con el ID del movimiento de Fiados |
| `POST /restock/needs` | `RestockNoticeCommand` | `RestockNotice` con recibo y estado del faltante compartido |
| `GET /restock/needs/{operation_id}` | UUID del aviso | `RestockNotice` con estado actual del mismo faltante |
| `GET /catalog/status` | Sin cuerpo | `CatalogStatusReceipt` del puesto autenticado o `null` |
| `PUT /catalog/status` | `CatalogStatusReport` | `CatalogStatusReceipt` con la última secuencia aceptada del puesto |
| `GET /operations/{operation_id}` | UUID de operación | `Receipt` original |

Las rutas de escritura que incluyen un ID también lo reciben en el cuerpo.
Ambos deben coincidir. Los cursores de consulta son opacos y `null` indica fin
de lista. La búsqueda de personas admite nombre, alias o teléfono. Conserva
homónimos con su ID individual. El alta señala coincidencias que requieren
revisión sin vincular personas automáticamente.

## Revisión aplicada y pendientes del puesto

`GET` y `PUT /catalog/status` requieren ambas credenciales y el permiso `sell`.
ARCA obtiene el puesto de la sesión. El cuerpo incluye sólo estos campos.

```json
{
  "report_seq": 7,
  "observed_at": "2026-12-08T19:04:00-03:00",
  "catalog_revision": "00000000000000000000000000000000000000000000000000000000000000ab",
  "applied_at": "2026-12-08T19:03:15-03:00",
  "pending_sales": 2,
  "pending_labels": 4
}
```

- Reportá la revisión de la instantánea v2 de DYS instalada para vender. Tomá
  su identificador de 64 caracteres hexadecimales en minúsculas después de
  confirmar la instalación local. Una descarga o un `304` por sí solos no
  prueban que esa revisión quedó aplicada. Si el puesto carece de un catálogo
  aplicado, enviá `catalog_revision` y `applied_at` en `null`.
- `applied_at` es la hora de instalación de la revisión. Conservála entre
  reportes mientras permanezca instalada. `observed_at` es la hora en que se
  leyó el estado local, incluida la cantidad de ventas esperando confirmación
  y de etiquetas pendientes. Las horas llevan zona y la observación admite
  hasta dos minutos de adelanto respecto del reloj del servidor.
- El puesto asigna y persiste `report_seq` al tomar cada observación. Empieza
  en 1, aumenta por puesto entre sesiones y es independiente del turno y de
  la secuencia de venta. Reportá al instalar o al cambiar un pendiente. Mientras
  haya sesión activa, enviá además una observación nueva periódica, por ejemplo
  cada 5 minutos. Si se pierde la respuesta, reenviá exactamente el mismo
  reporte con la misma secuencia.
- El servidor responde `200` con `report_seq` y `received_at` de la observación
  aceptada. Un reenvío idéntico conserva la fecha de recepción. Una secuencia
  inferior devuelve el recibo más reciente sin reemplazarlo. Reutilizar la
  secuencia vigente con datos diferentes devuelve `409 report_seq_conflict`.
  Tras restaurar o perder el contador local, consultá el `GET`, conservá
  el mayor valor conocido y tomá una observación nueva antes de emitir otro
  número. Si el `GET` devuelve `null`, ARCA todavía carece de un reporte de ese
  puesto.

En **Caja Mostral → Estado de los puestos**, una persona administradora
puede ver revisión aplicada, hora y pendientes informados por cada puesto.
La referencia es el último comprobante de publicación con revisión, en el
orden registrado por DYS. Revisá los puestos que muestran una revisión
distinta. Una edición posterior en el catálogo de DYS también puede cambiarla.
Tras 15 minutos sin una observación vigente o sin recibir un reporte nuevo,
el tablero señala la falta de un reporte reciente. Los contadores de este
tablero muestran la última observación. El cierre sigue usando los checkpoints
y la conciliación de su turno.

## Identidad y tiempos

| Campo | Regla |
| --- | --- |
| `operation_id` | UUID v4 canónico en minúsculas, generado y persistido por quien inicia la operación. Es único en todo el prefijo, aunque cambien la ruta o el puesto. |
| `sale_id`, `shift_id` | El ID de la venta y el ID del turno son el `operation_id` de la venta y de la apertura, respectivamente. En caja, el ID de un ingreso o retiro coincide con el de su operación. |
| `cash_register_id`, `station_id`, `operator_id` | UUID v4 de cajón físico, puesto y operador emitidos por ARCA. Un turno puede reunir varios puestos del mismo cajón. |
| `station_sale_seq` | Entero consecutivo desde 1 por combinación de turno y puesto. Asignarlo al guardar en forma durable la venta y su envío local. Reintentar conserva tanto la secuencia como el ID. |
| `customer_id` | Entero positivo de `credit_customers.id`, la misma cuenta que ve el celular. Los movimientos de Fiados usan sus IDs existentes. |
| `presentation_id`, `catalog_revision` | Valores opacos de texto de Dulce y Salado. El ID identifica la presentación. La revisión identifica la versión de catálogo aplicada al producir la venta. Se preservan literalmente, incluidos los ceros. |
| `occurred_at`, `received_at`, `business_date` | Hora efectiva informada por el puesto en RFC 3339 con desplazamiento, hora de recepción aceptada por ARCA en UTC y fecha comercial `AAAA-MM-DD`. ARCA conserva la hora de recepción original al reenviar. |

La fecha comercial de un turno es la fecha de apertura aceptada por ARCA en
`America/Argentina/Buenos_Aires`. Una venta recibida tarde o tomada después de
medianoche conserva su hora efectiva y su turno original. Si el turno ya está
cerrado o hay discrepancias de horario, ARCA exige conciliación explícita.
El servidor conserva la secuencia y la procedencia de cada operación.

## Venta y cobro

- Moneda ARS. En el JSON, los importes de entrada son cadenas decimales
  canónicas de hasta 16 dígitos enteros y exactamente dos decimales, como
  `"10000.00"`. Se calculan con `Decimal` y se guardan como numéricos exactos.
  Las entradas monetarias se expresan en positivo salvo el fondo inicial,
  el efectivo contado, el vuelto y los importes de línea, que admiten cero.
  El tipo de movimiento determina el signo. Saldos y arqueos derivados
  conservan todos sus dígitos.
- Una línea `unit` usa unidades enteras positivas por el precio de una
  presentación cerrada. Una línea `weight` usa gramos netos enteros positivos
  por el precio de referencia dividido por su base en gramos. Se redondea cada
  línea al peso entero o al centavo, mitad hacia arriba. Con 150 g a `"100.01"`
  por 100 g la línea resulta `"150.00"` en pesos enteros o `"150.02"` al centavo.
  Mostral cobra en pesos enteros; el centavo queda para ventas anteriores.
  Una línea `open` usa rubro, descripción e importe directo.
  Descripción, precio, cantidad y revisión quedan como se usaron en la venta.
- El total positivo debe ser idéntico a la suma de líneas y al reparto. El
  componente `cash` usa `tendered - change = amount`. Sólo `amount` entra al
  cajón. Se admite un componente de efectivo y uno de fiado por venta.
  Las confirmaciones electrónicas se distinguen por método y referencia.
- Los métodos electrónicos son `transfer`, `debit`, `credit_card` y
  `mercado_pago`. El reparto sólo admite `confirmed` con referencia opaca de
  verificación. ARCA valida la evidencia disponible antes de confirmar, y la
  palabra `confirmed` del puesto por sí sola no acredita un pago. Un intento
  pendiente o incierto queda separado de la venta confirmada. Las
  consultas electrónicas del POS se limitan al cobro Mercado Pago de una venta.
- El componente `on_account` requiere un `customer_id` existente y un importe
  en pesos enteros expresado con `.00`, como la cuenta vigente. La venta mixta
  de `"30000.00"` suma `"10000.00"` de efectivo, `"15000.00"` electrónicos
  confirmados y `"5000.00"` de deuda nueva. La venta vale el total y la cuenta
  incorpora sólo la parte fiada.

### Confirmación de ventas

`POST /sales` exige `sell` y pertenencia al turno. Con
`offline_cash.supports_sale_origin=true`, el puesto puede incluir el
`authorization_id` original en `offline_authorization_id`. Se valida que la sesión
existiera para ese puesto y operador y cubriera la hora de la venta, dentro del
turno. Se siguen verificando los pagos. Sin el indicador, se omite el campo y
rige la sesión actual con la tolerancia de dos minutos o el flujo de fiado
`offline=true`. La fecha comercial sigue siendo la del turno
aunque pasen las 00:00. La secuencia es única por turno y puesto. Si
otro UUID intenta ocupar la misma secuencia, ARCA devuelve `reconciliation_required`.
La comprobación de huecos se hace al cerrar el turno.

Se guarda el reparto original, incluido efectivo entregado y vuelto, con todas
las líneas y la revisión. `GET /sales/{sale_id}` y `GET /operations/{operation_id}`
permiten recuperar el resultado con el mismo puesto, operador y permiso `sell`,
incluso desde una sesión nueva. Se exige además `sell_on_account` para confirmar,
reenviar o recuperar una venta con parte fiada. El precio y el redondeo quedan como se calcularon
al vender. Una revisión posterior se usa sólo en las ventas que la declaran.

Los pagos electrónicos pendientes, inciertos o sin evidencia verificable reciben
`422 electronic_unverified`. La referencia y el estado `confirmed` que declara
el puesto se conservan en su comando local para conciliación. El servidor sólo
devuelve recibo cuando confirma el reparto completo. Los demás métodos
electrónicos y los abonos de Fiados con componente electrónico requieren que
se incorpore su verificador. El envío de ventas tomadas sin conexión usa la
autorización de origen de POS 18.

### QR atendido de Mercado Pago (MOST-46)

**Puesta en marcha**

1. Una persona crea o verifica la tienda y una caja activa de MP por puesto,
   con `config.qr.operating_mode=pdv`, sin `config.qr.url`. Colocá el QR estático
   de cada caja en el puesto correcto. Usá el `external_id` de la caja como
   `external_pos_id`. Dos puestos del mismo cajón físico necesitan cajas MP distintas.
2. Tras el respaldo y ensayo de migración, verificá la revisión `0060_mp_qr_orders`.
   La versión de trabajo parte de `0058_pos_recovery_imports`. Coordinar el orden
   con 0059 antes de publicar. El downgrade elimina la tabla de órdenes y sus claves
   de reintento. Ensayalo únicamente sin cobros pendientes y en una copia.
3. En la configuración privada del servidor verificá `MP_ACCESS_TOKEN` y
   `MP_COLLECTOR_ID` de la cuenta receptora. Configurá las notificaciones
   `order` hacia `/mp/webhook` con el secreto de firma `MP_WEBHOOK_SECRET`.
   El sondeo verifica el pago aunque se pierda el aviso.
4. Definí `MP_QR_POS=POS1=ARCADYSPOS1,POS3=ARCADYSPOS3` (ejemplo ficticio)
   y `MP_QR_ENABLED=true` (por defecto `false`). Para la clave de la izquierda
   usá preferentemente el `station_id` de la sesión en minúsculas sin guiones.
   También se acepta el nombre exacto del puesto si es alfanumérico como `POS1`.
   Las claves de 32 dígitos hexadecimales en minúsculas se reservan para UUID.
   Usá una sola clave por puesto. Los dos lados admiten de 1 a 40 letras ASCII
   o números, sin duplicados. Un mapa inválido desactiva QR. Reiniciá el servicio
   para releerlo y comprobá `status` en cada puesto. Terminá las órdenes pendientes
   antes de cambiar la cuenta, reasignar cajas o desactivar la función.

**Operación con permiso `sell`**

- Consultá `/payments/qr/status` con puesto y operador. No contacta a MP.
  Con 404 (servidor anterior) o `enabled=false` seguí con la carga manual.
  Mostrá `reason` si viene informado. El alta deshabilitada da `503 qr_unavailable`.
- Con el turno abierto guardá primero el UUID v4 de Mostral. Enviá `request_id`,
  `shift_id` y `amount` positivo en ARS, por ejemplo `"1234.00"`. Un 404 al
  consultar permite repetir el alta idéntica. Otro puesto recibe 404 al leer
  o cancelar. Cambiar puesto, turno o importe en un reenvío da
  `409 idempotency_conflict`. El operador original queda registrado.
- Consultá cada dos segundos con el mismo UUID. `creating` indica creación
  incierta. ArcaDyS repite el POST con el mismo cuerpo, referencia externa y
  clave de idempotencia. Un corte, 5xx, 409 o 423 conserva
  la incertidumbre. Un 401, 403 o 429 da `failed` si es el primer intento, porque
  MP no creó nada; después de un intento incierto conserva la incertidumbre.
  Revisá credenciales y permisos en 401/403 y esperá en 429.
  Al llegar a 23 h 55 min sin ID de MP se pide revisión humana para evitar
  reintentos fuera de la ventana de 24 h. Un rechazo de alta definitivo
  (400, 402, 404, 410 o 422) da `failed`.
- En `waiting` el cliente puede escanear. Los cinco minutos de validez
  (`PT5M`) se cuentan desde la creación en MP. `expires_at` es informativo.
  Cancelar usa otra clave estable. Si MP responde 409 se consulta la orden.
  Mirá siempre el estado devuelto. Sólo MP confirma `canceled` o `expired`.
- En `verifying` el pago se concilia por el inbox. Sólo `approved` habilita
  usar `reference` como `confirmation_reference` de la venta. Si ya se vinculó,
  recuperá el recibo con el UUID original de venta. Se conserva el control de
  uso único de la referencia. Una devolución posterior se refleja como `review`.
- `409 qr_busy` indica una reserva vigente. Antes de responder se intenta
  actualizar la orden previa respetando el intervalo de consulta. En `review`
  frená y conciliá con un responsable por referencia externa, cuenta, caja e
  importe en MP y en ArcaDyS. Una discrepancia antes de aprobar conserva
  la reserva. ArcaDyS vuelve a mirarla en MP cada minuto y se corrige sola si MP
  ya devuelve datos coherentes. Si no, una persona la concilia en MP y la cierra
  desde la consola con `python -m app.manage_mostral_pos close-qr UUID --by … --note …`.
  Se niega durante los primeros diez minutos o si el pago figura acreditado.
  Cerrarla libera el puesto y no devuelve dinero ni anula nada en MP.

**Simulador**. En desarrollo con `INTEGRATIONS_MODE=mock`, habilitá el mapa
con puestos ficticios. `MP_QR_MOCK=paid` aprueba al consultar, `waiting`
permite cancelar, `expired` vence al consultar, `timeout` pierde la primera
respuesta de alta y `race` paga al cancelar. Usá una solicitud nueva en cada
escenario y esperá dos segundos entre consultas. Los pagos `SIM-QR-…` pasan
por las mismas validaciones de la venta. Nunca se necesitan credenciales reales.

### Mercado Pago y facturación

1. Con `sell`, consultar el pago por su ID canónico de MP (el ID del pago
   acreditado) y el importe de su componente. ARCA lee el resultado del inbox.
   `unknown` indica evidencia ausente o ambigua, `mismatch` un importe o moneda
   distintos, y `linked` un pago ya asociado a una venta. Para los demás casos
   se devuelve el estado canónico, incluidos `pending`, `rejected` y `approved`.
   Los IDs `SIM-…` corresponden al simulador local.
2. Enviar el ID como `confirmation_reference` con método `mercado_pago`.
   ARCA confirma sólo cobros aprobados en ARS por el importe completo de cada
   componente. Otro UUID de venta que use un pago ya vinculado recibe
   `409 reconciliation_required`. El mismo UUID recupera su recibo. Para una
   venta ya confirmada, consultar `/payments` para leer el estado posterior
   de sus cobros MP. El snapshot comercial conserva lo aceptado al vender.
   Un abono de Fiados con `mercado_pago` pasa el mismo control y queda vinculado
   a su acreditación. Esos pagos no se sugieren en la venta del día, porque el
   fiado ya se contó al venderse.
3. Una venta confirmada parte de `not_requested`. Con `sell` y `bill_sale`,
   el puesto que la registró y su operador pueden pedir una Factura C por el
   total de la venta con `POST /invoice` bajo su ruta de venta. Se conserva el
   detalle comercial en la venta. El comprobante usa la configuración fiscal
   vigente de ARCA. Los pagos MP vinculados a ventas quedan fuera de la
   selección general de pagos para facturar. Un cobro que ya tenía una
   reserva o factura anterior requiere revisión y devuelve `409 billing_conflict`.
4. Ante desconexión o respuesta perdida, volver a consultar `GET /invoice` bajo
   la ruta de la venta. `queued` y `sending` indican trabajo pendiente o en
   curso. `uncertain` requiere `POST /invoice/recover` sobre la misma venta para
   consultar a ARCA (`check_queued`). `prepared` y `rejected` requieren revisar
   el mensaje. Un reintento explícito usa `POST /invoice/retry` (`retry_queued`)
   con la misma solicitud. Si hubo un posible envío, el worker consulta antes
   de reenviar el número y payload ya guardados.
5. Con `authorized`, descargar `pdf_path` con las credenciales del puesto y
   operador de la venta. La descarga se puede repetir si falla. El PDF se
   genera a partir del comprobante y snapshot fiscal guardados. Una sesión
   nueva del mismo operador en el puesto conserva acceso. Las ventas con
   componente fiado requieren además `sell_on_account` en estas rutas.

Las devoluciones de MP actualizan su estado sin alterar la venta. El pago, la
venta, la solicitud fiscal y el comprobante mantienen sus identidades propias.

### Anulaciones y devoluciones

- `void_sale` autoriza la corrección en un turno activo del puesto. La sesión
  y el comando identifican al operador responsable. Una venta de un turno
  anterior se corrige en el turno actual y conserva su arqueo original. El
  operador que registró la venta también puede consultar sus correcciones con
  los permisos de lectura de esa venta.
- Con `kind: "void"` se corrigen todas las líneas de una venta que todavía no
  tiene correcciones. Con `kind: "return"` se corrigen una o varias líneas con
  saldo. `line_no` y `payment_no` empiezan en uno según el orden del snapshot.
  `quantity` se expresa en unidades, gramos netos o 1 para una línea abierta.
  ARCA calcula el importe con el precio original. En un pesable descuenta la
  diferencia del valor acumulado redondeado antes y después de la devolución,
  con el mismo redondeo de la línea: al peso si su importe es entero y al
  centavo si no. La devolución que completa la línea usa su importe original.
  Con 150 g a $100,01 por 100 g cobrados $150,02, tres devoluciones de 50 g
  suman $150,02.
- El reparto de `allocations` suma el importe calculado. El saldo disponible
  se valida por línea y por componente de cobro, bajo bloqueo de la venta. Una
  asignación de efectivo registra la salida en el turno actual. Mercado Pago
  exige evidencia local del reintegro acumulado del pago canónico. ARCA lee
  el importe que ya recibió su inbox. El puesto puede consultar y reintentar
  el mismo UUID si falta la acreditación del reintegro.
- La asignación de la parte fiada usa pesos enteros. Sin `credit_payment_id`
  reduce la deuda vigente. Con `credit_payment_id` referencia el UUID de un
  abono POS previo en efectivo de la misma cuenta y registra la devolución de
  la parte ya cobrada. ARCA valida el efectivo disponible de ese abono, incluso
  si se usó en otra corrección. El operador identifica expresamente el abono.
  Otros medios de reintegro requieren conciliación. Fiados web muestra
  «Devolución Mostral» y el diario v1 la devuelve como `reversal` con su venta.
- Si existe una solicitud fiscal en curso, se recupera primero su resultado.
  Cuando hay comprobantes asociados, la corrección conserva sus referencias y
  marca `fiscal_review_required` para revisión. Una venta corregida se bloquea
  para emisión por el importe original desde el POS. Las emisiones existentes
  conservan su comprobante y acceso al PDF.
- `GET /operations/{operation_id}` recupera el recibo de la corrección. Otro
  UUID debe respetar el saldo restante. El historial devuelve hasta 25
  correcciones por página y conserva los datos originales junto a los
  importes, la solicitud fiscal, el turno y el motivo de cada ajuste.

## Caja y Fiados

- Cada cajón tiene un turno abierto y un fondo común, incluso con dos puestos.
  ARCA fija el conjunto de puestos al abrir el turno. Una apertura incompatible
  recibe `409 shift_conflict`. El puesto consulta el turno del cajón con
  `GET /session`. Abrir el turno requiere `open_cash`. Los ingresos y retiros
  requieren `move_cash` y un motivo con texto. `GET /cash-shifts/{shift_id}`
  exige pertenencia al turno y alguno de `sell`, `open_cash`, `move_cash`,
  `close_cash` o `collect_credit`. `GET /operations/{operation_id}` exige el puesto, operador y
  permiso de la operación original. Se puede recuperar desde una sesión nueva.
- Un retiro con `expense_id` enlaza un egreso vigente de Gestión del mismo
  importe exacto. Si falta, es una venta, está dado de baja, difiere en importe
  o tiene otro retiro vinculado, ARCA devuelve `409 reconciliation_required`.
  La referencia es única entre cajones. Al modificar el importe desde Gestión
  con la caja abierta se actualiza el retiro vinculado. Anular cualquiera de
  los dos desactiva ambos. Con el turno cerrado quedan bloqueados.
- El esperado suma fondo, ventas en efectivo, cobranzas de deuda en efectivo
  e ingresos. Resta retiros y los reintegros en efectivo cuando se incorporen.
  El arqueo devuelve efectivo contado y `difference = counted_cash - expected_cash`.
  Mientras el turno esté abierto, contado y diferencia son `null`.
- `expected_cash` incluye fondo, ingresos, retiros manuales y efectivo neto
  de ventas y abonos confirmados. Si el retiro deja un esperado
  negativo, el signo queda visible para conciliar.
- Una venta fiada confirma juntos el snapshot, el reparto, su efectivo neto
  y el movimiento de Fiados que corresponda. ARCA serializa el cambio de
  saldo por cuenta y conserva el vínculo con la venta. Un abono posterior
  debita la deuda y sólo suma al cajón su parte en efectivo. Se valida que el
  saldo alcance y que el total del abono sea entero. El abono es cobranza y no
  aparece como otra venta. Los movimientos vinculados al POS se corrigen
  mediante operaciones trazables, conservando su origen.
- Con LAN caída, Mostral podrá guardar efectivo con turno autorizado, última
  revisión válida y su secuencia local. Se verifica la autorización al
  sincronizar. Fiados admite carga diferida con efectivo. Las confirmaciones
  electrónicas requieren conexión.

### Pagos a proveedores y gastos del local

Cualquier operador autenticado puede usar estas rutas del puesto. Los
comandos llevan su propio UUID y devuelven un recibo con 201 o con 200 al
repetir el mismo contenido. Los ejemplos están en el contrato v1.

| Ruta | Datos |
| --- | --- |
| `GET /suppliers` | Proveedores activos con ID, nombre y alias, versión del contenido y hora de consulta. |
| `POST /suppliers` | `CreateSupplierCommand`. Resuelve el nombre normalizado a un único ID numérico. Un proveedor archivado requiere revisión. |
| `GET /supplier-payments` | Turno abierto del puesto, pagos activos y anulados. El esperado se entrega solo con acceso a la consulta de caja. |
| `POST /supplier-payments` | `SupplierPaymentCommand`. Usa el ID numérico del proveedor, el UUID de su alta ya recibida desde el mismo puesto o `null` para un gasto del local. |
| `GET /supplier-payments/history` | Pagos de todos los puestos y turnos, del más nuevo al más viejo, de a 50. `next_cursor` se envía como `before` para seguir. |
| `POST /supplier-payments/correct` | `CorrectPaymentCommand`. Los datos completos del pago corregido, con `payment_id` y el `shift_id` del turno del pago, abierto o cerrado. |
| `POST /supplier-payments/void` | `VoidPaymentCommand`. El campo `payment_id` identifica el pago original y, en efectivo, su retiro. El turno puede estar cerrado. |

El egreso usa la fecha comercial del turno y la operación conserva puesto
y operador. Se exige importe positivo en pesos enteros, factura (`white`) o
remito (`black`) y un único medio. Sólo `cash` genera retiro. Los otros
medios registran el pago informado. El comando no ejecuta transferencias.

Mostral guarda localmente el último listado y los comandos pendientes. Al
volver a conectar reenvía con el mismo puesto y operador, primero el alta
y después el pago. Un rechazo queda para revisión. La preparación cuenta
pagos y anulaciones pendientes. Un pago confirmado no se reactiva al reenviarlo.

Cualquier operador puede corregir o anular cualquier pago, sin límite de
tiempo. Con el turno abierto también se ajusta el retiro de efectivo. Con el
turno cerrado cambia sólo el egreso: el retiro y el arqueo confirmado se
conservan, y la página del turno muestra la diferencia. Un pago anulado no se
corrige.

### Confirmación por puesto y arqueo

1. Cada puesto pausa la operación del turno para el cierre y reporta su estado
   con `POST /cash-shifts/{shift_id}/checkpoints` desde su propia sesión de caja.
   `last_sale_seq` es la última secuencia asignada localmente, o 0 si no vendió.
   `pending_operations` cuenta toda operación del turno todavía sin recibo, incluso
   resultados inciertos. El recibo confirma el registro del estado. Cuando cambie
   ese estado, se envía otro comando con UUID nuevo. Una venta, abono o movimiento
   posterior confirmado por ARCA invalida el reporte vigente de ese puesto.
2. El operador con `close_cash` consulta `/report` desde un puesto del turno. Cada
   puesto informa `confirmed_sale_seq` cuando declaró cero pendientes y coincide
   con la secuencia central, que debe ser consecutiva desde 1. El valor `null`
   requiere revisar pendientes, huecos o falta de confirmación, incluso si ese
   puesto nunca vendió. El cliente mantiene pausada la caja local durante el arqueo.
3. Con todos confirmados, el operador envía `CloseShiftCommand` con el efectivo
   contado y el conjunto exacto de puestos y secuencias. El servidor verifica
   de nuevo bajo el bloqueo del turno. Ante `409 reconciliation_required`, consultar
   el reporte, resolver el pendiente y confirmar nuevamente. Un arqueo previo
   devuelve `409 shift_conflict` para un ID distinto. Para pérdida de respuesta,
   recuperar el recibo original como en las demás operaciones.

El reporte detalla ventas, efectivo, electrónicos, deuda nueva, abonos, ingresos y
retiros. `supplier_withdrawals` es la porción de retiros que ya está vinculada a
un egreso de Gestión. Los electrónicos aparecen por separado en ventas y en
cobros de deuda. `voids`, `returns`, `cash_refunds`, `mp_refunds` y
`debt_reductions` muestran las compensaciones del turno. `sales_net` resta
las anulaciones y devoluciones de ese turno, y el efectivo esperado resta sus
reintegros en efectivo. La web administradora muestra **Caja Mostral** con el
listado de turnos y su detalle adaptable a móvil.

El parámetro opcional `?detail=true` de `/cash-shifts/{shift_id}/report`
agrega `closing`. Incluye tickets y ventas brutas por medio y puesto,
cobranzas por medio, movimientos, pagos sin retiro y correcciones.
Cada venta mixta cuenta una vez. El arqueo suma fondo, efectivo de ventas
al cierre (`cash_sales - late_cash`), cobros de fiado en efectivo e ingresos.
Resta retiros vigentes y reintegros en efectivo. El reporte sin el parámetro
conserva el formato anterior.

### Conciliación con el turno abierto

Ante `409 reconciliation_required` se guarda el comando sin confirmar la venta.
En **Caja Mostral**, abrí el turno y compará el ID y el ticket con el puesto.
La confirmación exige motivo y registra al administrador. El servidor bloquea
el ID y el turno, consulta el registro anterior y compara la huella. Si se
confirma antes del cierre, el efectivo y la secuencia se incorporan al arqueo.
Volvé a preparar el puesto después de recuperar el recibo y el detalle.

En Historial, **Volver a enviar** permite recuperar una revisión anterior
o volver a verificar una acreditación de MP rechazada. Se consulta el ID
original y sólo se reenvía el mismo comando ante `404 not_found`. Si el cobro
ya tiene otra vinculación, revisá el caso sin cargar una venta nueva.

### Cierre excepcional por pérdida de un puesto

Prepará los demás puestos. Un administrador puede elegir el puesto perdido
en el turno abierto, ingresar última secuencia conocida, efectivo contado
y motivo, y confirmar la revocación. Se conservan el responsable, el conteo
y el esperado para calcular la diferencia. La misma transacción revoca
el acceso y las sesiones y quita el puesto de futuros turnos del cajón.
Si se recupera el equipo, renová la credencial del mismo puesto desde un
equipo seguro y usá el operador original para consultar los pendientes.
Las ventas recuperadas del cierre excepcional, incluidos los fiados sin
conexión, requieren conciliación tardía. El puesto requiere una nueva
asignación antes de participar en otro turno.

### Venta recibida después del cierre

Salvo los fiados con `offline=true` tras un cierre ordinario, un nuevo envío válido para un turno cerrado devuelve `409 reconciliation_required`
y guarda el comando completo como caso pendiente, con el mismo UUID. Mostral
conserva su mensaje original. Aún no existe un recibo de venta. En **Caja Mostral**,
una cuenta administradora revisa hora, puesto, operador, secuencia, líneas y cobro.
Confirmar con un motivo incorpora la venta al turno original si su hora corresponde
al turno, la secuencia está libre y su reparto sigue siendo válido. Un conflicto
de hora, secuencia o cobro conserva el caso para revisión. La aprobación guarda
la resolución y emite el recibo comercial con el UUID original. Mostral puede
recuperarlo por `GET /operations/{operation_id}` o reenviar el comando original.

`late_sales` y `late_cash` identifican la parte conciliada que ya integra las ventas
del turno. El efectivo esperado, contado y diferencia del arqueo quedan congelados
al cerrar. Las secuencias de `/report` muestran las verificadas en ese arqueo.

### Cuentas y movimientos de Fiados

- Las tres consultas requieren `read_credit`. La búsqueda devuelve cuentas por ID
  ascendente, incluidas las saldadas. `q` admite hasta 150 caracteres y combina
  términos parciales de nombre, alias o dígitos consecutivos del celular local.
  Los términos se comparan sin tildes ni distinción de mayúsculas. Los homónimos
  aparecen cada uno con su `customer_id`, alias y celular si fue registrado.
- La ficha devuelve el saldo vigente en pesos, con `.00`, y la versión de la
  cuenta. Los movimientos aparecen por secuencia descendente, con todos los
  períodos vigentes e incorporaciones de saldo anterior ya revisadas. La baja
  lógica se excluye del saldo y de esta lista. Los originales de Fiados
  anteriores y sus vínculos siguen disponibles para revisión en la web. Campos
  `operation_id` y `sale_id` son `null` para los movimientos ajenos al POS.
  La compra fiada registra ambos campos. El abono POS devuelve su
  `operation_id` y deja `sale_id` vacío.
- Las listas devuelven hasta 25 elementos. Para seguir, copiar `next_cursor`
  exactamente y mantener el mismo filtro o ID de cuenta. Un cursor inválido
  devuelve `422 invalid_request`. Las consultas leen los datos vigentes al
  momento de cada página.
- `POST /credit-customers` requiere `create_credit_customer`. Guardar el
  `operation_id` del comando. El `resource_id` del recibo es el entero de la
  cuenta que se abre también en la web. Alta y recibo se guardan juntos. El
  mismo puesto y operador, con el permiso vigente, pueden recuperar el recibo
  con `GET /operations/{operation_id}` desde otra sesión.
- En línea, una posible coincidencia de nombre o un celular ya registrado produce
  `409 customer_conflict`. Con `read_credit`, consultar las cuentas y confirmar
  el ID correcto. Si se confirma que se trata de otra persona, usar el alta con
  revisión de coincidencias de la web. El contrato v1 mantiene el alta mínima
  y la decisión explícita de homonimia en la web.

- `POST /credit-customers/{customer_id}/payments` requiere `collect_credit`,
  el ID de cuenta de la ruta y del cuerpo iguales y un turno del puesto vigente al operar.
  Usa la fecha comercial de ese turno. Un pago mayor que el saldo vigente
  devuelve `422 insufficient_balance`. Un pago del saldo completo salda la cuenta.
  El `resource_id` del recibo es el ID entero del movimiento de Fiados. El
  puesto y operador originales pueden recuperar el recibo o reenviar el comando.
- La web muestra el origen Mostral POS en las filas vinculadas. La edición,
  baja y anulación manual de esas filas se rechazan para preservar el vínculo.
  El circuito de corrección de ventas está previsto en ARCA-60.

### Fiados sin conexión

El listado paginado con `q` vacío permite copiar todas las cuentas con saldo.
El booleano opcional `offline` vale falso por defecto. Se omite al serializar
ese valor para mantener las huellas de los comandos anteriores.

- Alta diferida con `offline=true`. El UUID local se envía como `operation_id`.
  Se reutiliza ante cortes y el recibo asocia el UUID al `resource_id` entero
  que se usa en los movimientos. Un celular coincidente marca la nueva cuenta
  para revisión sin fusionarla con otra.
- Venta con `on_account` o abono con `offline=true`. Sólo se admite efectivo
  como medio adicional. Se validan los permisos actuales y el puesto original.
  La fecha y hora deben corresponder al turno original, aunque la sesión haya
  cambiado. Se conserva el día comercial del turno y se marca el movimiento.
  Si el turno ya cerró se mantiene el arqueo y la venta integra `late_sales`.
- El límite opcional se configura en pesos enteros en la ficha web. Una compra
  POS en línea que lo supera devuelve `422 invalid_request`. En carga diferida,
  la cuenta se bloquea al sumar y se marca el exceso sin rechazar la compra.

Los ejemplos `credit_lookup`, `credit_movements`, `credit_customer_creation`
y `credit_payment` muestran consultas, altas y abonos.
[Ejemplos ficticios](../contracts/mostral_pos/v1/examples.json)

## Confirmación, errores y reintentos

Al cobrar o registrar una operación, Mostral conserva el ID y el mensaje
original. ARCA comprueba autorización y serializa por ID. La recepción,
el resultado y todos los efectos propios quedan en una sola transacción.
El primer éxito devuelve `201` y `Receipt`. Una repetición idéntica devuelve
`200` con el mismo recibo, incluso si el catálogo o el turno cambiaron.

La huella incluye tipo de operación y contenido validado completo, con claves
de objetos ordenadas, listas en orden original, valores opcionales con su
default y timestamps normalizados al mismo instante UTC. Se conservan cadenas
e importes canónicos. La autorización se verifica en cada consulta o reenvío.
Con un mismo ID y contenido distinto se devuelve `409 operation_id_conflict`
y se conserva el resultado original.

Ante respuesta perdida, primero consultar `GET /operations/{operation_id}`.
Con `200` confirmar localmente usando el recibo. Con `404`, la operación puede
seguir en vuelo. Reenviar sólo el mismo comando con el mismo ID y espera
creciente. Los errores transitorios conservan la operación en cola. Los errores
definitivos detienen el reenvío para revisión. Corregir un comando requiere
resolver antes si la operación original se confirmó y si ya hubo un cobro.
El reenvío de un registro nunca vuelve a cobrar ni vuelve a emitir una factura.

| HTTP | Códigos de `Error` | Acción de Mostral |
| --- | --- | --- |
| 401 / 403 | `authentication_required` / `forbidden` | Recuperar acceso autorizado antes de continuar. |
| 404 | `not_found` | Consultar o reenviar el mismo ID según el paso de recuperación. Si falta una cuenta o turno, revisar la referencia. |
| 409 | `operation_in_progress` | Consultar por ID y reintentar con el mismo contenido. |
| 409 | `operation_id_conflict`, `shift_conflict`, `reconciliation_required`, `customer_conflict` | Conservar el mensaje original y resolver el conflicto con el dato central. |
| 422 | `invalid_request` o código de validación del modelo, como `payment_total_mismatch`, `insufficient_balance` o `electronic_unverified` | Revisar el mensaje y el estado del cobro antes de iniciar una corrección. |
| 503 | `temporarily_unavailable` | Recuperar por ID con espera creciente. |

`message` es informativo. El cliente decide por HTTP y `code`, y también
trata timeout o corte de conexión como resultado incierto. Las operaciones
rechazadas carecen de efectos monetarios. La venta con `reconciliation_required` conserva un caso
pendiente de conciliación. La búsqueda por ID sólo expone
recibos accesibles al solicitante.

## Avisos de faltantes

El operador necesita `report_shortage`. Envía su puesto, operador, UUID,
hora y el `presentation_id` de Dulce y Salado. Es el `id` de la ficha que
entrega el catálogo privado, como texto decimal canónico. Cada ID ya representa
una presentación distinta. El aviso admite `quantity` opcional como decimal
positivo de hasta 9 enteros y 3 decimales y `notes` de hasta 1.000 caracteres.

ARCA usa su copia comercial de Faltantes. Si acaba de crearse una ficha y
falta en esa copia, ARCA puede traer su detalle por el mismo acceso de
lectura a Dulce y Salado. Una ficha ausente devuelve `404 not_found`. Un fallo
de conexión devuelve `503 temporarily_unavailable`. Una ficha archivada,
retirada o con categoría inactiva no admite un faltante nuevo y responde
`409 product_unavailable`. Los insumos administrativos se crean y gestionan
en la web de Faltantes.

Cuando hay un faltante pendiente o pedido se devuelve el mismo
`receipt.resource_id`, con su cantidad vigente. Cada aviso nuevo tiene un
recibo propio (`201`) y reenviar su UUID y comando recupera ese recibo
(`200`). `status` y `order_id` informan si ya se pidió. En una ficha sin
proveedor se permite avisar y `has_supplier` queda en `false`. La web
comparte el mismo faltante y conserva proveedores, observaciones y pedidos.
El estado se actualiza al consultar o reenviar un aviso. Si el faltante
original ya se recibió o canceló, su aviso sigue referenciándolo y no abre
uno nuevo. El puesto y operador originales pueden recuperarlo tras renovar
la sesión.

## Límites con las funciones actuales

| Función | Relación con el contrato |
| --- | --- |
| Fiados | Reutiliza `credit_customers`, `credit_movements` y el cálculo central. El alta comparte la validación de personas y la transacción del recibo POS. Conserva vínculos y fuentes heredadas. [Fiados](FIADOS.md) |
| Gestión | El cierre manual diario conserva totales y procedencia. Un turno POS registra operaciones propias. Los egresos relacionados usan referencias para facilitar la conciliación. [Gestión](GESTION.md) |
| Mercado Pago | El recibo comercial conserva la referencia informada. El vínculo se guarda con la venta y usa la identidad operativa de MP y su estado canónico, excluyendo ambigüedades históricas. [Mercado Pago](MERCADO_PAGO.md) |
| Facturación | La operación fiscal se solicita por separado y usa la recuperación existente de solicitudes, reservas y resultados inciertos. Confirmar indicador electrónico o venta no dispara emisión. [Arquitectura](ARQUITECTURA.md#flujos-fiscales) |
| Faltantes | El aviso POS usa la misma ficha comercial, necesidad, asociación de proveedores y pedido que la web. [Faltantes](FALTANTES.md) |
| Pedido web | La solicitud del catálogo público tiene su propia identidad y finalidad. Su creación, pausa o cancelación carece de efectos de venta, caja, Fiados y facturación. |

## Pruebas reproducibles

```powershell
docker compose -f docker-compose.test.yml run --build --rm test
docker compose -f docker-compose.test.yml run --rm --no-deps test python -m unittest discover -s tests -p test_mostral_pos_contract.py -v
```

La suite del contrato valida el esquema publicado, los comandos y respuestas de
ejemplo, los repartos, la deuda, el arqueo compartido y el redondeo. El doble de
prueba conserva el recibo al perder la respuesta, permite recuperarlo por ID,
acepta diez reenvíos idénticos y rechaza el mismo ID con otro contenido. El
doble funciona en memoria. `tests/test_mostral_pos_cash.py` ejercita los endpoints
de caja con PostgreSQL descartable, aperturas y movimientos simultáneos,
permisos, doble envío, cambio de día y egresos existentes.
`tests/test_mostral_pos_sales.py` prueba el guardado y la recuperación de ventas
contra PostgreSQL, con peticiones simultáneas, conflictos, fallo intermedio y
reversión, cambio de revisión de catálogo y conciliación del efectivo neto.
`tests/test_mostral_pos_credits.py` verifica dos puestos, saldo compartido con
Fiados web después de un pago parcial, homónimos, búsqueda y páginas, permisos,
recepción simultánea, reversión de fallos y conservación de vínculos históricos.
`tests/test_mostral_pos_credit_payments.py` prueba compras y abonos concurrentes,
recuperación de recibos, reparto mixto con evidencia simulada, efectivo esperado,
reversión de fallos y protección de los movimientos vinculados al POS.
`tests/test_mostral_pos_close.py` verifica arqueo por cajón, puestos sin conexión,
secuencias incompletas, colas pendientes, dos cierres concurrentes, reporte por
operador, acceso administrativo, CSRF y conciliación explícita de una venta tardía.
`tests/test_mostral_pos_billing.py` reproduce evidencia MP pendiente, rechazada y
repetida, vínculo único, emisión fiscal concurrente, respuesta perdida después
del CAE simulado, reconexión, recuperación del PDF y devolución tardía.
`tests/test_mostral_pos_corrections.py` prueba una devolución pesada en tres
partes, reparto mixto, reintegro de un abono de Fiados, concurrencia, recuperación
del recibo, arqueo original y preservación del comprobante fiscal simulado.
`tests/test_mostral_pos_restock.py` prueba dos puestos y la web al registrar
la misma presentación, un pedido existente, una ficha retirada, un nuevo
detalle de catálogo, permisos y recuperación de recibos.

Para regenerar el esquema a partir de los modelos en el contenedor, ejecutar
primero `docker compose -f docker-compose.test.yml build test`, y luego
`docker compose -f docker-compose.test.yml run --rm --no-deps test python -m contracts.mostral_pos.v1.models`.
Guardar su salida estándar UTF-8 en `contracts/mostral_pos/v1/schema.json`.
