# ARCA DYS

Sistema personal para facturación sencilla y control del negocio en Raspberry Pi 5.
FastAPI, SQLAlchemy, Jinja2, PostgreSQL 17 y Docker Compose.

Facturación recuperable, cobros MP idempotentes, configuración, gestión/proveedores,
faltantes y pedidos, carga inicial por consola desde JSON y dashboard. La aplicación de la Raspberry no
se despliega ni se modifica automáticamente al publicar en GitHub.

## Probar en Windows 11 sin ARCA ni Mercado Pago

Requisito: Docker Desktop iniciado con contenedores Linux. En PowerShell, desde
esta carpeta:

```powershell
docker compose -f docker-compose.dev.yml up --build -d
```

Abrir **http://localhost:8001** sin login para Facturación, Gestión, Resumen, Sueldos, Fiados y Faltantes.
Para Pruebas y administración, ingresar con **admin / pruebas-locales**,
cuenta exclusiva del entorno simulado. Cargar pagos ficticios y recorrer Facturación,
selección de uno o varios pagos y descarga del PDF simulado. No requiere .env,
certificados, tokens, NGROK ni un pago real. Los comprobantes dicen SIN VALIDEZ FISCAL.
El importe del cargador es el de un pago ficticio. Para una factura independiente,
usar **Factura por importe**, revisar el importe y confirmar. No crea otro ingreso.
En **Gestión** registrar efectivo y Mercado Pago del día (MP sugerido editable),
y egresos En Blanco/En Negro. **Sueldos** registra pagos de Francisco/Juan Cruz;
**Fiados** lleva una cuenta por persona, con compras, pagos parciales y saldo.
La opción A está desplegada desde el 21/11/2026 y tiene desarrollo separado; ver el
[entorno aislado de Fiados](docs/FIADOS.md) para probarla con ejemplos ficticios
sin usar el volumen de desarrollo anterior. En **Resumen** consultar por
día/período/mes/año, ventas por medio, sueldos por empleado y Ganancia después de
egresos y sueldos. Exportar Excel conserva las seis columnas originales y añade
hojas Ventas y Sueldos. La carga inicial de Gestión se hace por consola.

La carga inicial de los tres JSON corregidos se ejecuta una sola vez por base:

```powershell
docker compose -f docker-compose.dev.yml run --rm --no-deps fastapi python -m scripts.import_business_json --directory /app/data/private/importacion_negocio/normalizados
docker compose -f docker-compose.dev.yml run --rm --no-deps fastapi python -m scripts.import_business_json --directory /app/data/private/importacion_negocio/normalizados --apply
```

El primer comando valida sin escribir; el segundo inserta todo en una transacción.
Repetir los mismos archivos no duplica datos. Los JSON privados no se publican en
GitHub ni se incluyen en las imágenes. Ver [preparación y comandos para Raspberry](docs/IMPORTACION_JSON.md).

```powershell
docker compose -f docker-compose.dev.yml stop
docker compose -f docker-compose.dev.yml up -d
```

El volumen de desarrollo conserva solo datos locales. No usar down --volumes
para detenerlo. No comparte /mnt ni la base de la Raspberry.

## Ejecutar las pruebas

```powershell
docker compose -f docker-compose.test.yml run --build --rm test
docker compose -f docker-compose.test.yml --profile backup-test run --rm backup-test
docker compose -f docker-compose.test.yml down --volumes --remove-orphans
```

La suite usa PostgreSQL descartable y red interna. No necesita secretos de GitHub.
La segunda prueba verifica backup custom, checksum y restauración de datos ficticios.

## Documentación

- [Acceso privado y webhook público](docs/ACCESO_PRIVADO.md): ngrok restringido y sesiones HTTP privadas explícitas.

