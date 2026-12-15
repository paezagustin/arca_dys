"""Portal mayorista. Sesión efímera o guardada y ningún acceso a la base."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
import os
import re
from time import monotonic
from urllib.parse import parse_qs, urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests
from requests.cookies import extract_cookies_to_jar

from app.services.supplier_price_format import DownloadProblem

BASE = "https://www.cotilloncasaalberto.com.ar/pedido/"
NAMES = {"cambios": "CambiosPrecios", "precios": "Precios", "bultos": "Bultos"}
OLE = bytes.fromhex("d0 cf 11 e0 a1 b1 1a e1")
HOST = urlsplit(BASE).hostname
DOMAIN = HOST.removeprefix("www.")
MAX_XLS = 6 * 1024 * 1024
MAX_HTML = 512 * 1024


@dataclass(frozen=True)
class Workbook:
    filename: str
    list_date: date
    content: bytes = field(repr=False)


def _auth_error():
    return DownloadProblem("authentication_required", "Sesión vencida o rechazada. Volvé a iniciar sesión a mano en Casa Alberto.")


def _format_error():
    return DownloadProblem("format_changed", "Cambió el formato de la página o del XLS de Casa Alberto.")


def _local_url(base, path):
    url = urljoin(base, path)
    if not url.startswith(BASE) or "\\" in url or urlsplit(url).fragment:
        raise _format_error()
    return url


class _Page(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.links = []
        self.forms = []
        self.text = []
        self.inputs = None
        self.has_password = False
        self.feed(content.decode("utf-8", errors="replace"))
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        elif tag == "form":
            self.inputs = []
            self.forms.append((attrs.get("action") or "login.php", self.inputs))
        elif tag == "input":
            kind = (attrs.get("type") or "text").lower()
            self.has_password |= kind == "password"
            if self.inputs is not None and attrs.get("name"):
                self.inputs.append((kind, attrs["name"], attrs.get("value") or ""))

    def handle_endtag(self, tag):
        if tag == "form":
            self.inputs = None

    def handle_data(self, data):
        self.text.append(data)

    def login(self, user, password):
        for action, fields in self.forms:
            users = [name for kind, name, _ in fields if kind in {"text", "email", "tel", "number"}]
            passwords = [name for kind, name, _ in fields if kind == "password"]
            if len(users) == len(passwords) == 1:
                data = {name: value for kind, name, value in fields if kind in {"hidden", "submit"}}
                data.update({users[0]: user, passwords[0]: password})
                return _local_url(BASE, action), data
        raise _format_error()

    def publications(self):
        if self.has_password:
            raise _auth_error()
        for link in self.links:
            target = urlsplit(urljoin(BASE, link))
            if target.path != "/pedido/descarga_bajar.php":
                continue
            query = parse_qs(target.query)
            names = query.get("archivo", [])
            if len(names) != 1 or len(query.get("hash", [])) != 1:
                continue
            for kind, prefix in NAMES.items():
                match = re.fullmatch(prefix + r"_([0-9]{8})_[0-9]+\.xls", names[0], re.I)
                if match:
                    try:
                        listed = datetime.strptime(match[1], "%d%m%Y").date()
                        url = _local_url(BASE, link)
                    except (ValueError, DownloadProblem):
                        # Una publicación inválida no debe bloquear los otros libros.
                        continue
                    yield Publication(kind, names[0], listed, url)
                    break


@dataclass(frozen=True)
class Publication:
    kind: str
    filename: str
    list_date: date
    url: str = field(repr=False)


@dataclass
class Portal:
    session: requests.Session
    publications: list[Publication]
    today: date
    deadline: float

    def daily(self, kind, *, lookback=0):
        earliest = self.today - timedelta(days=lookback)
        candidates = (item for item in self.publications
                      if item.kind == kind and earliest <= item.list_date <= self.today)
        item = max(candidates, key=lambda pub: pub.list_date, default=None)
        if item is None:
            raise DownloadProblem("format_changed", "Falta el archivo de Casa Alberto en el período o cambió su enlace.")
        _, body = _request(self.session, self.deadline, item.url, limit=MAX_XLS)
        if not body.startswith(OLE):
            if _Page(body[:MAX_HTML]).has_password:
                raise _auth_error()
            raise _format_error()
        return Workbook(item.filename, item.list_date, body)


def _request(session, deadline, url, *, data=None, limit=MAX_HTML):
    for _ in range(4):
        if monotonic() >= deadline:
            raise requests.Timeout()
        request = session.prepare_request(requests.Request(
            "POST" if data else "GET", url, data=data, headers={"Accept-Encoding": "identity"},
        ))
        # Evitar que Session.send lea sin límite el cuerpo de una redirección.
        with session.get_adapter(url).send(request, stream=True, timeout=(3, 6)) as response:
            extract_cookies_to_jar(session.cookies, request, response.raw)
            if response.status_code in (401, 403):
                raise _auth_error()
            if response.status_code in (301, 302, 303):
                url = _local_url(url, response.headers.get("Location", ""))
                if "login" in urlsplit(url).path.lower():
                    raise _auth_error()
                data = None
                continue
            if response.status_code != 200:
                raise requests.HTTPError()
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise _format_error()
            body = bytearray()
            for chunk in response.iter_content(16384):
                if monotonic() >= deadline:
                    raise requests.Timeout()
                if len(body) + len(chunk) > limit:
                    raise _format_error()
                body.extend(chunk)
            return url, bytes(body)
    raise _format_error()


@contextmanager
def open_portal(*, today=None, session_factory=None):
    user = os.getenv("CASA_ALBERTO_USER", "").strip()
    password = os.getenv("CASA_ALBERTO_PASSWORD", "")
    if not user or not password:
        raise DownloadProblem("configuration_error", "Revisá el entorno y el acceso configurado para Casa Alberto.")
    today = today or datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
    deadline = monotonic() + 45
    try:
        with (session_factory or requests.Session)() as session:
            session.trust_env = False
            _, form = _request(session, deadline, BASE + "login.php")
            url, data = _Page(form).login(user, password)
            url, response = _request(session, deadline, url, data=data)
            page = _Page(response)
            restricted = any(urlsplit(path).path.endswith("index_restringido.php") for path in [url, *page.links])
            if page.has_password or not (restricted or "mi cuenta" in " ".join(" ".join(page.text).lower().split())):
                raise _auth_error()
            _, files = _request(session, deadline, BASE + "descarga.php")
            yield Portal(session, list(_Page(files).publications()), today, deadline)
    except requests.RequestException:
        raise DownloadProblem("download_error", "No se pudo conectar con Casa Alberto o venció el tiempo.") from None
    except (ValueError, AssertionError):
        raise _format_error() from None


def download(kind, *, today=None, session_factory=None):
    if session_factory is None:
        # Sólo el importador necesita la configuración del backend.
        from app.core.config import ENV
        if ENV != "production":
            raise DownloadProblem("configuration_error", "Revisá el entorno de Casa Alberto.")
    if kind not in NAMES:
        raise DownloadProblem("configuration_error", "Revisá el tipo de lista de Casa Alberto.")
    with open_portal(today=today, session_factory=session_factory) as portal:
        return portal.daily(kind)


def _allowed(domain):
    return isinstance(domain, str) and domain.lower().removeprefix(".") in (HOST, DOMAIN)


def _load_cookies(jar, cookies):
    if not isinstance(cookies, list):
        raise _auth_error()
    for row in cookies:
        if not isinstance(row, dict) or not _allowed(row.get("domain")):
            continue
        name, value = row.get("name"), row.get("value")
        path, expires = row.get("path", "/"), row.get("expires", -1)
        if not (isinstance(name, str) and re.fullmatch(r"[!#$%&'*+.^_`|~0-9a-zA-Z-]+", name)
                and isinstance(value, str) and re.fullmatch(r"[ -:<-~]*", value)
                and isinstance(path, str) and path.startswith("/")
                and type(expires) in (int, float) and -1 <= expires <= 253402300799):
            raise _auth_error()
        domain = row["domain"].lower()
        # CookieJar almacena Domain=... con punto inicial, incluso si el servidor lo omitió.
        if domain == DOMAIN:
            domain = "." + domain
        jar.set(name, value, domain=domain, path=path, expires=None if expires == -1 else int(expires),
                secure=True, rest={"HttpOnly": None} if row.get("httpOnly") else {})
    jar.clear_expired_cookies()
    if not jar:
        raise _auth_error()


def _export_cookies(jar):
    jar.clear_expired_cookies()
    return [dict(name=c.name, value=c.value, domain=c.domain, path=c.path,
                 expires=c.expires if c.expires is not None else -1,
                 httpOnly=c.has_nonstandard_attr("HttpOnly") or c.has_nonstandard_attr("httponly"))
            for c in jar if _allowed(c.domain) and c.value is not None]


def saved_session(cookies, renewed, *, kind=None, today=None, session_factory=None):
    """Llena renewed aun si falla el XLS. Una sesión rechazada nunca se persiste."""
    renewed.clear()
    if session_factory is None and os.getenv("ENV", os.getenv("ENVIRONMENT")) != "production":
        raise DownloadProblem("configuration_error", "Revisá el entorno de Casa Alberto.")
    deadline = monotonic() + 45
    try:
        with (session_factory or requests.Session)() as session:
            session.trust_env = False
            _load_cookies(session.cookies, cookies)
            _, files = _request(session, deadline, BASE + "descarga.php")
            page = _Page(files)
            if page.has_password or "mi cuenta" not in " ".join(" ".join(page.text).lower().split()):
                raise _auth_error()
            validated = True
            try:
                if kind is not None:
                    today = today or datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
                    return Portal(session, list(page.publications()), today, deadline).daily(kind, lookback=7)
            except DownloadProblem as error:
                validated = error.state != "authentication_required"
                raise
            finally:
                if validated:
                    renewed.extend(_export_cookies(session.cookies))
    except requests.RequestException:
        raise DownloadProblem("download_error", "No se pudo conectar con Casa Alberto o venció el tiempo.") from None
    except (ValueError, AssertionError):
        raise _format_error() from None
