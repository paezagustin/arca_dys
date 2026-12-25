"""Secciones de gestión del chat: contrato, permisos por canal, repetición y versiones."""
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core import expiry_chat
from app.core.database import SessionLocal
from app.main import app
from app.models.business import BusinessEntry, Supplier
from app.models.credits import CreditMovement
from app.models.payment import Payment
from app.models.registers import SalaryPayment
from app.models.supplier_prices import ReceivedOrder
from app.services import dys_prices
from app.services.listings import business_today
from app.services.restock_catalog import CatalogProduct
from tests.test_expiry_chat import OTHER, TOKEN, chat  # noqa: F401
from tests.test_mostral_pos_access import identities, pos  # noqa: F401
from tests.test_mostral_pos_cash import desks  # noqa: F401
from tests.test_mostral_pos_history import seed_history
from tests.test_supplier_prices import add_supplier, seed_presentations

ALL = ",".join(expiry_chat.SECTIONS)
SECTION = {op: name for name, ops in reversed(expiry_chat.SECTIONS.items()) for op in ops}
TODAY = business_today()


@pytest.fixture
def ask(chat, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CHAT_SECCIONES_CLAUDE", ALL)
    monkeypatch.setenv("CHAT_SECCIONES_CHATGPT", "fiados, faltantes")
    client, product = chat

    def run(operation, status=200, channel="claude", section=None, **args):
        token = TOKEN if channel == "claude" else OTHER
        response = client.post(f"/interno/{section or SECTION[operation]}/{channel}/{operation}",
                               json=args, headers={"Authorization": "Bearer " + token})
        assert response.status_code == status, response.text
        return response.json() if status == 200 else None
    run.product, run.client = product, client
    return run


def test_sections_are_off_by_default_and_per_channel(ask, monkeypatch):
    assert ask("buscar_fiado", channel="chatgpt")["cuentas"] == []
    ask("resumen_negocio", 404, channel="chatgpt")
    ask("registrar_venta_dia", 404, channel="chatgpt", fecha=str(TODAY), efectivo=1)
    monkeypatch.delenv("CHAT_SECCIONES_CLAUDE")
    for operation in SECTION:
        ask(operation, 404)
    # Apagada responde igual que si no existiera, también sin credenciales.
    assert ask.client.post("/interno/fiados/claude/buscar_fiado", json={}).status_code == 404


def test_every_operation_is_strict_and_needs_the_operator(ask, monkeypatch):
    for operation in SECTION:
        expiry_chat._buckets.clear()
        ask(operation, 422, campo_inventado=1)
        assert ask.client.post(f"/interno/{SECTION[operation]}/claude/{operation}", json={}).status_code == 401
    monkeypatch.setenv("VENC_CLAUDE_USUARIO", "inexistente")
    ask("buscar_fiado", 503)


def test_credit_account_flow(ask):
    created = ask("guardar_persona_fiado", nombre="Marta Prueba", celular="2920111222", limite=5000)
    who = created["persona"]
    assert not created["ya_registrado"] and who["limite"] == "5000.00" and who["saldo"] == "0.00"
    assert ask("guardar_persona_fiado", nombre="Marta Prueba", celular="2920111222", limite=5000)["ya_registrado"]
    similar = ask("guardar_persona_fiado", nombre="Marta Prueba", referencia="otra")
    assert similar["error"] == "duplicado" and similar["parecidas"][0]["persona_id"] == who["persona_id"]

    buy = dict(persona_id=who["persona_id"], version=who["version"], importe=6000, detalle="Masitas")
    first = ask("registrar_fiado", **buy)
    assert first["saldo"] == "6000.00" and first["supera_limite"] and first["movimiento"]["editable"]
    again = ask("registrar_fiado", **buy)
    assert again["ya_registrado"] and again["movimiento"]["movimiento_id"] == first["movimiento"]["movimiento_id"]
    # La repetición se reconoce aunque el asistente haya releído la versión nueva.
    assert ask("registrar_fiado", **dict(buy, version=first["version"]))["ya_registrado"]
    assert ask("registrar_fiado", **dict(buy, importe=1))["error"] == "conflicto"
    second = ask("registrar_fiado", **dict(buy, version=first["version"], clave="otra"))
    assert second["saldo"] == "12000.00" and not second["ya_registrado"]

    move = second["movimiento"]
    fixed = ask("corregir_movimiento_fiado", movimiento_id=move["movimiento_id"], version=move["version"],
                persona_version=second["version"], importe=1000)
    assert fixed["saldo"] == "7000.00" and fixed["movimiento"]["detalle"] == "Masitas"
    stale = ask("eliminar_movimiento_fiado", movimiento_id=move["movimiento_id"], version=move["version"],
                persona_version=second["version"])
    assert stale["error"] == "conflicto"
    gone = ask("eliminar_movimiento_fiado", movimiento_id=move["movimiento_id"],
               version=fixed["movimiento"]["version"], persona_version=fixed["version"])
    assert gone["saldo"] == "6000.00"

    over = dict(persona_id=who["persona_id"], version=gone["version"])
    assert ask("registrar_pago_fiado", **over, importe=6001)["error"] in {"datos_invalidos", "conflicto"}
    ask("registrar_pago_fiado", 422, **over)
    ask("registrar_pago_fiado", 422, **over, importe=5, saldar=True)
    part = ask("registrar_pago_fiado", **over, importe=1000)
    assert part["saldo"] == "5000.00"
    listed = ask("buscar_fiado", texto="marta")
    assert listed["saldo_total"] == "5000.00" and listed["total"] == 1
    assert "5.000" in ask("mensaje_fiado", persona_id=who["persona_id"])["mensaje"]
    settle = dict(persona_id=who["persona_id"], version=part["version"], saldar=True)
    assert ask("registrar_pago_fiado", **settle)["saldo"] == "0.00"
    assert ask("registrar_pago_fiado", **settle)["ya_registrado"]
    assert ask("buscar_fiado", estado="sin_deuda")["total"] == 1
    history = ask("ver_fiado", persona_id=who["persona_id"], historial=True)
    assert history["persona"]["saldo"] == "0.00" and history["movimientos"][0]["tipo"] == "payment"

    edited = ask("guardar_persona_fiado", persona_id=who["persona_id"], version=history["persona"]["version"],
                 nombre="Marta P.")["persona"]
    assert edited["celular"] and edited["limite"] == "5000.00"
    with SessionLocal() as db:
        assert set(db.scalars(select(CreditMovement.actor))) == {"CLAUDE (chat)"}
    assert ask("ver_fiado", persona_id=99999)["error"]


def test_missing_products_and_supplier_order(ask):
    supplier = add_supplier()
    item = dict(producto_id=ask.product, cantidad=2, unidad="bolsas")
    done = ask("registrar_faltantes", items=[item, item, {"producto_id": 99999}])["resultados"]
    assert not done[0]["ya_registrado"] and done[1]["ya_registrado"] and done[2]["error"]
    row = done[0]["faltante"]
    found = ask("buscar_producto_faltante", texto="harina")["productos"][0]
    assert found["pendiente"] and found["faltante_id"] == row["faltante_id"]
    changed = ask("cambiar_faltante", faltante_id=row["faltante_id"], version=row["version"], nota="la común")["faltante"]
    assert (Decimal(changed["cantidad"]), changed["unidad"], changed["nota"]) == (2, "bolsas", "la común")
    assert ask("cambiar_faltante", faltante_id=row["faltante_id"], version=row["version"], nota="x")["error"] == "conflicto"
    ask("cambiar_faltante", 422, faltante_id=row["faltante_id"], version=1, cantidad=True)

    assert ask("asociar_productos_proveedor", proveedor_id=supplier, producto_ids=[ask.product])["asociados"] == 1
    new = dict(nombre="Azúcar impalpable", presentacion="1 kg", proveedor_ids=[supplier], cantidad=3)
    sugar = ask("crear_producto_faltante", **new)
    assert sugar["faltante"] and sugar["producto"]["proveedores"][0]["proveedor_id"] == supplier
    assert ask("crear_producto_faltante", **new)["ya_registrado"]
    repeat = ask("crear_producto_faltante", **dict(new, clave="nueva"))
    assert repeat["error"] == "duplicado" and repeat["parecidos"]
    assert ask("listar_faltantes", proveedor_id=supplier)["total"] == 2
    assert ask("listar_faltantes", sin_proveedor=True)["total"] == 0

    draft = ask("preparar_pedido_proveedor", proveedor_id=supplier)
    assert "Harina — 2 — la común" in draft["mensaje"]
    order = dict(proveedor_id=supplier, proveedor_version=draft["proveedor"]["version"],
                 items=[{k: i[k] for k in ("faltante_id", "version", "producto_version")} for i in draft["items"]])
    placed = ask("registrar_pedido_proveedor", **order)
    assert not placed["ya_registrado"]
    assert ask("registrar_pedido_proveedor", **order)["pedido"] == placed["pedido"]
    assert ask("listar_faltantes")["total"] == 0
    ordered = ask("listar_faltantes", estado="pedidos")
    assert ordered["total"] == 2 and ordered["faltantes"][0]["pedido"]["pedido_id"] == placed["pedido"]["pedido_id"]
    lines = ask("historial_pedidos_proveedor", pedido_id=placed["pedido"]["pedido_id"])["renglones"]
    assert {line["nombre"] for line in lines} == {"Harina", "Azúcar impalpable"}
    assert ask("historial_pedidos_proveedor", proveedor_id=supplier)["pedidos"][0]["renglones"] == 2


def test_missing_product_can_be_registered_again_another_day(ask, monkeypatch):
    from app.api.chat import faltantes
    item = [dict(producto_id=ask.product, cantidad=1)]
    first = ask("registrar_faltantes", items=item)["resultados"][0]["faltante"]
    ask("cambiar_faltante", faltante_id=first["faltante_id"], version=first["version"], cancelar=True)
    monkeypatch.setattr(faltantes, "business_today", lambda: TODAY + timedelta(days=7))
    second = ask("registrar_faltantes", items=item)["resultados"][0]
    assert not second["ya_registrado"] and second["faltante"]["faltante_id"] != first["faltante_id"]


def test_suppliers_never_change_bank_details(ask):
    for field in ("cbu", "alias"):
        ask("guardar_proveedor", 422, nombre="Molino", **{field: "x"})
    ask("guardar_proveedor", 422)
    row = ask("guardar_proveedor", nombre="Molino", contacto="2920 11")["proveedor"]
    assert ask("guardar_proveedor", nombre=" molino ")["existente"]["proveedor_id"] == row["proveedor_id"]
    with SessionLocal.begin() as db:
        db.get(Supplier, row["proveedor_id"]).alias = "molino.mp"
    saved = ask("guardar_proveedor", proveedor_id=row["proveedor_id"], version=row["version"], notas="Martes")["proveedor"]
    assert (saved["nombre"], saved["contacto"], saved["notas"]) == ("Molino", "2920 11", "Martes")
    assert ask("guardar_proveedor", proveedor_id=row["proveedor_id"], version=row["version"], notas="y")["error"] == "conflicto"
    assert ask("ver_proveedor", proveedor_id=row["proveedor_id"])["alias"] == "molino.mp"
    for section in ("proveedores", "faltantes", "precios"):
        assert ask("buscar_proveedor", section=section, texto="molino")
    ask("buscar_proveedor", 404, section="proveedores", channel="chatgpt", texto="molino")


def test_daily_sales_expenses_and_summary(ask, monkeypatch):
    day = str(TODAY)
    assert ask("sugerir_venta_dia")["ya_registrada"] is None
    ask("registrar_venta_dia", 422, fecha=day)
    sale = dict(fecha=day, efectivo=1000, mercado_pago=500)
    first = ask("registrar_venta_dia", **sale)
    assert first["venta"]["total"] == "1500.00" and ask("registrar_venta_dia", **sale)["ya_registrado"]
    clash = ask("registrar_venta_dia", fecha=day, efectivo=7)
    assert clash["error"] == "duplicado" and clash["existente"]["id"] == first["venta"]["id"]
    row = first["venta"]
    fixed = ask("registrar_venta_dia", fecha=day, id=row["id"], version=row["version"], fiado=100)["venta"]
    assert (fixed["total"], fixed["efectivo"]) == ("1600.00", "1000.00")
    assert ask("registrar_venta_dia", fecha=day, id=row["id"], version=row["version"], fiado=1)["error"] == "conflicto"
    assert ask("sugerir_venta_dia")["ya_registrada"]["id"] == row["id"]

    monkeypatch.setenv("EGRESOS_CANALES", "claude")
    expense = ask("registrar_egreso", section="egresos", fecha=day, monto=300, tipo="negro", descripcion="Harina")["egreso"]
    edited = ask("corregir_egreso", id=expense["id"], version=expense["version"], monto=250.5)["egreso"]
    assert (edited["monto"], edited["tipo"], edited["descripcion"]) == ("250.50", "negro", "Harina")
    assert ask("listar_egresos", section="egresos")["filas"][0]["version"] == edited["version"]
    assert ask("eliminar_registro_gestion", id=expense["id"], version=edited["version"], tipo="venta")["error"] == "conflicto"

    pay = dict(empleado="Francisco", importe=400, fecha=day)
    wage = ask("registrar_sueldo", **pay)
    assert ask("registrar_sueldo", **pay)["sueldo"] == wage["sueldo"]
    ask("registrar_sueldo", 422, empleado="Otra", importe=1)
    report = ask("resumen_negocio", desde=day, hasta=day)
    assert report["ventas"]["total"] == "1600.00" and report["egresos"]["negro"] == "250.50"
    assert report["sueldos"]["total"] == "400.00" and report["ganancia"] == "949.50"
    assert report["anterior"]["ventas"] is None and report["variacion_pct"]["ventas"] is None
    assert ask("listar_ventas_dia")["total"] == 1
    assert ask("resumen_negocio", desde="2020-01-01")["error"] == "datos_invalidos"

    assert ask("eliminar_sueldo", id=wage["sueldo"]["id"], version=wage["sueldo"]["version"])["eliminado"]
    assert ask("listar_sueldos")["filas"] == []
    assert ask("eliminar_registro_gestion", id=expense["id"], version=edited["version"], tipo="egreso")["eliminado"]
    with SessionLocal() as db:
        assert set(db.scalars(select(BusinessEntry.origin))) == {"chat"}
        assert db.scalar(select(func.count()).select_from(SalaryPayment)) == 1


def test_counter_reads(ask, pos, desks, identities):  # noqa: F811
    sample = seed_history(pos, desks[0], desks[1], identities[2])
    data = ask("ventas_mostral", agrupar="medio")
    assert data["totales"]["gross"] == "1160.03" and data["operaciones"]["total"] == 7
    station = data["puestos"][0]["puesto_id"]
    assert ask("ventas_mostral", puesto_id=station)["operaciones"]["total"] < 7
    for command in ("original", "refund", "payment", "deposit"):
        key = next(v for k, v in sample[command].items() if k in ("operation_id", "sale_id", "id"))
        assert ask("ver_operacion_mostral", operacion_id=str(key))["operacion"]
    assert ask("ver_operacion_mostral", operacion_id=str(uuid4()))["error"] == "no_encontrado"
    ask("ver_operacion_mostral", 422, operacion_id=5)
    shift = ask("listar_turnos_caja")["turnos"][0]
    assert ask("ver_turno_caja", turno_id=shift["turno_id"])
    assert ask("ver_turno_caja", turno_id=str(uuid4()))["error"] == "no_encontrado"
    assert len(ask("estado_puestos")["puestos"]) >= 2


def test_received_order_to_publication(ask, monkeypatch):
    class Fake:
        price = 300

        def product(self, product_id):
            return dys_prices.PriceState(product_id, self.price, "a" * 64, True)

    fake = Fake()
    monkeypatch.setattr(dys_prices, "configured_client", lambda: fake)
    product = CatalogProduct("60", "Rocklets", sale_unit="unidad")
    monkeypatch.setattr(app.state, "restock_product_fetch", lambda key: product)
    key = seed_presentations(product)["60"][0]
    supplier = add_supplier()
    order = dict(proveedor_id=supplier, fecha=str(TODAY), lineas=[
        dict(nombre="Rocklets x 10", cantidad=2, costo=1000.5, factor=10, recargo_pct=50,
             iva_incluido=True, unidad_venta="unidad")])
    first = ask("cargar_pedido_recibido", **order)
    assert ask("cargar_pedido_recibido", **order) | {"mensaje": 0} == first | {"ya_registrado": True, "mensaje": 0}
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ReceivedOrder)) == 1
    assert ask("listar_pedidos_recibidos", proveedor_id=supplier)["total"] == 1
    order_id = first["pedido_id"]
    line = ask("ver_pedido_recibido", pedido_id=order_id)["renglones"][0]
    assert line["costo"] == "1000.50" and line["propuesta"]
    change = dict(pedido_id=order_id, lineas=[dict(posicion=1, version=line["version"], precio=200)])
    assert ask("proponer_precios_pedido", **change)["guardadas"] == 1
    assert ask("proponer_precios_pedido", **change)["error"] == "conflicto"
    line = ask("ver_pedido_recibido", pedido_id=order_id)["renglones"][0]
    assert line["propuesta"] == "200.00" and line["recargo_pct"].startswith("50")
    live = ask("buscar_ficha_precio", texto="rock")["productos"][0]
    assert ask("ver_ficha_precio", producto_id=key) == live
    approval = dict(posicion=1, version=line["version"], producto_id=key, revision=live["revision"],
                    precio_esperado=int(Decimal(live["precio_esperado"])), unidad=live["unidad"])
    fake.price = 301
    assert ask("aprobar_precios_pedido", pedido_id=order_id, lineas=[approval])["error"] == "conflicto"
    fake.price = 300
    assert ask("aprobar_precios_pedido", pedido_id=order_id, lineas=[
        {k: approval[k] for k in ("posicion", "version", "producto_id")}])["error"] == "datos_invalidos"
    assert ask("aprobar_precios_pedido", pedido_id=order_id, lineas=[approval])["encoladas"] == 1
    assert ask("aprobar_precios_pedido", pedido_id=order_id, lineas=[approval])["error"] == "conflicto"
    assert ask("ver_pedido_recibido", pedido_id=str(uuid4()))["error"] == "no_encontrado"
    assert ask("cambios_de_costo")["proveedores"] and "cambios" in ask("cambios_de_costo", proveedor_id=supplier)


def test_payments_hide_the_payer(ask):
    from app.models.billing import utcnow
    with SessionLocal.begin() as db:
        db.add(Payment(id_payment_mp="123", date_approved=utcnow(), mont=Decimal("50"), status="approved"))
    data = ask("listar_cobros_mp")
    assert data["cantidad"] == 1 and data["importe_total"] == "50.00"
    assert set(data["cobros"][0]) == {"id", "pago_mp", "fecha", "importe", "facturado"}
    assert ask("listar_cobros_mp", facturado="si")["cantidad"] == 0
    assert ask("listar_facturas")["facturas"] == []
