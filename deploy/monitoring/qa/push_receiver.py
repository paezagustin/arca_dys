"""Receptor ficticio con la misma interfaz push de Uptime Kuma (GET /api/push/<token>)."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

EVENTS = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        url = urlsplit(self.path)
        if url.path == "/eventos":
            body = json.dumps(EVENTS, ensure_ascii=False).encode()
        elif url.path.startswith("/api/push/"):
            query = parse_qs(url.query)
            EVENTS.append({"token": url.path.rsplit("/", 1)[1], "status": query["status"][0],
                           "msg": query.get("msg", [""])[0]})
            body = b'{"ok":true}'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 3001), Handler).serve_forever()
