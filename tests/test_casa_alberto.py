from datetime import date
from io import BytesIO
from urllib.parse import parse_qs

import pytest
import requests
import xlwt

from scripts import probe_casa_alberto
from scripts.suppliers import alberto_xls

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


def _workbook(kind):
    book = xlwt.Workbook()
    name, columns = alberto_xls.PROFILES[kind]
    sheet = book.add_sheet(name)
    for col, value in enumerate(columns):
        sheet.write(0, col, value)
    for i, code in enumerate(("01", "02", "02"), 1):
        for col, value in enumerate((code, "Producto", i, "14/12/2026")):
            sheet.write(i, col, value)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def test_probe(connect, tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    _, replies, calls = connect
    books = [_workbook(kind) for kind in portal.NAMES]
    replies[2] = (b'<a href="https://otro.invalid/pedido/descarga_bajar.php?archivo=Precios_14122026_1.xls'
                  b'&amp;hash=privado">X</a>' + LINKS.replace(b"14122026", b"32122026") + LINKS)
    replies[3:] = books
    out = tmp_path / "privado"
    assert probe_casa_alberto.main(["--out", str(out)], today=DAY) == 0
    assert len(calls) == 6 and all(call.url.startswith(portal.BASE) for call in calls)
    output = capsys.readouterr().out
    assert "32122026" not in output and "Precios_14122026_1.xls" not in output
    for name, content in zip(portal.NAMES.values(), books):
        filename = f"{name}_14122026_500.xls"
        assert (out / filename).read_bytes() == content
        assert f"{filename} · {DAY} · {len(content)} bytes" in output
    assert output.count("filas válidas=1 · conflictos=1 · partes CSV=1") == 3
    assert all(secret not in output for secret in ("hash", "privado", "ficticio", "secreto", "https"))


def test_probe_missing_date(connect, tmp_path, capsys):
    _, replies, calls = connect
    replies[2] = LINKS.replace(b"CambiosPrecios_14122026", b"CambiosPrecios_13122026")
    replies[3:] = [_workbook("precios"), _workbook("bultos")]
    assert probe_casa_alberto.main(["--out", str(tmp_path)], today=DAY) == 1
    assert "Falta CambiosPrecios del día. Fechas publicadas: 2026-12-13" in capsys.readouterr().err
    assert len(calls) == 5 and len(list(tmp_path.glob("*.xls"))) == 2


@pytest.mark.parametrize("index,reply,state", [
    (1, FORM, "authentication_required"),
    (2, requests.Timeout("cookie secreto hash=privado"), "download_error"),
    (3, b"incorrecto", "format_changed"),
])
def test_probe_safe_errors(connect, tmp_path, capsys, index, reply, state):
    _, replies, _ = connect
    replies[index] = reply
    assert probe_casa_alberto.main(["--out", str(tmp_path)], today=DAY) == 1
    out, err = capsys.readouterr()
    assert state in err
    assert all(secret not in out + err for secret in ("hash", "privado", "ficticio", "secreto", "cookie", "https"))
