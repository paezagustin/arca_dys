from datetime import date
from io import BytesIO
from urllib.parse import parse_qs

import pytest
import requests

from scripts.suppliers import casa_alberto as portal

DAY = date(2026, 12, 14)
FORM = (b'<form action="login.php"><input type="hidden" name="csrf" value="prueba">'
        b'<input name="usuario"><input type=password name="clave"></form>')
LINKS = "".join(f'<a href="descarga_bajar.php?archivo={name}_14122026_500.xls&amp;hash=privado">XLS</a>'
                for name in portal.NAMES.values()).encode()


@pytest.fixture
def connect(monkeypatch):
    monkeypatch.setenv("CASA_ALBERTO_USER", "ficticio")
    monkeypatch.setenv("CASA_ALBERTO_PASSWORD", "secreto")
    replies = [FORM, b"Mi cuenta", LINKS, portal.OLE + b"test"]
    calls = []

    def send(adapter, request, **kwargs):
        assert kwargs == {"stream": True, "timeout": (3, 6)}
        calls.append(request)
        response = requests.Response()
        entry = replies.pop(0)
        response.status_code = 200
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, tuple):
            response.status_code, location = entry
            response.headers["Location"] = location
            entry = b""
        response.raw = BytesIO(entry)
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)

    def fetch(kind="cambios"):
        return portal.download(kind, today=DAY, session_factory=requests.Session)
    return fetch, replies, calls


@pytest.mark.parametrize("kind", portal.NAMES)
def test_daily_workbook(connect, kind):
    fetch, replies, calls = connect
    replies[1:2] = [(302, "index_restringido.php"), b"OK"]
    workbook = fetch(kind)
    assert workbook.filename == f"{portal.NAMES[kind]}_14122026_500.xls"
    assert workbook.content.startswith(portal.OLE) and workbook.list_date == DAY
    assert [call.method for call in calls] == ["GET", "POST", "GET", "GET", "GET"]
    assert parse_qs(calls[1].body) == {"csrf": ["prueba"], "usuario": ["ficticio"], "clave": ["secreto"]}
    assert calls[-1].url.endswith(workbook.filename + "&hash=privado")


@pytest.mark.parametrize("index,reply,state", [
    (0, FORM.replace(b"login.php", b"https://otro.invalid/"), "format_changed"),
    (1, FORM, "authentication_required"),
    (1, b"Credenciales incorrectas", "authentication_required"),
    (2, LINKS.replace(b"14122026", b"13122026"), "format_changed"),
    (2, (302, "/pedido/login.php"), "authentication_required"),
    (3, (302, "https://otro.invalid/privado"), "format_changed"),
    (3, FORM, "authentication_required"),
    (3, b"archivo privado", "format_changed"),
    (3, requests.Timeout("secreto privado"), "download_error"),
])
def test_stops_on_error(connect, index, reply, state):
    fetch, replies, calls = connect
    replies[index] = reply
    with pytest.raises(portal.DownloadProblem) as error:
        fetch()
    assert error.value.state == state and len(calls) == index + 1
    assert "privado" not in str(error.value) and "secreto" not in str(error.value)


def test_configuration_and_size(connect, monkeypatch):
    fetch, replies, calls = connect
    monkeypatch.setattr(portal, "MAX_XLS", 9)
    with pytest.raises(portal.DownloadProblem, match="formato"):
        fetch()
    monkeypatch.delenv("CASA_ALBERTO_PASSWORD")
    with pytest.raises(portal.DownloadProblem, match="acceso"):
        fetch()
    assert len(calls) == 4
