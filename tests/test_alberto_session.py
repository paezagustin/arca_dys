from datetime import date
from email.message import Message
from io import BytesIO, TextIOWrapper
import json
import sys
from types import SimpleNamespace

import pytest
import requests

from scripts import import_casa_alberto as command
from scripts.suppliers import casa_alberto as portal

DAY = date(2026, 12, 14)
COOKIE = dict(name="clients", value="original-secret", domain=portal.HOST, path="/", expires=-1, httpOnly=True)
ACCOUNT = b"<span>Mi cuenta</span>"


def link(day, prefix="CambiosPrecios"):
    return f'<a href="descarga_bajar.php?archivo={prefix}_{day}122026_1.xls&amp;hash=test">xls</a>'.encode()


@pytest.fixture
def server(monkeypatch):
    replies, calls = [], []

    def send(adapter, request, **kwargs):
        calls.append(request)
        body = replies.pop(0)
        if isinstance(body, Exception):
            raise body
        response = requests.Response()
        response.status_code = 200
        if isinstance(body, int):
            response.status_code, body = body, b""
        response.raw = BytesIO(body)
        headers = Message()
        headers["Set-Cookie"] = f"clients=new-secret-{len(calls)}; Path=/; HttpOnly; Max-Age=21600"
        headers["Set-Cookie"] = "other=foreign-secret; Domain=other.invalid; Path=/"
        response.raw._original_response = SimpleNamespace(msg=headers)
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    saved = portal.saved_session
    monkeypatch.setattr(portal, "saved_session", lambda *a, **kw: saved(
        *a, **kw, today=DAY, session_factory=requests.Session))
    return replies, calls


def test_latest_and_refresh(server):
    replies, calls = server
    replies.extend([ACCOUNT + link("07") + link("15") + link("13") + link("14", "Precios") + link("10"),
                    portal.OLE])
    renewed = []
    cookies = [COOKIE, dict(COOKIE, name="parent", domain="." + portal.DOMAIN),
               dict(COOKIE, name="intruder", domain=".com.ar"),
               dict(COOKIE, name="sub", domain="other." + portal.DOMAIN)]
    book = portal.saved_session(cookies, renewed, kind="cambios")
    assert book.list_date == date(2026, 12, 13)
    assert calls[0].url == portal.BASE + "descarga.php"
    assert all(call.method == "GET" for call in calls)
    assert set(calls[0].headers["Cookie"].split("; ")) == {"clients=original-secret", "parent=original-secret"}
    assert "clients=new-secret-1" in calls[1].headers["Cookie"]
    assert {row["name"] for row in renewed} == {"clients", "parent"}
    updated = next(row for row in renewed if row["name"] == "clients")
    assert updated["value"] == "new-secret-2" and updated["expires"] > 0 and updated["httpOnly"]


@pytest.mark.parametrize("responses,state,refresh", [
    ([ACCOUNT + link("06")], "format_changed", True),
    ([ACCOUNT + link("07"), requests.Timeout("original-secret")], "download_error", True),
    ([ACCOUNT + link("14"), b"bad"], "format_changed", True),
    ([ACCOUNT + link("14"), 403], "authentication_required", False),
    ([401], "authentication_required", False),
    ([b"<input type=password>"], "authentication_required", False),
    ([b"login"], "authentication_required", False),
])
def test_session_failure(server, responses, state, refresh):
    server[0].extend(responses)
    renewed = []
    with pytest.raises(portal.DownloadProblem) as error:
        portal.saved_session([COOKIE], renewed, kind="cambios")
    assert error.value.state == state and bool(renewed) == refresh
    assert "secret" not in str(error.value)
    if not refresh:
        assert "a mano" in str(error.value)


def test_keepalive(server, monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(command, "_import", lambda *args: pytest.fail("base"))
    server[0].extend([ACCOUNT, 403])
    for expected in [0, 1]:
        monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO(json.dumps([COOKIE]).encode())))
        assert command.main(["--session-stdin", "--keepalive"]) == expected
        out, err = capsys.readouterr()
        assert "secret" not in err
        if expected:
            assert not out and "a mano" in err
        else:
            assert json.loads(out)[0]["value"] == "new-secret-1"
    assert len(server[1]) == 2


@pytest.mark.parametrize("raw", [b"original-secret", b" " * command.MAX_SESSION + json.dumps([COOKIE]).encode()], ids=["bad", "large"])
def test_invalid_input(server, monkeypatch, capsys, raw):
    monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO(raw)))
    assert command.main(["--session-stdin", "--keepalive"]) == 1
    out, err = capsys.readouterr()
    assert not out and "secret" not in err and not server[1]


@pytest.mark.parametrize("args", [["--keepalive"], ["--keepalive", "--kind", "precios", "--session-stdin"]])
def test_keepalive_usage(args):
    with pytest.raises(SystemExit) as error:
        command.main(args)
    assert error.value.code == 2
