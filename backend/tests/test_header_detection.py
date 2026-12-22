"""Finding the table from its headers, not from sheet names or a fixed
header row (client, 22 Dec).

Every Killer register upload from 9 to 22 Dec failed with seven "required
column not found" errors. The 26-27 exports put their headers on row 0;
the configs read row 2, where the October exports had them under a title
banner. With the table located from its headers, KLR SEC 26-27.xlsx
loaded 148,354 of 148,389 lines and reconciled exactly with the file:
Killer 137,774 lines / 185,678 units / Rs 34,41,99,914.11 to retailers,
and 10,569 lines to Kewal Kiran routed to purchases as returns of 13,894.
Its 403 freight lines were skipped; 8 carry-bag lines (no EAN) and 27
ADDICTION lines (no configured brand) were reported. PRIM KLR 26-27.xlsx
has no EAN column and is refused with one error saying so.
"""

from io import BytesIO, StringIO

import pytest
from django.core.management import call_command
from openpyxl import Workbook

from apps.ingestion.backfill import run_backfill_pipeline
from apps.ingestion.parsing import locate_table
from apps.masterdata.models import BrandUploadConfig, DimBrand, DocumentType

REQUIRED = [["BILL NO."], ["EAN CODE", "EAN", "STOCK NO"], ["TOTAL QTY", "SALE QUANTITY"]]


def _book(sheets: dict[str, list[list]]) -> BytesIO:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


HEADER = ["SNO.", "BILL NO.", "EAN CODE", "TOTAL QTY"]
LINE = [1, "GST-1", "8909342772076", 2]


@pytest.mark.parametrize("row", [0, 2, 5])
def test_the_header_row_is_found_wherever_it_sits(row):
    banner = [["SALE REGISTER"] * 4] * row
    table = locate_table(_book({"Report": banner + [HEADER, LINE]}), "x.xlsx", REQUIRED)

    assert (table.matched, table.header_row) == (True, row)
    assert table.rows[0]["BILL NO."] == "GST-1"


def test_the_configured_row_is_only_tried_first():
    """Killer's configs say header_row 2 (the October layout); a 26-27
    export with its header on row 0 must still load."""
    table = locate_table(
        _book({"SECONDARY": [HEADER, LINE, LINE]}), "x.xlsx", REQUIRED, header_row=2
    )

    assert table.header_row == 0
    assert len(table.rows) == 2


def test_the_sheet_is_found_by_its_headers_not_its_name():
    book = _book({"Notes": [["prepared by accounts"]], "Anything": [HEADER, LINE]})

    table = locate_table(book, "x.xlsx", REQUIRED, sheet_name="Report")

    assert (table.sheet, table.matched) == ("Anything", True)


def test_a_workbook_of_several_registers_gives_each_config_its_own_sheet():
    """Pepe's OVD workbook: one file, one sheet per document type."""
    book = _book(
        {
            "PEPE - ORDER": [["VLOOKUP", "EAN Code", "ORDER QTY"], ["A", "1", 3]],
            "PURCHASE": [["Supplier Name", "Stock No", "Purchase Qty"], ["P", "2", 4]],
            "SECONDARY": [["Party Name", "Stock No", "Sales Qty"], ["R", "3", 5]],
        }
    )

    sales = locate_table(book, "x.xlsx", [["PARTY NAME"], ["STOCK NO"]])
    book.seek(0)
    orders = locate_table(book, "x.xlsx", [["VLOOKUP"], ["ORDER QTY"]])

    assert (sales.sheet, orders.sheet) == ("SECONDARY", "PEPE - ORDER")


def test_header_names_match_in_any_case():
    book = _book({"S": [["sno.", "Bill No.", "Stock No", "total qty"], LINE]})

    assert locate_table(book, "x.xlsx", REQUIRED).matched is True


def test_with_no_complete_header_the_best_row_is_read():
    """So the report names only what is genuinely missing, against the
    file's real headers -- not every column against a data row."""
    no_ean = ["SNO.", "BILL NO.", "TOTAL QTY"]
    table = locate_table(
        _book({"PURCHASE": [no_ean, [1, "KGD-1", 3]]}), "x.xlsx", REQUIRED, header_row=2
    )

    assert (table.matched, table.header_row) == (False, 0)
    assert table.headers == no_ean


def test_csv():
    data = BytesIO(b"TITLE\n\nSNO.,BILL NO.,EAN,TOTAL QTY\n1,GST-1,8909342772076,2\n")

    table = locate_table(data, "x.csv", REQUIRED)

    assert (table.matched, table.header_row) == (True, 2)


