from datetime import date, timedelta
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import expiry_chat
from app.core.database import SessionLocal
from app.main import app
from app.models.expiries import Expiry, ExpiryEvent
from app.models.restock import RestockProduct
from app.models.settings import User
from app.services import restock

ROOT = "/interno/vencimientos/"
TOKEN = "a" * 64
OTHER = "b" * 64
CREATE = "cargar_vencimientos"
LIST = "listar_vencimientos"
SEARCH = "buscar_producto_vencimiento"
EDIT = "corregir_vencimiento"
CLOSE = "cerrar_vencimiento"


@pytest.fixture
def chat(monkeypatch, tmp_path):
    monkeypatch.setenv("VENC_HOST", "fastapi_app:8000")
    monkeypatch.setenv("VENC_RED", "172.22.0.0/24")
    monkeypatch.setattr(expiry_chat, "_buckets", {})
    with SessionLocal() as db:
        for channel, token in (("CLAUDE", TOKEN), ("CHATGPT", OTHER)):
            monkeypatch.delenv(f"VENC_{channel}_OPERADORES", raising=False)
            path = tmp_path / channel
            path.write_text(sha256(token.encode()).hexdigest())
            monkeypatch.setenv(f"VENC_{channel}_SHA256_FILE", str(path))
            monkeypatch.setenv(f"VENC_{channel}_USUARIO", channel)
            db.add(User(username=channel, role="operator", password_hash="!"))
        product = RestockProduct(**restock.product_fields(
            {"name": "Harina", "presentation": "1 kg", "barcode": "0012"}
        ))
        db.add(product)
        db.commit()
        identifier = product.id
    client = TestClient(app, base_url="http://fastapi_app:8000", client=("172.22.0.7", 1234))
    return client, identifier


def call(client, operation, args, channel="claude", token=TOKEN):
    return client.post(ROOT + channel + "/" + operation, json=args,
                       headers={"Authorization": "Bearer " + token}, follow_redirects=False)


def test_access(chat, monkeypatch):
    client, _ = chat
    path = ROOT + "claude/" + LIST
    assert client.post(path, json={}).status_code == 401
    for bad in ("f" * 64, OTHER):
        assert call(client, LIST, {}, token=bad).status_code == 401
    assert call(client, LIST, {"actor": 2}).status_code == 422
    assert call(client, LIST, {"dias": True}).status_code == 422
    assert call(client, LIST, {"x": "x" * 32768}).status_code == 413
    assert call(client, CREATE, {"items": [{}] * 21}).status_code == 422
    assert call(client, LIST, {}).headers.get("set-cookie") is None
    assert call(client, LIST + "/otro", {}).status_code == 404
    assert client.get(path).status_code == 405
    assert client.post("/vencimientos", headers={"Authorization": "Bearer " + TOKEN},
                       follow_redirects=False).status_code == 303
    monkeypatch.setenv("VENC_RED", "172.23.0.0/24")
    assert call(client, LIST, {}).status_code == 404
    monkeypatch.setenv("VENC_RED", "172.22.0.0/24")
    monkeypatch.setenv("VENC_CLAUDE_USUARIO", "inexistente")
    assert call(client, LIST, {}).status_code == 503
    monkeypatch.delenv("VENC_CLAUDE_SHA256_FILE")
    assert call(client, LIST, {}).status_code == 404


def test_rate_limit(chat, monkeypatch):
    client, _ = chat
    monkeypatch.setattr(expiry_chat, "monotonic", lambda: 1)
    expiry_chat._buckets["claude"] = (0, 1)
    assert call(client, LIST, {}).status_code == 429
    assert call(client, LIST, {}, "chatgpt", OTHER).status_code == 200


