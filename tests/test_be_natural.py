from datetime import date

import pytest

from app.services.supplier_price_format import DownloadProblem
from app.services.supplier_prices import parse_price_list
from scripts.suppliers import be_natural

TITLE = ",Vigente al 02/12/2026 · sin IVA,,,\n"
SAMPLE = TITLE + """,WhatsApp,,,
,Presentación,,,Precio
,FRUTOS,,,
,HARINA  DE PÍSTACHO,,,
,1 kg,,,$ 1.534
,10 kg,,,Consultar
,Caja x 10 de 1 kg,,,"$ 20.488,50"
,"TOPPING, MATE",,,$ 4.311
"""


def test_conversion(monkeypatch):
    monkeypatch.setattr(be_natural, "MIN_ROWS", 3)
    day, data = be_natural.convert((SAMPLE + ",HARINA DE PÍSTACHO,,,\n,1 kg,,,$ 5\n").encode())
    assert day == date(2026, 12, 2)
    first, box, single, other = parse_price_list(data).rows
    assert first.code == "BN-HARINA-DE-PISTACHO-1KG"
    assert first.description == "HARINA DE PÍSTACHO · 1 kg"
    assert first.raw_price == "1534,00" and box.raw_price == "20488,50"
    assert first.state == other.state == "conflict"
    assert single.code == "BN-TOPPING-MATE" and single.state == "candidate"


@pytest.mark.parametrize("source", [SAMPLE, "", TITLE + ",1 kg,,,$ 10\n", TITLE + ",,,,10\n",
                                   TITLE + ",Unidad,,,$ 10\n", TITLE + ",Algo,,,$ 1.23\n"])
def test_invalid(source):
    with pytest.raises(DownloadProblem) as error:
        be_natural.convert((source + (",Producto,,,$ 100\n" * 200 if source != SAMPLE else "")).encode())
    assert error.value.state == "format_changed"
