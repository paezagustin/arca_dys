from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.core.database import SessionLocal
from app.core.mostral_pos import PREFIX
from app.main import app
from app.models.credits import CreditCustomer, CreditLegacyLink, CreditMovement
from app.models.mostral_pos import PosOperation
from app.models.registers import CustomerCredit
from app.services import credits, mostral_pos_credits
from app.services.mostral_pos_access import Permission, provision_operator
from test_credit_accounts import add, draft, legacy, person
from test_mostral_pos_access import PASSWORD, credentials, identities, pos, token
from test_mostral_pos_cash import simultaneous


CUSTOMERS = PREFIX + "/credit-customers"
OPERATIONS = PREFIX + "/operations"


def creator(pos, station):
    with SessionLocal() as db:
        operator_id = provision_operator(db, username="alta-fiados", password=PASSWORD,
                                         permissions=[Permission.CREATE_CREDIT_CUSTOMER])
    return operator_id, credentials(station, token(pos, station, "alta-fiados"))


def create_command(station, operator_id, **values):
    return {"operation_id": str(uuid4()), "station_id": str(station[0]), "operator_id": str(operator_id),
            "occurred_at": "2026-12-07T15:30:00-03:00", "name": "celia pérez ficción", **values}


def test_create_retry_and_receipt_use_the_web_account(pos, identities, client):
    front, back, _ = identities
    operator_id, writer = creator(pos, front)
    command = create_command(front, operator_id, alias="Cuenta ficticia", phone="1198765432")
    first, second = simultaneous(*(lambda: pos.post(CUSTOMERS, headers=writer, json=command) for _ in range(2)))
    assert {first.status_code, second.status_code} == {200, 201}
    receipt = first.json()
    assert first.json() == second.json()
    assert receipt["operation_type"] == "create_customer" and type(receipt["resource_id"]) is int
    path = f"{OPERATIONS}/{command['operation_id']}"
    renewed = credentials(front, token(pos, front, "alta-fiados"))
    assert pos.get(path, headers=renewed).json() == receipt
    assert pos.get(path, headers=credentials(back, token(pos, back, "alta-fiados"))).status_code == 404
    conflict = pos.post(CUSTOMERS, headers=renewed, json=command | {"alias": "Otro detalle"})
    assert (conflict.status_code, conflict.json()["code"]) == (409, "operation_id_conflict")

    identifier = receipt["resource_id"]
    web = client.get(f"/fiados/{identifier}")
    assert web.status_code == 200 and "Celia Pérez Ficción" in web.text
    for station in (front, back):
        reader = credentials(station, token(pos, station, "fiados"))
        account = pos.get(f"{CUSTOMERS}/{identifier}", headers=reader).json()
        assert account == {"creation_id": command["operation_id"], "customer_id": identifier, "name": "Celia Pérez Ficción", "alias": "Cuenta ficticia",
                           "phone": "1198765432", "balance": "0.00", "version": 1}
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(CreditCustomer)) == 1
        assert db.scalar(select(func.count()).select_from(PosOperation)) == 1