def test_batch(chat):
    client, identifier = chat
    item = {"producto_id": identifier, "vence": "2020-02-29", "cantidad": 2, "unidad": "kg"}
    invalid = [dict(item, vence="2026-02-29"), dict(item, autor=1), dict(item, unidad="")]
    results = call(client, CREATE, {"items": [*invalid, item, item]}).json()["resultados"]
    assert all(row["error"] == "datos_invalidos" for row in results[:3])
    first = results[3]["control"]
    assert first["aviso"] and results[4]["control"] == first
    other = dict(item, clave="otra")
    duplicate = call(client, CREATE, {"items": [other]}).json()["resultados"][0]
    assert duplicate["existentes"] == [first]
    assert call(client, LIST, {"incluir_vencidos": False}).json()["controles"] == []
    product = call(client, SEARCH, {"texto": "0012"}).json()["productos"][0]
    assert product["abiertos"] == [first] and product["presentacion"] == "1 kg"
    other["confirmar_duplicado"] = duplicate["confirmar_duplicado"]
    second = call(client, CREATE, {"items": [other]}).json()["resultados"][0]["control"]
    assert second["id"] != first["id"]
    assert call(client, CREATE, {"items": [other]}).json()["resultados"][0]["control"] == second
    assert len(call(client, LIST, {"producto": identifier}).json()["controles"]) == 2


def test_version_and_authors(chat):
    client, identifier = chat
    item = {"producto_id": identifier, "vence": "2030-01-01"}
    first = call(client, CREATE, {"items": [item]}).json()["resultados"][0]["control"]
    key = {"id": first["id"], "version": 1}
    assert call(client, EDIT, dict(key, nota="cambio")).json()["control"]["version"] == 2
    assert call(client, CLOSE, dict(key, motivo="vendido")).json()["error"] == "conflicto"
    result = call(client, CLOSE, dict(key, version=2, motivo="vendido"), "chatgpt", OTHER)
    assert result.json()["control"]["estado"] == "vendido"
    assert call(client, LIST, {}).json()["controles"] == []
    with SessionLocal() as db:
        authors = db.scalars(select(User.username).join(ExpiryEvent, ExpiryEvent.actor_id == User.id)
                             .order_by(ExpiryEvent.id)).all()
        assert authors == ["CLAUDE", "CLAUDE", "CHATGPT"]


def test_offer_suggestions(chat, monkeypatch):
    client, local = chat
    operation = "sugerir_ofertas"
    day = date(2026, 12, 15)
    monkeypatch.setattr("app.services.expiries.today", lambda: day)
    assert call(client, operation, {}, token=OTHER).status_code == 401
    assert call(client, operation, {"dias": 30}).status_code == 422
    items = [{"producto_id": local, "vence": "2026-12-16"}]
    with SessionLocal() as db:
        for key, offsets in enumerate(((1, 3), (15,), (16,), (0, 2), (-1, 2), (4,)), 1):
            product = RestockProduct(source="dulce-salado", external_id=str(key),
                                     catalog_status="active", name=f"Ficha {key}",
                                     name_key=str(key), search_text=str(key))
            db.add(product)
            db.flush()
            for offset in offsets:
                items.append({"producto_id": product.id, "vence": (day + timedelta(days=offset)).isoformat()})
        db.commit()
    results = call(client, CREATE, {"items": items}).json()["resultados"]
    closed = results[-1]["control"]
    assert "control" in call(client, CLOSE, {"id": closed["id"], "version": closed["version"],
                                             "motivo": "vendido"}).json()
    assert call(client, operation, {}).json() == {"productos": [
        {"external_id": "1", "vence": "2026-12-16", "dias": 1},
        {"external_id": "2", "vence": "2026-12-30", "dias": 15},
    ]}


