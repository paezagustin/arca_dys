"""Transporte exclusivo del enlace Docker de chat."""
import hashlib
import hmac
import os
import re
from ipaddress import ip_address, ip_network
from pathlib import Path
from threading import Lock
from time import monotonic

from fastapi import HTTPException

CHANNELS = ("claude", "chatgpt")
OPERATIONS = (
    "buscar_producto_vencimiento", "cargar_vencimientos", "listar_vencimientos",
    "corregir_vencimiento", "cerrar_vencimiento", "sugerir_ofertas", "sugerir_aviso",
)
EXPENSE_OPERATIONS = ("buscar_proveedor", "registrar_egreso", "listar_egresos")
ROUTES = {
    f"/interno/vencimientos/{channel}/{operation}": (channel, operation)
    for channel in CHANNELS for operation in OPERATIONS
}
ROUTES.update({
    f"/interno/egresos/{channel}/{operation}": (channel, operation)
    for channel in CHANNELS for operation in EXPENSE_OPERATIONS
})
SECTIONS = {'fiados': ('buscar_fiado',
            'ver_fiado',
            'guardar_persona_fiado',
            'registrar_fiado',
            'registrar_pago_fiado',
            'corregir_movimiento_fiado',
            'eliminar_movimiento_fiado',
            'mensaje_fiado'),
 'faltantes': ('buscar_producto_faltante',
               'registrar_faltantes',
               'listar_faltantes',
               'cambiar_faltante',
               'crear_producto_faltante',
               'asociar_productos_proveedor',
               'preparar_pedido_proveedor',
               'registrar_pedido_proveedor',
               'historial_pedidos_proveedor',
               'buscar_proveedor'),
 'proveedores': ('ver_proveedor', 'guardar_proveedor', 'buscar_proveedor'),
 'resumen': ('resumen_negocio', 'listar_ventas_dia'),
 'gestion': ('sugerir_venta_dia',
             'registrar_venta_dia',
             'corregir_egreso',
             'eliminar_registro_gestion',
             'listar_sueldos',
             'registrar_sueldo',
             'eliminar_sueldo'),
 'caja': ('ventas_mostral',
          'ver_operacion_mostral',
          'listar_turnos_caja',
          'ver_turno_caja',
          'estado_puestos'),
 'precios': ('cambios_de_costo',
             'listar_pedidos_recibidos',
             'ver_pedido_recibido',
             'cargar_pedido_recibido',
             'proponer_precios_pedido',
             'buscar_ficha_precio',
             'aprobar_precios_pedido',
             'buscar_proveedor',
             'ver_ficha_precio'),
 'facturacion': ('listar_cobros_mp', 'listar_facturas')}
ROUTES.update({
    f"/interno/{section}/{channel}/{operation}": (channel, operation)
    for section, operations in SECTIONS.items() for operation in operations for channel in CHANNELS
})
MAX_BODY = 32 * 1024
_lock = Lock()
_buckets = {}


def _allow(channel):
    # Como en el proxy MCP, 120/minuto y ráfaga de 60. Por proceso.
    with _lock:
        now = monotonic()
        balance, last = _buckets.get(channel, (60, now))
        balance = min(60, balance + (now - last) * 2)
        if balance < 1:
            return False
        _buckets[channel] = (balance - 1, now)
        return True


def _private(request):
    host = os.getenv("VENC_HOST", "")
    if not host or request.headers.getlist("host") != [host] or not request.client:
        return False
    try:
        network = ip_network(os.getenv("VENC_RED", ""))
        return (any(network.subnet_of(ip_network(block)) for block in
                    ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
                and ip_address(request.client.host) in network)
    except (TypeError, ValueError):
        return False


def section_enabled(path, channel):
    section = path.split("/")[2]
    return section not in SECTIONS or section in {
        value.strip() for value in os.getenv(f"CHAT_SECCIONES_{channel.upper()}", "").split(",")
    }


def authenticate(request, channel):
    missing = HTTPException(404, "No disponible")
    if not section_enabled(request.scope["path"], channel):
        raise missing
    if request.scope["path"].startswith("/interno/egresos/"):
        enabled = {name.strip() for name in os.getenv("EGRESOS_CANALES", "").split(",")}
        if channel not in enabled:
            raise missing
    if not _private(request):
        raise missing
    users = {}
    digests = {}
    for name in CHANNELS:
        prefix = f"VENC_{name.upper()}_"
        path = os.getenv(prefix + "SHA256_FILE")
        user = os.getenv(prefix + "USUARIO", "").strip()
        if not path and not user:
            continue
        if not path or not user or user in users.values():
            raise missing
        try:
            digest = Path(path).read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            raise missing from None
        if not re.fullmatch("[0-9a-f]{64}", digest) or digest in digests.values():
            raise missing
        users[name], digests[name] = user, digest
    if channel not in users:
        raise missing
    if not _allow(channel):
        raise HTTPException(429, "Demasiadas solicitudes")
    auth = request.headers.getlist("authorization")
    match = re.fullmatch(r"(?i:Bearer) ([0-9a-f]{64})", auth[0]) if len(auth) == 1 else None
    if not match or not hmac.compare_digest(
        hashlib.sha256(match[1].encode("ascii")).hexdigest(), digests[channel]
    ):
        raise HTTPException(401, "No autorizado", headers={"WWW-Authenticate": "Bearer"})
    operators = request.headers.getlist("x-operador")
    if not operators:
        return users[channel], False
    username = operators[0].strip()
    allowed = os.getenv(f"VENC_{channel.upper()}_OPERADORES")
    if (len(operators) != 1 or not username or len(username) > 80 or "," in username
            or not username.isprintable()
            or (allowed is not None and username not in {s.strip() for s in allowed.split(",")})):
        raise HTTPException(403, "Operador no habilitado")
    return username, True
