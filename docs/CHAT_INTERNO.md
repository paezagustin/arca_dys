# Chat: secciones internas

ArcaDyS atiende las herramientas de Claude y ChatGPT sólo por la red privada de Docker. Dulce y Salado
publica el conector, verifica a la persona y sus permisos, y llama a
`POST /interno/{seccion}/{claude|chatgpt}/{operacion}` con la clave del canal y `X-Operador`.
Nada de esto queda expuesto a internet.

## Encender

| Variable | Contenido |
|---|---|
| `CHAT_SECCIONES_CLAUDE` | secciones separadas por comas: `fiados,faltantes,proveedores,resumen,gestion,caja,precios,facturacion` |
| `CHAT_SECCIONES_CHATGPT` | lo mismo para ChatGPT |

Ausentes o vacías, las rutas responden 404. Vencimientos y egresos siguen con sus variables de siempre
(`VENC_*`, `EGRESOS_CANALES`). Las claves, la red permitida, los operadores y el límite por minuto son los mismos.

## Reglas

- El código está en `app/api/chat/`, un archivo por sección, y usa los mismos servicios que la web.
- `version` evita pisar un cambio hecho en otra pantalla. Un conflicto obliga a volver a consultar.
- `clave` identifica una carga: repetirla no duplica. Sin clave se comparan los datos; en faltantes, por día.
- Un rechazo del negocio vuelve con estado 200 y `{"error", "mensaje"}`; datos con otra forma, 422.
- `caja` y `facturacion` sólo leen. No se emiten facturas ni se cierran turnos por chat.
- CBU y alias se consultan, pero no se cambian por chat.
- `aprobar_precios_pedido` publica en el catálogo web igual que la pantalla Precios de pedidos.

## Contrato