def test_notice_batch_and_correction(chat, monkeypatch):
    client, product = chat
    day = date(2026, 12, 16)
    monkeypatch.setattr("app.services.expiries.today", lambda: day)
    item = dict(producto_id=product, vence="2027-06-01")
    items = [item, dict(item, cantidad=12, unidad="unidades"), dict(item, cantidad=5, unidad="kg"),
             dict(item, cantidad=4.9, unidad="kg"), dict(item, vence="2026-12-20"), dict(item, vence="2026-12-15")]
    assert call(client, "sugerir_aviso", {"items": items}, token=OTHER).status_code == 401
    for invalid in ([], [item] * 21, [dict(item, avisar_dias=2)], [dict(item, vence="2026-02-29")]):
        assert call(client, "sugerir_aviso", {"items": invalid}).status_code == 422
    results = call(client, "sugerir_aviso", {"items": items}).json()["resultados"]
    assert [r["dias"] for r in results] == [30, 90, 90, 30, 4, 0]
    assert "Sin ventas" in results[1]["motivo"] and "entra en aviso" in results[-1]["motivo"]
    assert call(client, LIST, {}).json()["controles"] == []
    item.update(vence="2027-02-01", avisar_dias=60)
    for bad in (0, 366, 1.5, True, "12"):
        assert "error" in call(client, CREATE, {"items": [dict(item, avisar_dias=bad)]}).json()["resultados"][0]
    row = call(client, CREATE, {"items": [item]}).json()["resultados"][0]["control"]
    assert row["en_aviso"] and row["avisar_dias"] == 60
    args = {"id": row["id"], "version": row["version"], "avisar_dias": 10}
    assert not call(client, EDIT, args).json()["control"]["en_aviso"]
    row = call(client, LIST, {"dias": 60}).json()["controles"][0]
    assert not row["en_aviso"] and row["avisar_dias"] == 10
    with SessionLocal() as db:
        event = db.scalar(select(ExpiryEvent).where(ExpiryEvent.action == "edit"))
        assert event.before["notice_days"] == 60 and event.after["notice_days"] == 10


def test_expenses_access_and_retries(chat, monkeypatch):
    from app.models.business import BusinessEntry, Supplier
    from app.services.listings import business_today

    client, _ = chat
    day = business_today().isoformat()

    def expense(name, args, channel="claude", token=TOKEN):
        return client.post(f"/interno/egresos/{channel}/{name}", json=args,
                           headers={"Authorization": "Bearer " + token})

    monkeypatch.delenv("EGRESOS_CANALES", raising=False)
    for op in expiry_chat.EXPENSE_OPERATIONS:
        assert expense(op, {}).status_code == 404
    monkeypatch.setenv("EGRESOS_CANALES", "otro, claude ")
    register, listing = "registrar_egreso", "listar_egresos"
    assert expense(listing, {}, "chatgpt", OTHER).status_code == 404
    assert expense(listing, {}, token=OTHER).status_code == 401
    with SessionLocal.begin() as db:
        db.add_all([Supplier(name="Casa A", name_key="casa a"), Supplier(name="Casa B", name_key="casa b", active=False)])
        db.add(BusinessEntry(kind="sale", amount=300, entry_date=business_today(), entry_key="test-sale"))
    result = expense("buscar_proveedor", {"texto": "CASA"}).json()
    assert result == {"proveedores": [{"id": 1, "nombre": "Casa A"}]}
    data = dict(fecha=day, monto=123.45, tipo="blanco", proveedor_id=1, descripcion="Flete")
    for bad in (dict(tipo="otro"), dict(proveedor_id=2), dict(monto=0), dict(monto=1.001), dict(monto=True),
                dict(monto="12"), dict(fecha="2026-02-29"), dict(descripcion=" "), dict(kind="sale"), dict(id=1)):
        assert expense(register, data | bad).status_code == 422
    for args in (data, dict(data, clave="otro")):
        first = expense(register, args)
        assert first.status_code == 200
        assert first.json()["ya_registrado"] is False
        again = expense(register, args).json()
        assert again["ya_registrado"] is True and again["egreso"] == first.json()["egreso"]
    assert expense(register, dict(data, clave="otro", monto=42)).status_code == 422
    assert expense(listing, dict(desde="2026-01-01", hasta="2026-04-04")).status_code == 422
    assert expense(listing, dict(desde="2026-01-01", hasta="2026-04-03")).status_code == 200
    report = expense(listing, {}).json()
    assert report["total"] == "246.90" and len(report["filas"]) == 2
    assert report["filas"][0]["proveedor"] == "Casa A"
    with SessionLocal.begin() as db:
        row = db.get(BusinessEntry, report["filas"][0]["id"])
        assert row.origin == "chat" and row.kind == "expense" and row.expense_type == "white"
        row.active = False
    assert expense(register, dict(data, clave="otro")).status_code == 422
    assert expense(listing, {}).json()["total"] == "123.45"
    other = dict(fecha=day, tipo="negro", monto=25, descripcion="Traslado")
    assert expense(register, other).json()["egreso"]["tipo"] == "negro"
    assert expense(register, dict(other, monto=25.0)).status_code == 200
    assert expense(listing, {}).json()["total"] == "148.45"