def test_search_distinguishes_homonyms_and_creation_flags_name_or_phone(pos, identities):
    front, back, _ = identities
    operator_id, writer = creator(pos, front)
    reader = credentials(back, token(pos, back, "fiados"))
    first = person("Álex Díaz", alias="Panadería", phone="1192345678")
    second = person("Álex Díaz", alias="Repostería")
    short = person("Li", alias="Cuenta ejemplo")

    for query, expected in (("diaz ÁleX", [first, second]), ("panaderia diaz", [first]),
                            ("1192345678", [first]), ("%", [])):
        page = pos.get(CUSTOMERS, headers=reader, params={"q": query}).json()
        assert [item["customer_id"] for item in page["items"]] == expected
        assert page["next_cursor"] is None
    assert pos.get(f"{CUSTOMERS}/{first}", headers=reader).json()["alias"] == "Panadería"
    assert pos.get(f"{CUSTOMERS}/{second}", headers=reader).json()["alias"] == "Repostería"
    assert pos.get(f"{CUSTOMERS}/{short}", headers=reader).json()["phone"] is None
    for changes in ({"name": "Alex   Diaz"}, {"name": "Li"}, {"name": "Otro Nombre", "phone": "1192345678"}):
        command = create_command(front, operator_id, **changes)
        conflict = pos.post(CUSTOMERS, headers=writer, json=command)
        assert (conflict.status_code, conflict.json()["code"]) == (409, "customer_conflict")
        assert "1192345678" not in conflict.text
        assert pos.get(f"{OPERATIONS}/{command['operation_id']}", headers=writer).status_code == 404

    results = simultaneous(*(lambda: pos.post(CUSTOMERS, headers=writer, json=create_command(front, operator_id))
                             for _ in range(2)))
    assert {result.status_code for result in results} == {201, 409}
    assert next(result for result in results if result.status_code == 409).json()["code"] == "customer_conflict"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(CreditCustomer)) == 4
        assert db.scalar(select(func.count()).select_from(PosOperation)) == 1


def test_web_partial_payment_and_linked_history_are_visible_in_two_pos_sessions(pos, identities, client):
    identifier = person("Encarnación Ficticia")
    legacy_id, source_hash = legacy()
    unlinked_id, unlinked_hash = legacy(customer="Otra persona sin vincular")
    transferred = client.post(f"/fiados/anteriores/{legacy_id}/vincular",
                              data=draft(identifier, source_hash=source_hash), follow_redirects=False)
    assert transferred.status_code == 303
    purchase = add(identifier, amount="4.500")
    readers = [credentials(station, token(pos, station, "fiados")) for station in identities[:2]]
    account_path = f"{CUSTOMERS}/{identifier}"
    for reader in readers:
        assert pos.get(account_path, headers=reader).json()["balance"] == "13000.00"

    payment = draft(identifier, kind="payment", amount="3.000")
    preview = client.post("/fiados", data=payment)
    assert preview.status_code == 200 and "Confirmar pago" in preview.text
    assert pos.get(account_path, headers=readers[0]).json()["balance"] == "13000.00"
    paid = client.post("/fiados", data=payment | {"confirmed": "1"}, follow_redirects=False)
    assert paid.status_code == 303
    web = client.get(f"/fiados/{identifier}")
    assert "$ 10.000" in web.text and web.context["balance"] == 10000
    assert [original.id for original in web.context["originals"].items] == [legacy_id]
    for reader in readers:
        assert pos.get(account_path, headers=reader).json()["balance"] == "10000.00"
        moves = pos.get(account_path + "/movements", headers=reader).json()
        assert moves["next_cursor"] is None
        assert [(m["kind"], m["delta"]) for m in moves["items"]] == [
            ("payment", "-3000.00"), ("purchase", "4500.00"), ("opening", "8500.00")]
        assert moves["items"][1]["movement_id"] == purchase
        assert all(m["operation_id"] is None and m["sale_id"] is None for m in moves["items"])
    with SessionLocal() as db:
        assert db.get(CreditLegacyLink, legacy_id).opening_movement_id == moves["items"][2]["movement_id"]
        assert db.get(CreditLegacyLink, unlinked_id) is None
        assert credits.legacy_hash(db.get(CustomerCredit, legacy_id)) == source_hash
        assert credits.legacy_hash(db.get(CustomerCredit, unlinked_id)) == unlinked_hash