- ver_fiado {persona_id, historial?: bool=false, pagina?} -> {persona{...}, movimientos:[{movimiento_id,fecha,tipo,importe,saldo,detalle,productos,version,de_mostral,editable}], total,pagina,paginas}. Sin historial = periodo actual. Mas nuevo primero.
- guardar_persona_fiado {persona_id?, version?, nombre, referencia?, celular?, limite?: int|null, es_otra_persona?: bool, clave?} -> {persona}. Editar: exige version; campos ausentes se conservan. Nombres parecidos -> error duplicado con `parecidas`.
- registrar_fiado {persona_id, version, importe, fecha?=hoy, detalle?, clave?} -> {movimiento, saldo, version, supera_limite}
- registrar_pago_fiado {persona_id, version, importe? , saldar?: bool, fecha?, detalle?, clave?} exactamente uno de importe/saldar -> idem. Nunca deja saldo a favor.
- corregir_movimiento_fiado {movimiento_id, version, persona_version, importe?, fecha?, detalle?, clave?} (ausentes se conservan)
- eliminar_movimiento_fiado {movimiento_id, version, persona_version, clave?}
- mensaje_fiado {persona_id, historial?} -> {mensaje, enlaces_whatsapp}
## faltantes
- buscar_producto_faltante {texto} -> {productos:[{producto_id,nombre,presentacion,codigo_barras,pendiente,faltante_id?,proveedores:[{proveedor_id,nombre,preferido}]}]} (max 20)
- registrar_faltantes {items:[{producto_id, cantidad?: number>0 hasta 3 decimales, unidad?, nota?, clave?}] 1..20} -> {resultados:[...]} uno por item, cada uno con su transaccion; ya pendiente -> {ya_registrado:true, faltante}
- listar_faltantes {estado?: pendientes(def)|pedidos, texto?, proveedor_id?, sin_proveedor?: bool, desde?, hasta?, pagina?} -> {faltantes:[{faltante_id,version,producto_id,nombre,presentacion,cantidad,unidad,nota,desde,proveedores,pedido?}],...}
- cambiar_faltante {faltante_id, version, cantidad?: number|null, unidad?, nota?, cancelar?: bool} (ausentes se conservan)
- crear_producto_faltante {nombre, presentacion?, descripcion?, codigo_barras?, proveedor_ids?: [int] max 20, registrar_faltante?: bool=true, cantidad?, unidad?, nota?, permitir_duplicado?: bool, clave?} insumo local, no toca el catalogo web. Duplicado -> error con `parecidos`.
- asociar_productos_proveedor {proveedor_id, producto_ids:[int] 1..50} -> {asociados}
- preparar_pedido_proveedor {proveedor_id} -> {proveedor{proveedor_id,nombre,version}, items:[{faltante_id,version,producto_version,nombre,cantidad,unidad,nota}], mensaje, enlace_whatsapp}. Mismo mensaje que la web (extraer funcion comun, no duplicar).
- registrar_pedido_proveedor {proveedor_id, proveedor_version, items:[{faltante_id,version,producto_version,cantidad?,nota?}] 1..100, notas?, clave?} -> {pedido}. Solo registra que ya se hizo; no envia nada.
- historial_pedidos_proveedor {pedido_id?, proveedor_id?, texto?, desde?, hasta?, pagina?} con pedido_id trae renglones.
(faltantes, proveedores y precios aceptan ademas la operacion buscar_proveedor {texto}, misma respuesta que en egresos)
## proveedores
- ver_proveedor {proveedor_id} -> {proveedor_id,nombre,contacto,notas,cbu,alias,activo,version, resumen de egresos del mes}
- guardar_proveedor {proveedor_id?, version?, nombre?, contacto?, notas?, activo?} crear exige nombre; ausentes se conservan; NUNCA acepta ni cambia cbu/alias. Repetir un alta con nombre existente -> error duplicado con el existente.
## resumen (lectura)
- resumen_negocio {desde?, hasta?} (def mes actual hasta hoy, max 366 dias) -> ventas (total, efectivo, mercado_pago, fiado, dias, promedio), egresos (total, blanco, negro), sueldos (total, por_empleado), ganancia, cobros_mp, facturado, proveedores (top 10), anterior{desde,hasta,ventas,egresos,sueldos,ganancia} y variacion_pct. null = sin registros, nunca 0 inventado.
- listar_ventas_dia {desde?, hasta?} max 93 dias -> {ventas:[{id,version,fecha,total,efectivo,mercado_pago,fiado}], total}
## gestion
- sugerir_venta_dia {fecha?=hoy} -> misma sugerencia que la web (efectivo, mercado_pago, fiado, aclaraciones, turnos abiertos/cerrados, ya_registrada{id,version,total}|null)
- registrar_venta_dia {fecha, efectivo?, mercado_pago?, fiado? (int>=0, al menos uno), id?, version?, clave?} con id corrige (ausentes se conservan). Ya hay venta ese dia y sin id -> error duplicado con la existente.
- corregir_egreso {id, version, fecha?, monto?, tipo?: blanco|negro, proveedor_id?: int|null, descripcion?} ausentes se conservan. monto como en registrar_egreso.
- eliminar_registro_gestion {id, version, tipo: venta|egreso} tipo debe coincidir con la fila; baja logica.
- listar_sueldos {desde?, hasta?, empleado?} -> filas con id, version, total
- registrar_sueldo {fecha?, empleado: Francisco|Juan Cruz (enum de EMPLOYEES), importe, medio?: mercado pago(def)|efectivo, id?, version?, clave?} con id corrige
- eliminar_sueldo {id, version}
Ademas `listar_egresos` y `registrar_egreso` existentes: agregar `version` a cada fila.
## caja (lectura, solo turnos de Mostral)
- ventas_mostral {desde?, hasta? (def hoy, max 93 dias), agrupar?: dia|operador|puesto|medio|producto|rubro, puesto_id?: uuid, operador_id?: uuid, pagina?, pagina_grupos?} -> {totales, grupos, operaciones, sin_sincronizar, puestos, operadores}
- ver_operacion_mostral {operacion_id: uuid}
- listar_turnos_caja {pagina?}
- ver_turno_caja {turno_id: uuid}
- estado_puestos {}
## precios
- cambios_de_costo {proveedor_id?, pagina?} sin proveedor: resumen por proveedor (modo, ultima lista, cambios, pedidos pendientes); con proveedor: filas con costo anterior, nuevo, variacion_pct, producto, precio sugerido.
- listar_pedidos_recibidos {proveedor_id?, pagina?}
- ver_pedido_recibido {pedido_id: uuid} -> renglones: posicion, version (uuid), codigo, nombre, cantidad, costo, iva_pct, iva_incluido, factor, recargo_pct, unidad_venta, precio_vigente, propuesta, estado, producto_id, producto
- cargar_pedido_recibido {proveedor_id, numero?, fecha, lineas:[{nombre,codigo?,cantidad,costo,factor?,recargo_pct?,iva_incluido?,iva_pct?,unidad_venta?}] 1..100, clave?} usa ManualOrder/manual. Decimales admitidos en costo/factor/porcentajes. Reintento identico no debe crear otro pedido aunque no tenga numero.
- proponer_precios_pedido {pedido_id, lineas:[{posicion, version, costo?,factor?,recargo_pct?,iva_incluido?,iva_pct?,unidad_venta?,precio?}] 1..50}
- buscar_ficha_precio {texto} y ver_ficha_precio {producto_id} (datos en vivo: precio esperado, revision, unidad)
- aprobar_precios_pedido {pedido_id, lineas:[{posicion, version, producto_id?, precio_esperado?, revision?, unidad?}] 1..25} publica en DYS con el mismo servicio que la web.
## facturacion (lectura)
- listar_cobros_mp {desde?, hasta? (def hoy, max 93 dias), facturado?: no|si|todo(def), pagina?} -> cobros + cantidad e importe total del filtro. Sin datos personales del pagador.
- listar_facturas {desde?, hasta?, pagina?} -> tipo, punto, numero, fecha, importe, estado; e indicar solicitudes sin resolver. NO emitir, reintentar ni previsualizar.