- [Reglas para Codex](AGENTS.md): autonomía, push directo y prohibición de pruebas productivas.
- [Alcance definitivo](docs/ALCANCE.md): decisiones, exclusiones y requisitos.
- [Seguimiento vigente en Lific](http://127.0.0.1:3456/ARCA/overview): pendientes, avance y próxima acción.
- [Historial de hitos](docs/ROADMAP.md) y [registro de evidencia](docs/EXECUTION_STATUS.md).
- [Arquitectura y revisión de campos](docs/ARQUITECTURA.md).
- [Pruebas](docs/TESTING.md) y [guía de uso local](docs/GUIA_USUARIO.md).
- [Versionado, backup y operación](docs/DATOS_Y_OPERACION.md).
- [Acceso, configuración y PDF](docs/ACCESO_Y_COMPROBANTES.md).
- [Contratos y operación MP](docs/MERCADO_PAGO.md).
- [Transición de históricos MP repetidos](docs/MIGRACION_MP_LEGACY.md): ensayo
  aislado, conservación íntegra y puente explícito hasta 0013_mp_identity.
- [Gestión y proveedores](docs/GESTION.md), [importación por consola](docs/IMPORTACION_JSON.md)
  y [métricas](docs/METRICAS.md).
- [Fiados por persona](docs/FIADOS.md): opción A, búsqueda sin tildes,
  importes enteros, edición/baja trazables, celular/WhatsApp y revisión humana de los registros anteriores.
- [Faltantes y pedidos a proveedores](docs/FALTANTES.md): alta rápida, asociaciones, recepción, historial y copia local del catálogo.
- **Vencimientos** (`/vencimientos`, admin y operador con sesión iniciada). Buscá por nombre o código,
  elegí la presentación y revisá los abiertos. Usá **Cargar fecha** y **Guardar**. Si indicás cantidad,
  completá la unidad. Para seguir con la misma ficha, elegí **Otro lote**. Tocá una franja para filtrar
  y volvé a tocarla para quitar el filtro. **Cerrar** registra el motivo sin descontar stock.
  En **Lote, cantidad y otros datos** elegí de 1 a 365 días de anticipación. Vacío equivale a 30.
  El contador y **En aviso** usan el plazo de cada lote, incluidos los vencidos. Las franjas
  visuales siguen en 7, 15 y 30 días. La consulta de Mostral conserva su propio plazo.
  **Ver vencimientos** abre todos los controles del contador. Los avisos vistos se recuerdan
  por cuenta en este navegador. Si borrás los datos del sitio, volverán a aparecer.
  En **Precios de pedidos**, abrí un pedido guardado y elegí **Cargar vencimientos**.
  Guardá cada fecha por separado. Lote y cantidad son opcionales. La cantidad usa la unidad
  del renglón. Podés marcar **No llegó** o **No vence** y volver después. Para vincular una
  ficha, el administrador revisa la propuesta de precio desde el pedido.
  **Escanear código** requiere HTTPS y permiso de cámara. También podés escribirlo.
  **Compartir resumen** muestra todos los abiertos en aviso, incluidos los vencidos,
  sin filtros. Elegí WhatsApp o el menú de compartir y confirmá el envío en la aplicación.
- [Listas CSV de proveedores](docs/LISTAS_PROVEEDORES.md): carga privada, descarga programada, validación e historial de originales.
- [Validación ARM y operación](docs/OPERACION_RASPBERRY.md).
- [PWA y HTTPS en la LAN](docs/PWA_LAN.md).
- [Tecnologías y configuración](docs/TECNOLOGIAS_Y_CONFIGURACION.md): función,
  implementación, variables, redes, volúmenes y servicios opcionales.

## Producción

`docker-compose.prod.yml` está separado del entorno local. Requiere .env.prod,
certificados y configuración explícita. Antes de cualquier actualización, identificar
la instalación efectiva, hacer backup en el SSD, ensayar adopción/migración en copia
y seguir la [guía de despliegue manual](docs/OPERACION_RASPBERRY.md). La limpieza
H15 fue una operación inicial puntual, limitada a la revisión 0013; no repetirla
al actualizar ni usarla para esta refactorización de Fiados. La revisión 0017
conserva los registros anteriores y requiere ensayo de vinculación en copia y
autorización explícita de despliegue del 21/11/2026. Los nombres repetidos quedan
para revisión humana, visibles y con deuda separada, sin fusionarlos. No borrar
la DB ni el directorio PostgreSQL. Mantener el dominio NGROK y las credenciales
MP/ARCA; el override opcional docker-compose.ngrok.yml fija la URL actual.
El SQL adjunto por el usuario solo contiene estructura.
No importarlo sobre la base actual.

El entorno simulado y sus pruebas nunca emiten en ARCA ni operan dinero real.
La puesta en producción requiere verificar la instalación efectiva y los formatos
de notificación de la cuenta, configurar el emisor y ensayar sobre su respaldo.
La rotación de claves y CRON quedan a cargo del usuario. Consultar el estado de
ejecución para la evidencia realizada y los límites de la validación.

## Vencimientos por chat (opcional)

Aplicá `alembic upgrade head` (0051) antes de iniciar los servicios. En FastAPI ejecutá una vez
`python -m app.manage create-user --username venc-claude --role operator` y repetí con
`venc-chatgpt`. Usá contraseñas aleatorias distintas en el prompt privado de `app/manage.py`.

1. Conservá `fastapi_app` en `dys-arca-catalog` (override `docker-compose.catalog.yml`).
   Configurá `VENC_HOST=fastapi_app:8000` y `VENC_RED` con el CIDR IPv4 privado de esa red
   según `docker network inspect dys-arca-catalog`. No publiques puertos ni rutas en túneles.
2. Por canal generá fuera de Git un Bearer aleatorio de 32 bytes en 64 caracteres hex minúsculos.
   Entregá el texto sólo a Django. Montá en FastAPI en solo lectura la huella SHA-256 hexadecimal
   del texto ASCII sin salto final. Definí `VENC_CLAUDE_SHA256_FILE` con su ruta interna y
   `VENC_CLAUDE_USUARIO=venc-claude`. Para ChatGPT usá `VENC_CHATGPT_SHA256_FILE` y
   `VENC_CHATGPT_USUARIO=venc-chatgpt`. Omití ambas variables del canal que no uses.
3. Recreá FastAPI y probá desde Django `POST /interno/vencimientos/claude/listar_vencimientos`
   con JSON `{}`. Debe dar 401 sin Bearer o con el de ChatGPT, 200 con el propio y 404 fuera
   de la red o sin configuración. Para desactivar quitá las variables y recreá el servicio.

Las seis herramientas de vencimientos y la lectura privada de DYS `sugerir_ofertas` en `/interno/vencimientos/{canal}/{herramienta}` admiten POST JSON
sin sesión. Máximo 32 KiB y 120 llamadas/min por canal y proceso con ráfaga de 60.
Cada alta confirma su propia transacción. Conservá la misma clave tras un corte.

`sugerir_aviso` consulta hasta 20 presentaciones. Usa los últimos 60 días comerciales de
Mostral, incluido hoy, sin ventas con correcciones o anulaciones. Compara unidades con
unidades y convierte gramos y kg. El plazo cubre el tiempo para vender más 50 %, redondeado
hacia arriba a 15 días, entre 15 y 120. Sin rotación comparable se sugieren 90 días desde
12 unidades o 5 kg y 30 en los demás casos. Se limita a los días restantes. Si devuelve
0 (hoy o vencido), omití `avisar_dias`. El listado devuelve el plazo efectivo y `en_aviso`.

### Cuentas por persona

Creá una cuenta por persona en FastAPI, por ejemplo con
`python -m app.manage create-user --username ana --role operator`. En Django
asigná `ana` como `arca_username` de su conexión. El conector envía
`X-Operador: ana` junto al Bearer del canal para vencimientos y egresos.

Para limitar los nombres admitidos por canal, definí por ejemplo
`VENC_CLAUDE_OPERADORES=ana,juan` y `VENC_CHATGPT_OPERADORES=ana`.
Sin definir, se admite cualquier operador activo. Una lista definida y vacía
rechaza todos los operadores explícitos. Con un nombre inválido, inactivo o
no autorizado se devuelve 403 «Operador no habilitado». Sin cabecera se usa
`VENC_<CANAL>_USUARIO`, que también debe ser un operador activo y puede estar
fuera de la lista. El permiso de egresos sigue dependiendo de `EGRESOS_CANALES`.

La revisión 0051 deja activas las cuentas existentes. Una cuenta inactiva
tampoco puede iniciar sesión web ni usar una sesión previa mientras siga inactiva.
Los nuevos egresos por chat guardan el ID del autor en `business_entries.created_by`.
Los anteriores conservan autor desconocido. Reintentá siempre con la misma cuenta.

## Egresos por Claude (opcional)

Definí `EGRESOS_CANALES=claude` en FastAPI y en Django. La lista separada por comas
queda vacía por defecto. Los POST a `/interno/egresos/{canal}/` admiten sólo
`buscar_proveedor`, `registrar_egreso` y `listar_egresos`, con la misma autenticación
y límites que vencimientos. Un canal no habilitado recibe 404. El origen es `chat`.
Reutilizá la clave al reintentar y cambiala para otra operación idéntica. Sin clave se
deduplica por canal, operador y datos. El informe incluye egresos activos, hasta 93 días
inclusive, con importes decimales en pesos. Por defecto toma el mes calendario actual.
