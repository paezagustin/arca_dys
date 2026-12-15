from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
import xlwt

from app.services.supplier_prices import parse_price_list
from scripts.suppliers.alberto_xls import DownloadProblem, csv_parts, normalize

SHEETS = {
    "cambios": ("rptCambiosPreciosPagina", ["Código", "Descripción", "Precio", "Fh.Cambio"]),
    "precios": ("rptPreciosExcelPagina", ["Codigo Barra", "Descripcion", "Precio", ""]),
    "bultos": ("rptBultosPagina", ["Codigo Barra", "Descripción", "Precio"]),
}


def xls(kind, rows, *, header=1, wrong=False, title="CAMBIOS DE PRECIOS AL 14/12/2026"):
    name, columns = SHEETS[kind]
    book = xlwt.Workbook()
    sheet = book.add_sheet(name)
    sheet.write(0, 0, title)
    for col, title in enumerate(columns):
        sheet.write(header, col, "Otro" if wrong else title)
    sheet.write_merge(header + 2, header + 2, 0, len(columns) - 1, "Sección de prueba")
    for i, row in enumerate(rows, header + 3):
        for col, value in enumerate(row):
            sheet.write(i, col, value)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("kind,header", [("precios", 5), ("bultos", 1), ("precios", 11)])
def test_sections_text_and_csv(kind, header):
    row = ("0000AB-12345", 'Caja; "Dulce"', 4614.73)
    data = [row, ("00000000000012", "Otro", 1)]
    if kind == "precios":
        data.append(("779789700285", "Barra", 1.1, "NUEVO 14/12/2026"))
    result = normalize(kind, xls(kind, data, header=header))
    assert result.rows[0] == (*row[:2], Decimal("4614.73"))
    part, = csv_parts(result)
    assert b'"Caja; ""Dulce""";4614,73' in part
    parsed = parse_price_list(part)
    assert not parsed.error and [(r.code, r.description, r.list_cost) for r in parsed.rows] == result.rows


def test_changes_last_date_duplicates_and_conflicts():
    data = [("01", "A", 10, "01/01/2027"), ("01", "A", 10, "31/12/2026"),
            ("02", "B", 2, "31/12/2026"), ("02", "B", 3, "01/01/2027"),
            ("03", "C", 3, "31/12/2026"), ("03", "D", 3, "31/12/2026")]
    result = normalize("cambios", xls("cambios", [*data, data[0]]))
    assert result.rows == [("01", "A", Decimal(10))]
    assert result.latest["01"] == date(2027, 1, 1)
    assert set(result.conflicts) == {"02", "03"}
    assert [r.state for r in parse_price_list(csv_parts(result)[0]).rows] == ["candidate"] + ["conflict"] * 4


def test_split_without_breaking_conflicts():
    data = [(f"{i:012}", "Precio", 1) for i in range(10001)]
    parts = csv_parts(normalize("precios", xls("precios", data, header=5)))
    assert [len(parse_price_list(part).rows) for part in parts] == [10000, 1]
    assert all(part.startswith(b"Codigo Barra;Descripcion;Precio\r\n") for part in parts)


@pytest.mark.parametrize("content", [
    b"roto", xls("precios", [], wrong=True), xls("bultos", [("001", "X", 1)]),
    xls("precios", [("001", "X", 0)]), xls("precios", [(123, "X", 1)]),
    xls("precios", [("001", "X", 1.001)]),
])
def test_format_changed(content):
    with pytest.raises(DownloadProblem, match="Cambio de formato"):
        normalize("precios", content)
