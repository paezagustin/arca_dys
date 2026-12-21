"""ARCA-95: la compra exacta de Mostral en la ficha de Fiados y en WhatsApp."""
import pytest

from app.core.database import SessionLocal
from app.services import credits
from app.services.money import format_exact_pesos
from test_credit_accounts import add, person
from test_mostral_pos_access import identities, pos
from test_mostral_pos_cash import desks, open_desk
from test_mostral_pos_credit_payments import cash
from test_mostral_pos_sales import SALES, sale, seller_desk

LINES = [
    {"kind": "weight", "presentation_id": "12", "description": "Queso <cremoso>", "net_grams": 1250,
     "price_basis_grams": 1000, "reference_price": "8000.00", "amount": "10000.00"},
    {"kind": "weight", "presentation_id": "13", "description": "Chocolate suelto", "net_grams": 150,
     "price_basis_grams": 100, "reference_price": "1200.00", "amount": "1800.00"},
    {"kind": "unit", "presentation_id": "30", "description": "Bolsas, paquete", "units": 2,
     "reference_price": "1500.00", "amount": "3000.00"},
    {"kind": "open", "category": "Cotillón", "description": "Velas", "amount": "200.00"},
]
TEXT = ("• Queso <cremoso> · 1,250 kg a $ 8.000 / kg · $ 10.000\n"
        "• Chocolate suelto · 150 g a $ 1.200 / 100 g · $ 1.800\n"
        "• Bolsas, paquete · 2 u. a $ 1.500 c/u · $ 3.000\n"
        "• Velas · $ 200\n")


@pytest.mark.parametrize("value,expected", [("1500.00", "$ 1.500"), ("150.02", "$ 150,02"), ("1234567.50", "$ 1.234.567,50")])
def test_exact_pesos(value, expected):
    assert format_exact_pesos(value) == expected


def test_mostral_purchase_lines_in_account_and_whatsapp(pos, desks, identities, client):
    desk = desks[0]
    shift = open_desk(pos, desk)
    seller = seller_desk(pos, desk, identities[2], "fiados")
    account = person("Cuenta Detalle Ficticia")
    add(account, amount="500", observation="Carga manual")
    for number, payments in enumerate(([{"method": "on_account", "amount": "15000.00"}],
                                       [cash("5000.00"), {"method": "on_account", "amount": "10000.00"}]), start=1):
        command = sale(seller, shift, station_sale_seq=number, customer_id=account, total="15000.00",
                       lines=LINES, payments=payments)
        response = pos.post(SALES, headers=seller.headers, json=command)
        assert response.status_code == 201, response.json()

    with SessionLocal() as db:
        message = credits.whatsapp_statement(db, account)["message"]
    assert " · Compra fiada*\n+$ 500\nCarga manual\n\n*" in message
    assert f" · Compra fiada*\n+$ 15.000\n{TEXT}\n*" in message
    assert (f" · Compra fiada*\n+$ 10.000\n{TEXT}Total de la compra: $ 15.000 · Pagado al comprar: $ 5.000\n\n"
            "*Saldo pendiente: $ 25.500*\nGracias. 😊") in message

    page = client.get(f"/fiados/{account}")
    assert page.text.count('class="credit-purchase"') == 2
    assert "Queso &lt;cremoso&gt;" in page.text and "1,250 kg a $ 8.000 / kg" in page.text
    assert "2 u. a $ 1.500 c/u" in page.text and "Carga manual" in page.text
    assert page.text.count("Pagado al comprar: $ 5.000") == 1
