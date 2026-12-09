from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models.billing import utcnow
from app.models.mostral_pos import PosCashShift
from app.models.restock import RestockProduct
from app.services.access import COOKIE, create_user, start_session
from app.services.listings import business_today
from app.services.mostral_pos_history import GROUPS, HistoryFilters, read_history
from app.services.restock_catalog import SOURCE
from test_credit_accounts import person
from test_mostral_pos_access import identities, pos
from test_mostral_pos_cash import desks, open_desk, post_movement
from test_mostral_pos_close import checkpoint, close_command, get_report, post_close
from test_mostral_pos_corrections import allocation, correction, correction_path
from test_mostral_pos_credit_payments import cash, collection, fiado
from test_mostral_pos_credits import CUSTOMERS
from test_mostral_pos_sales import SALES, sale, seller_desk


HISTORY = "/caja-mostral/ventas"


def open_line(category, amount):
    return {"kind": "open", "category": category, "description": f"Venta libre {category}", "amount": amount}


def seed_history(pos, front, back, operators):
    day = business_today()
    shift = open_desk(pos, front)
    first = seller_desk(pos, front, operators)
    second = seller_desk(pos, back, operators, "fiados")
    original = sale(first, shift)
    assert pos.post(SALES, headers=first.headers, json=original).status_code == 201

    newer = sale(second, shift, catalog_revision="0008", total="510.00", lines=[
        original["lines"][0] | {"net_grams": 200, "reference_price": "120.00", "amount": "240.00"},
        original["lines"][1] | {"units": 1, "reference_price": "150.00", "amount": "150.00"},
        open_line("Repostería", "120.00"),
    ], payments=[cash("510.00")])
    account = person("Cuenta ficticia para reportes")
    purchase = fiado(second, shift, account, amount="250.00") | {"station_sale_seq": 2}
    payment = collection(second, shift, account, amount="80.00")
    refund = correction(back, shift, original, [(1, 50)], [allocation(1, "50.01")])
    movement = front.movement(shift, amount="20.00", occurred_at=utcnow().isoformat())
    withdrawal = back.movement(shift, kind="withdrawal", amount="10.00", occurred_at=utcnow().isoformat())
    for command in (newer, purchase):
        assert pos.post(SALES, headers=second.headers, json=command).status_code == 201
    assert pos.post(f"{CUSTOMERS}/{account}/payments", headers=second.headers, json=payment).status_code == 201
    assert pos.post(correction_path(original), headers=back.headers, json=refund).status_code == 201
    for desk, command in ((front, movement), (back, withdrawal)):
        assert post_movement(pos, desk, command).status_code == 201
    checkpoint(pos, first, shift, 1)
    checkpoint(pos, second, shift, 2, pending=1)
    with SessionLocal() as db:
        db.add(RestockProduct(name="Chocolate", name_key="chocolate", search_text="chocolate",
                              source=SOURCE, external_id="00012", catalog_status="active",
                              catalog_category_name="Chocolatería"))
        create_user(db, "consulta-restringida", "pruebas-operador", role="operator")
    return {"day": day, "shift": shift, "original": original, "newer": newer, "refund": refund, "payment": payment,
            "deposit": movement, "withdrawal": withdrawal, "purchase": purchase, "second": second}


def read_range(day, group="day", *, station=None, operator=None, page=1):
    with SessionLocal() as db:
        return read_history(db, HistoryFilters(day, day, station, operator), group, page=page, group_page=1, sync_page=1)