# --------------------------------------------------------------------------
# Killer's 26-27 layouts through the real configs
# --------------------------------------------------------------------------

SEC_HEADERS = [
    "SNO.", "BILL NO.", "BILL DATE", "PARTY NAME", "ITEM CODE", "ITEM NAME", "EAN CODE",
    "GROUP9.GRP1", "COMPANY NAME", "CITY NAME", "ITEM GROUP NAME", "SIZE", "SHADE NAME",
    "TOTAL QTY", "RATE", "M.R.P.", "MRP VALUE", "GROSS AMOUNT", "NET AMOUNT", "TAX-1(RS)",
    "TAX-", "GST NO.",
]  # fmt: skip

RETAILER = "GURUNANAK DRESSES -NARKATIAGANJ"


def _sec_line(bill, ean, qty, company="KILLER", item="4202-FS PRT SLMF", party=RETAILER):
    return [
        1, bill, "02/04/2026", party, "2799321", item, ean, "SS26", company, "NARKATIAGANJ",
        "SHIRTS", "L", "GREEN", qty, "1000", "2999", 2999 * qty, 1000 * qty, 1050 * qty,
        25 * qty, 25 * qty, "10ABCDE1234F1Z5",
    ]  # fmt: skip


@pytest.fixture
def killer(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    return DimBrand.objects.get(brand_code="KILLER")


def _config(brand, document_type):
    return BrandUploadConfig.objects.get(brand=brand, document_type=document_type)


@pytest.mark.django_db
def test_the_26_27_sales_register_loads(killer):
    freight = _sec_line("GST-1", None, 15, company=".", item="FREIGHT 15")
    rows = [SEC_HEADERS, _sec_line("GST-1", "8909342772076", 2), freight]

    result = run_backfill_pipeline(
        killer,
        _config(killer, DocumentType.SECONDARY_SALES),
        _book({"SECONDARY": rows}),
        "KLR SEC 26-27.xlsx",
    )

    assert result.errors == []
    assert result.skipped == 1  # the freight line
    line = result.valid_rows[0]
    assert (line["quantity"], line["size"], line["category"]) == (2, "L", "SHIRTS")
    assert line["tax_amount"] == 100  # TAX-1 50 + "TAX-" 50
    assert str(line["bill_date"]) == "2026-04-02"


@pytest.mark.django_db
def test_an_ean_headed_stock_no_is_found(killer):
    headers = [
        "BILL NO.", "BILL DATE", "PARTY NAME", "COMPANY NAME", "Stock No.", "TOTAL QUANTITY",
        "AMOUNT (MRP VALUE)", "CGST(RS)", "NET AMOUNT", "PRODUCT", "SEASON", "FIT",
    ]  # fmt: skip
    line = ["KGD8-1", "21/03/2026", "KEWAL KIRAN CLOTHING LIMITED.SI -DABHEL", "KILLER",
            "8909342772076", 3, 8997, 215.93, 4534.52, "SHIRTS", "SS26", "SLIM FIT"]  # fmt: skip

    result = run_backfill_pipeline(
        killer,
        _config(killer, DocumentType.PRIMARY_PURCHASE),
        _book({"PURCHASE": [headers, line]}),
        "PRIM.xlsx",
    )

    assert result.errors == []
    row = result.valid_rows[0]
    assert (row["barcode"], row["mrp_value"], row["season"]) == ("8909342772076", 8997, "SS26")
    assert float(row["tax_amount"]) == 215.93


@pytest.mark.django_db
def test_a_purchase_register_without_an_ean_is_refused_with_one_clear_error(killer):
    headers = ["SNO.", "BILL NO.", "BILL DATE", "PARTY NAME", "COMPANY NAME", "TOTAL QUANTITY",
               "NET AMOUNT"]  # fmt: skip
    line = [1, "KGD8-1", "21/03/2026", "KEWAL KIRAN", "KILLER", 3, 4534.52]

    result = run_backfill_pipeline(
        killer,
        _config(killer, DocumentType.PRIMARY_PURCHASE),
        _book({"PURCHASE": [headers, line]}),
        "PRIM.xlsx",
    )

    assert [e.field for e in result.errors] == ["barcode"]
    reason = result.errors[0].reason
    assert "EAN CODE / EAN" in reason and "STOCK NO" in reason
    assert "BILL NO., BILL DATE" in reason  # the file's real headers
