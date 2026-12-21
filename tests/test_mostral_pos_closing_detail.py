from decimal import Decimal

from test_mostral_pos_access import identities, pos
from test_mostral_pos_cash import desks, SHIFTS
from test_mostral_pos_expenses import PAY, payment
from test_mostral_pos_history import seed_history


def test_closing_detail_cash_equation_and_legacy_response(pos, identities, desks, client):
    front, back, other = desks
    shift = seed_history(pos, front, back, identities[2])["shift"]
    path = f"{SHIFTS}/{shift}/report"
    assert "closing" not in pos.get(path, headers=front.headers).json()
    cmd = payment(back, shift, "transfer")
    assert pos.post(PAY, headers=back.headers, json=cmd).status_code == 201
    assert pos.get(path + "?detail=true", headers=other.headers).status_code == 404
    data = pos.get(path + "?detail=true", headers=front.headers).json()
    detail, totals = data["closing"], data["totals"]
    assert detail["total"] == dict(tickets=3, gross="1160.03", sales={"cash": "910.03", "on_account": "250.00"},
                                   collections={"cash": "80.00"})
    assert detail["stations"][str(back.station[0])]["tickets"] == 2
    assert len(detail["movements"]) == 3
    assert any(row["method"] == "transfer" and row["kind"] == "supplier_payment" for row in detail["movements"])
    assert detail["corrections"][0]["amount"] == "50.01"
    expected = (Decimal(data["shift"]["opening_cash"]) + Decimal(detail["cash_at_close"])
                + Decimal(totals["cash_collections"]) + Decimal(totals["deposits"])
                - Decimal(totals["withdrawals"]) - Decimal(totals["cash_refunds"]))
    assert expected == Decimal("1950.02") == Decimal(data["shift"]["expected_cash"])
    html = client.get(f"/caja-mostral/{shift}").text
    for fragment in ("Cobros de fiado en efectivo", "Retiros", "Pago sin retiro", "Prueba de devolución"):
        assert fragment in html