def test_dashboard_reconciles_two_stations_and_historical_prices(pos, desks, identities, client):
    front, back, _ = desks
    sample = seed_history(pos, front, back, identities[2])
    day, shift = sample["day"], sample["shift"]
    filtered = f"{HISTORY}?desde={day}&hasta={day}"
    history = read_range(day)
    assert history["operations"].total == 7
    assert history["totals"].gross == Decimal("1160.03")
    assert history["totals"].sales_net == Decimal("1110.02")
    [pending] = history["synchronization"].items
    assert (pending.shift_id, pending.name, pending.pending_operations) == (UUID(shift), "Puesto de apoyo", 1)

    products = {row.presentation: row for row in read_range(day, "product")["breakdown"].items}
    assert (products["00012"].quantity, products["00012"].line_kind, products["00012"].net) == (
        300, "weight", Decimal("340.01"))
    assert (products["00030"].quantity, products["00030"].line_kind, products["00030"].net) == (
        3, "unit", Decimal("350.00"))
    categories = {(row.label, row.source): row.net for row in read_range(day, "category")["breakdown"].items}
    assert categories == {("Chocolatería", "Catálogo actual"): Decimal("340.01"),
                          ("Sin rubro registrado", "Sin referencia"): Decimal("350.00"),
                          ("Cotillón", "Venta libre"): Decimal("300.01"),
                          ("Repostería", "Venta libre"): Decimal("120.00")}
    media = {row.label: row for row in read_range(day, "method")["breakdown"].items}
    assert (media["cash"].gross, media["cash"].returns, media["cash"].net, media["cash"].collections) == (
        Decimal("910.03"), Decimal("50.01"), Decimal("860.02"), Decimal("80.00"))
    assert media["on_account"].net == Decimal("250.00")
    assert read_range(day, "station", station=back.station[0])["totals"].sales_net == Decimal("709.99")
    assert read_range(day, "operator", operator=sample["second"].operator)["totals"].sales_net == Decimal("760.00")
    assert read_range(day - timedelta(days=1))["operations"].total == 0

    for group in GROUPS:
        response = client.get(f"{filtered}&por={group}")
        assert response.status_code == 200
        assert all(value in response.text for value in ("$ 1.110,02", "Puesto de apoyo", "1 por sincronizar"))
    for key, value in (("original", "$ 100,01"), ("newer", "$ 120,00"), ("refund", "Ver venta original"),
                       ("payment", "Detalle del abono"), ("deposit", "Prueba de caja"), ("withdrawal", "Prueba de caja")):
        detail = client.get(f"{HISTORY}/{sample[key]['operation_id']}?desde={day}&hasta={day}")
        assert detail.status_code == 200 and value in detail.text
        assert f"{HISTORY}?desde={day}&amp;hasta={day}#historial" in detail.text

    checkpoint(pos, sample["second"], shift, 2)
    assert post_close(pos, front, close_command(front, shift, [(front, 1), (back, 2)], "1950.02")).status_code == 201
    close = get_report(pos, front, shift)
    assert close["shift"]["expected_cash"] == "1950.02"
    assert read_range(day)["synchronization"].total == 0
    for field, amount in close["totals"].items():
        assert history["totals"]._mapping[field] == Decimal(amount), field

    operation_path = f"{HISTORY}/{sample['original']['operation_id']}"
    with (TestClient(app) as anonymous, TestClient(app) as restricted, SessionLocal() as db):
        assert all(anonymous.get(path, follow_redirects=False).status_code == 303 for path in (HISTORY, operation_path))
        operator = create_user(db, "otro-operador", "pruebas-operador", role="operator")
        token, _ = start_session(db, operator)
        restricted.cookies.set(COOKIE, token)
        assert all(restricted.get(path).status_code == 403 for path in (HISTORY, operation_path))
    assert client.get(f"{HISTORY}/{uuid4()}").status_code == 404


def test_pending_late_sale_and_pagination_keep_scope(pos, desks, identities, client):
    front, back, _ = desks
    shift = open_desk(pos, front)
    seller = seller_desk(pos, front, identities[2])
    day = business_today() - timedelta(days=1)
    # Un turno que se prolonga después de medianoche conserva la fecha de apertura.
    with SessionLocal.begin() as db:
        db.get(PosCashShift, UUID(shift)).business_date = day
    for seq in range(1, 27):
        command = sale(seller, shift, station_sale_seq=seq)
        assert pos.post(SALES, headers=seller.headers, json=command).status_code == 201
    late = sale(seller, shift, station_sale_seq=27)
    checkpoint(pos, seller, shift, 26)
    checkpoint(pos, back, shift)
    assert post_close(pos, front, close_command(front, shift, [(front, 26), (back, 0)], "11400.78")).status_code == 201
    assert pos.post(SALES, headers=seller.headers, json=late).status_code == 409
    second_page = read_range(day, page=2)
    assert second_page["totals"].gross == Decimal("10400.78")
    assert (second_page["operations"].total, len(second_page["operations"].items)) == (26, 1)
    assert second_page["synchronization"].items[0].late_sales == 1
    assert client.get(f"{HISTORY}/{late['operation_id']}").status_code == 404
    filtered = client.get(HISTORY, params={"desde": day, "hasta": day, "puesto": front.station[0], "por": "product"})
    assert f"puesto={front.station[0]}&amp;por=product&amp;page=2" in filtered.text
    assert read_range(business_today())["operations"].total == 0
    confirmed = client.post(f"/caja-mostral/{shift}/ventas-tardias/{late['operation_id']}",
                            data={"note": "Conciliación ficticia"}, follow_redirects=False)
    assert confirmed.status_code == 303
    assert read_range(day)["totals"].gross == Decimal("10800.81")
    assert read_range(day)["synchronization"].total == 0
    assert get_report(pos, front, shift)["shift"]["expected_cash"] == "11400.78"
