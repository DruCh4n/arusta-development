"""Excel downloads: real numbers and dates, text never becomes a formula, same filters and rights as the pages."""
import io
from datetime import datetime

from openpyxl import load_workbook

from app.clock import today_wib
from app.services import catalog, export, stockdocs
from tests.conftest import login_email, login_pin
from tests.test_pos import _s, _sell, shop  # noqa: F401 - fixture


def _book(r):
    assert r.status_code == 200, r.text[:300]
    assert r.headers["content-type"] == export.MEDIA_TYPE
    assert r.headers["content-disposition"].startswith('attachment; filename="kasir-')
    return load_workbook(io.BytesIO(r.content))


def _rows(ws):
    return [list(r) for r in ws.iter_rows(values_only=True)]


def test_downloads(client, shop):
    a, owner, cashier, ids = shop
    cid = a["id"]
    with _s(cid) as s:  # a product name that looks like a formula must stay text
        evil = catalog.create_product(s, owner, {"name": "=HYPERLINK(\"http://x\")", "price": "1000", "unit": "pcs",
                                                 "tracks_stock": True, "min_stock": "5"})
        stockdocs.create(s, owner, "receive", {"branch_id": str(ids["branch"]), "product_ids": [str(ids["water"])],
                                               "quantities": ["1000"], "unit_costs": ["3000"]})
        s.commit()
    _sell(cid, cashier, [{"product_id": str(ids["water"]), "quantity": 3}, {"product_id": str(evil.id), "quantity": 1}],
          method="qris")
    _sell(cid, cashier, [{"product_id": str(ids["tea"]), "quantity": 2}], tendered="20.000")
    login_email(client, a["email"], "demo12345")
    day = today_wib().isoformat()

    wb = _book(client.get(f"/sales.xlsx?day={day}"))
    rows = _rows(wb.active)
    assert rows[0][:5] == ["Waktu", "No. struk", "Cabang", "Kasir", "Status"] and len(rows) == 3
    assert isinstance(rows[1][0], datetime) and rows[1][8] == 16000 and rows[1][9] == "QRIS"
    assert rows[2][8] == 16000 and rows[2][9] == "Tunai" and wb.active["I2"].number_format == "#,##0"

    wb = _book(client.get("/reports.xlsx?preset=today"))
    assert wb.sheetnames == ["Per hari", "Per pembayaran", "Per jam", "Produk", "Transaksi"]
    assert _rows(wb["Per hari"])[1][1:] == [32000, 2]
    assert sorted(r[0] for r in _rows(wb["Produk"])[1:]) == ["=HYPERLINK(\"http://x\")", "Air botol", "Teh"]
    assert wb["Produk"]["A2"].data_type == "s" and all(c.data_type != "f" for r in wb["Produk"].iter_rows() for c in r)

    wb = _book(client.get(f"/stock.xlsx?branch={ids['branch']}"))
    stock = {r[0]: r for r in _rows(wb.active)[1:]}
    assert stock["Air botol"][3] == 997 and stock["Biji kopi"][5] == "Ya" and stock["Air botol"][5] is None
    wb = _book(client.get(f"/stock.xlsx?branch={ids['branch']}&low=1"))
    assert {r[0] for r in _rows(wb.active)[1:]} == {"Biji kopi", "Susu", "=HYPERLINK(\"http://x\")"}  # same rule as the page

    wb = _book(client.get(f"/stock/movements.xlsx?branch={ids['branch']}&product={ids['water']}"))
    assert [(r[2], r[3]) for r in _rows(wb.active)[1:]] == [("Penjualan", -3), ("Terima", 1000)]

    assert len(_rows(_book(client.get(f"/attendance/recap.xlsx?month={day[:7]}")).active)[0]) == 10
    wb = _book(client.get(f"/commission.xlsx?start={day}&end={day}"))
    assert wb.sheetnames == ["Komisi", "Rincian komisi"]

    client.cookies.clear()
    login_pin(client, a["code"], "kasir1", "123456")
    for url in ("/sales.xlsx", "/reports.xlsx", f"/stock.xlsx?branch={ids['branch']}", "/attendance/recap.xlsx", "/commission.xlsx"):
        assert client.get(url).status_code == 403, url


def test_long_sheet_is_cut_with_a_note(monkeypatch):
    monkeypatch.setattr(export, "MAX_ROWS", 3)
    data = export.workbook([export.Sheet("A", [("n", "int"), ("x", "text")], [(i, f"+{i}") for i in range(5)])], "cut")
    rows = _rows(load_workbook(io.BytesIO(data)).active)
    assert rows == [["n", "x"], [0, "+0"], [1, "+1"], [2, "+2"], ["cut", None]]


def test_file_name():
    assert export.file_name("laporan", datetime(2026, 12, 1).date(), "SDR", "", 'x"; y') == "kasir-laporan-20261201-SDR-xy.xlsx"


def test_workbook_writer_edge_cases():
    """The hand-written .xlsx: odd text stays text, bad characters are dropped, titles are made valid and unique."""
    import io
    from datetime import date, datetime
    from decimal import Decimal

    import openpyxl

    from app.clock import WIB
    from app.services.export import Sheet, workbook

    cols = [("Teks", "text"), ("Uang", "money"), ("Qty", "qty"), ("Tanggal", "date"), ("Waktu", "datetime")]
    rows = [("=SUM(A1:A9)", 1500, Decimal("2.5"), date(2026, 3, 1), datetime(2026, 3, 1, 23, 30, tzinfo=WIB)),
            ("bell\x07 & <tag> \"q\"", None, Decimal("0"), None, None),
            (12345, 0, Decimal("1000"), None, None)]
    many = Sheet("x" * 40, [(f"K{i}", "int") for i in range(30)], [tuple(range(30))])
    data = workbook([Sheet("Jual/Beli [1]", cols, rows), Sheet("jual beli  1 ", cols, []), many], "dipotong")
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Jual Beli  1", "jual beli  1 2", "x" * 31]
    ws = wb.worksheets[0]
    assert ws.freeze_panes == "A2" and ws["A1"].font.b
    assert ws["A2"].value == "=SUM(A1:A9)" and ws["A2"].data_type == "s"       # never a formula
    assert ws["A3"].value == 'bell & <tag> "q"' and ws["B3"].value is None
    assert ws["A4"].value == "12345" and ws["A4"].data_type == "s"             # a text column stays text
    assert (ws["B2"].value, ws["B2"].number_format) == (1500, "#,##0")
    assert ws["C2"].value == 2.5 and ws["C4"].value == 1000
    assert ws["D2"].value == datetime(2026, 3, 1) and ws["D2"].number_format == "dd-mm-yyyy"
    assert ws["E2"].value == datetime(2026, 3, 1, 23, 30)                      # WIB wall clock
    assert wb.worksheets[2]["AD1"].value == "K29" and wb.worksheets[2]["AD2"].value == 29