def test_cursor_pages_stay_ordered_and_bound_to_the_query_or_account(pos, identities, monkeypatch):
    monkeypatch.setattr(mostral_pos_credits, "PAGE_SIZE", 2)
    reader = credentials(identities[0], token(pos, identities[0], "fiados"))
    first, second, third = [person(f"Ficticio {index}") for index in range(3)]
    results = pos.get(CUSTOMERS, headers=reader, params={"q": "ficticio"}).json()
    assert [item["customer_id"] for item in results["items"]] == [first, second]
    cursor = results["next_cursor"]
    results = pos.get(CUSTOMERS, headers=reader, params={"q": "Fícticio", "cursor": cursor}).json()
    assert [item["customer_id"] for item in results["items"]] == [third]
    assert results["next_cursor"] is None
    mismatch = pos.get(CUSTOMERS, headers=reader, params={"q": "otro", "cursor": cursor})
    assert (mismatch.status_code, mismatch.json()["code"]) == (422, "invalid_request")

    original, deleted, newest = [add(first) for _ in range(3)]
    add(first)
    with SessionLocal() as db:
        row = db.get(CreditMovement, deleted)
        credits.change_movement(db, deleted, {"entry_key": str(uuid4()),
            "version": str(db.get(CreditCustomer, first).version), "movement_version": str(row.version)}, delete=True)
    path = f"{CUSTOMERS}/{first}/movements"
    results = pos.get(path, headers=reader).json()
    assert [item["account_seq"] for item in results["items"]] == [4, 3]
    assert results["items"][1]["movement_id"] == newest
    cursor = results["next_cursor"]
    add(first)
    results = pos.get(path, headers=reader, params={"cursor": cursor}).json()
    assert [item["movement_id"] for item in results["items"]] == [original]
    assert results["next_cursor"] is None
    for wrong_path in (CUSTOMERS, f"{CUSTOMERS}/{second}/movements"):
        mismatch = pos.get(wrong_path, headers=reader, params={"cursor": cursor})
        assert (mismatch.status_code, mismatch.json()["code"]) == (422, "invalid_request")


def test_permissions_validation_and_failed_transaction_leave_no_customer(pos, identities, monkeypatch):
    front, _, _ = identities
    operator_id, writer = creator(pos, front)
    reader = credentials(front, token(pos, front, "fiados"))
    seller = credentials(front, token(pos, front, "vendedor"))
    for path in (CUSTOMERS, CUSTOMERS + "/1", CUSTOMERS + "/1/movements"):
        assert pos.get(path, headers=credentials(front)).json()["code"] == "authentication_required"
        forbidden = pos.get(path, headers=seller)
        assert (forbidden.status_code, forbidden.json()["code"]) == (403, "forbidden")
    assert pos.get(CUSTOMERS, headers=writer).status_code == 403
    assert pos.get(CUSTOMERS + "/1", headers=reader).status_code == 404
    assert pos.get(CUSTOMERS + "/1/movements", headers=reader).status_code == 404
    assert pos.get(CUSTOMERS + "/2147483648", headers=reader).status_code == 422
    assert pos.get(CUSTOMERS, headers=reader, params={"q": "\x00"}).status_code == 422
    command = create_command(front, operator_id)
    assert pos.post(CUSTOMERS, headers=reader, json=command).json()["code"] == "forbidden"
    assert pos.post(CUSTOMERS, headers=writer, json=command | {"station_id": str(uuid4())}).status_code == 403
    for changes in ({"name": "  "}, {"alias": "\x00"}, {"phone": "155"}, {"unknown": "x"},
                    {"name": "ß" + "a" * 149}):
        invalid = pos.post(CUSTOMERS, headers=writer, json=command | changes)
        assert (invalid.status_code, invalid.json()["code"]) == (422, "invalid_request")

    create = credits.create_customer

    def fail_after_insert(db, *args, **kwargs):
        create(db, *args, **kwargs)
        db.execute(text("SELECT 1 / 0"))

    with monkeypatch.context() as failure:
        failure.setattr(credits, "create_customer", fail_after_insert)
        with TestClient(app, base_url="https://pos.test", client=("192.168.50.20", 31000),
                        raise_server_exceptions=False) as failing:
            response = failing.post(CUSTOMERS, headers=writer, json=command)
    assert (response.status_code, response.json()["code"]) == (503, "temporarily_unavailable")
    with SessionLocal() as db:
        assert db.get(PosOperation, UUID(command["operation_id"])) is None
        assert db.scalar(select(func.count()).select_from(CreditCustomer)) == 0
    assert pos.post(CUSTOMERS, headers=writer, json=command).status_code == 201
