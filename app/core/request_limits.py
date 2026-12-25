"""Límite de cuerpo también para transferencias sin Content-Length."""
from starlette.responses import JSONResponse

from app.core import expiry_chat

MAX_BODY = 6 * 1024 * 1024


class BodyTooLarge(Exception):
    pass


class RequestLimits:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = 262144 if scope.get("path", "").startswith("/mp/webhook") else MAX_BODY
        if scope.get("path") in expiry_chat.ROUTES:
            channel, _ = expiry_chat.ROUTES[scope["path"]]
            if not expiry_chat.section_enabled(scope["path"], channel):
                return await JSONResponse({"detail": "No disponible"}, status_code=404)(scope, receive, send)
            limit = expiry_chat.MAX_BODY
        if scope.get("path") == "/listas-de-proveedores/nueva":
            limit += 64 * 1024  # Campos y cabeceras multipart además del XLS de 6 MiB.
        headers = dict(scope.get("headers", []))
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = limit + 1
        response = JSONResponse({"detail": "El archivo o la solicitud supera el tamaño permitido"}, status_code=413)
        if declared < 0 or declared > limit:
            return await response(scope, receive, send)
        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise BodyTooLarge()
            return message

        try:
            await self.app(scope, bounded_receive, send)
        except BodyTooLarge:
            await response(scope, receive, send)