@pytest.fixture
def personal(chat):
    with SessionLocal.begin() as db:
        db.add_all([
            User(username="ana", role="operator", password_hash="!"),
            User(username="baja", role="operator", password_hash="!", active=False),
            User(username="jefe", role="admin", password_hash="!"),
        ])
    return chat


@pytest.mark.parametrize("path", [ROOT + "claude/" + LIST, "/interno/egresos/claude/listar_egresos"])
def test_personal_operator_access(personal, monkeypatch, path):
    client, _ = personal
    monkeypatch.setenv("EGRESOS_CANALES", "claude,chatgpt")

    def post(*operators, token=TOKEN):
        headers = [("Authorization", "Bearer " + token)] + [("X-Operador", name) for name in operators]
        return client.post(path, json={}, headers=headers)

    assert post("desconocido", token=OTHER).status_code == 401
    assert post("ana").status_code == 200
    for names in [("",), ("desconocido",), ("baja",), ("jefe",), ("ana", "ana")]:
        response = post(*names)
        assert response.status_code == 403
        assert response.json()["detail"] == "Operador no habilitado"
    monkeypatch.setenv("VENC_CLAUDE_OPERADORES", "otro, ana ")
    assert post("ana").status_code == 200
    assert post("CHATGPT").status_code == 403
    assert post().status_code == 200
    monkeypatch.setenv("VENC_CLAUDE_OPERADORES", "")
    assert post("ana").status_code == 403
    headers = {"Authorization": "Bearer " + OTHER, "X-Operador": "ana"}
    other_path = path.replace("/claude/", "/chatgpt/")
    assert client.post(other_path, json={}, headers=headers).status_code == 200
    monkeypatch.setenv("VENC_CHATGPT_OPERADORES", "otro")
    assert client.post(other_path, json={}, headers=headers).status_code == 403


@pytest.mark.parametrize("expense", [False, True])
def test_personal_authors_and_retries(personal, monkeypatch, expense):
    from app.models.business import BusinessEntry

    client, product = personal
    monkeypatch.setenv("EGRESOS_CANALES", "claude")
    monkeypatch.setenv("VENC_CLAUDE_OPERADORES", "ana")
    if expense:
        path = "/interno/egresos/claude/registrar_egreso"
        data = dict(fecha="2026-12-01", monto=50, tipo="negro", descripcion="Viaje", clave="misma")
        model = BusinessEntry
    else:
        path = ROOT + "claude/" + CREATE
        data = {"items": [dict(producto_id=product, vence="2030-01-01", clave="misma")]}
        model = Expiry

    def create(headers):
        result = client.post(path, json=data, headers=headers).json()
        return (result["egreso"] if expense else result["resultados"][0]["control"])["id"]

    headers = {"Authorization": "Bearer " + TOKEN}
    first = create(headers)
    if not expense:
        data["items"][0]["vence"] = "2030-02-01"
    headers["X-Operador"] = "ana"
    second = create(headers)
    assert second != first and create(headers) == second
    with SessionLocal() as db:
        authors = db.scalars(select(User.username).join(model, model.created_by == User.id)
                             .order_by(model.id)).all()
        assert authors == ["CLAUDE", "ana"]
        if not expense:
            assert db.scalar(select(ExpiryEvent.actor_id).where(
                ExpiryEvent.expiry_id == second)) == db.get(Expiry, second).created_by
