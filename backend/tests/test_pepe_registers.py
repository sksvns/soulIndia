"""Pepe's purchase and sales registers, from the PURCHASE and SECONDARY
sheets of the OVD workbook.

The real workbook (Soul India PEPE AW26 OVD Tracking.xlsb) loaded with
nothing rejected -- 37,538 purchase and 58,493 sales lines -- and every
figure reconciled exactly against the sheets: Pepe purchased 58,670 units
(Rs 9,19,63,582.70) and returned 7,354; Pepe Kids 7,499 and 2,119; sales
59,582 and 8,278, with retailer returns of 13,753 and 2,885. A re-upload
left both tables unchanged. These tests use a workbook built to the same
layout.
"""

from io import BytesIO, StringIO
from unittest.mock import patch

import pandas as pd
import pytest
from django.core.management import call_command
from openpyxl import Workbook

from apps.ingestion.backfill import execute_backfill, run_backfill_pipeline
from apps.ingestion.models import FactPurchase, FactSecondary, UploadBatch
from apps.ingestion.parsing import blank_xlsb_errors
from apps.ingestion.partitioning import ensure_financial_year_partition
from apps.masterdata.models import BrandUploadConfig, DimBrand, DocumentType

PURCHASE_HEADERS = [
    "MONTH", "Voucher Type", "Voucher No", "Voucher Date", "Supplier Name", "Ref. Doc No.",
    "Ref. Doc Date", "Stock No", "Item Description", "Product", "Brand", "Style", "Shade",
    "Shade Code", "Size", "Purchase Qty", "Total Discount", "Net Amount", "Retail Price",
    "Item Rate", "Item Base Value", "Tax Amount", "Add on Amount", "Deduction Amount",
    "Item Net Amount", "HSN Code", "GENDER", "CATEGORY", "FIT", "COLOR", "SEASON", "SI-SEASON",
]  # fmt: skip

SECONDARY_HEADERS = [
    "Voucher Type", "Voucher No", "Voucher Date", "Month", "Party Name", "Mobile No.",
    "e-WayBill Number", "Tax Type", "Stock No", "Item Description", "Product", "Brand", "Style",
    "Shade", "Shade Code", "Size", "Sales Qty", "Net Amount", "Retail Price", "Item Base Value",
    "Tax Percentage", "Tax Amount", "Add on Amount", "Deduction Amount", "Item Net Amount",
    "CGST Rate", "CGST Amount", "SGST Rate", "SGST Amount", "HSN Code", "GENDER", "GEN - CAT",
    "CATEGORY", "FIT", "COLOR", "SEASON",
]  # fmt: skip

SUPPLIER = "PEPE JEANS WH - FML - Bhiwandi"
RETAILER = "M/S TEENS WORLD _ PEPE JEANS"


def _purchase(voucher_type, voucher_no, ref_doc, ean, qty, gender="MENS", season="AW26"):
    net = 1000 * qty
    return [
        10, voucher_type, voucher_no, 46300, SUPPLIER, ref_doc, 46290, ean, "PJL M D Jeans",
        "1P01", "Pepe India", "PM1", "000", None, "32", qty, 0, net, 3999, 952.38,
        952.38 * qty, 47.62 * qty, 0, 0, net, "62034200", gender, "DENIM", "HOLBORNE",
        "DENIM", season, "AW-26",
    ]  # fmt: skip


def _sale(voucher_type, voucher_no, ean, qty, gender="MENS", brand="Pepe India"):
    net = 1200 * qty
    return [
        voucher_type, voucher_no, 46305, 10, RETAILER, None, None, "GST For Apparel", ean,
        "PJL M D Jeans", "1P01", brand, "PM1", "000", None, "32", qty, net, 3999, 1142.86 * qty,
        5, 57.14 * qty, 0, 0, net, 2.5, 28.57 * qty, 2.5, 28.57 * qty, "62034200", gender,
        "BOTTOM WEAR", "DENIM", "HOLBORNE", "DENIM", "AW26",
    ]  # fmt: skip


def _workbook(sheet, headers, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


PURCHASES = [
    _purchase("Purchase", "P/1", "1192294191", "8905875483069", 10),
    # BOYS on a plain voucher: Pepe Kids, by gender.
    _purchase("Purchase", "P/1", "1192294191", "8905875610717", 3, gender="BOYS"),
    # GENDER #N/A (read as blank) on a KID voucher: Pepe Kids, by voucher.
    _purchase("PURCHASE KID", "PK/1", "1192294200", "8905875610724", 2, gender=None),
    # GENDER OTHERS on a plain voucher: Pepe, by voucher.
    _purchase("Purchase", "P/2", "1192294300", "8905875483076", 1, gender="OTHERS"),
    # A return: no supplier invoice, so its own voucher number is the bill.
    _purchase("Purchase Return", "PR/1", None, "8905875483069", -4),
    _purchase("Purchase - Cancelled", "P/3", "1192294400", "8905875483083", 0),
]

SALES = [
    _sale("Sales", "SIPS/25-26/1", "8905875483069", 6),
    # Boys' goods on a men's invoice: Pepe, by the client's invoice rule.
    _sale("Sales", "SIPS/25-26/2", "8905875610717", 2, gender="BOYS"),
    _sale("SALE KIDS", "SIPKS/25-26/1", "8905875610724", 1, gender="BOYS"),
    _sale("Sales Return", "SIPSR/25-26/1", "8905875483069", -1),
    _sale("Sales - Cancelled", "SIPS/25-26/4", "8905875483069", 0),
    # Freight: no Brand, not a product.
    _sale("Sales", "SIPS/25-26/1", "1", 1, gender="FREIGHT", brand=None),
]


@pytest.fixture
def pepe(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    return DimBrand.objects.get(brand_code="PEPE")


def _config(pepe, document_type):
    return BrandUploadConfig.objects.get(brand=pepe, document_type=document_type)


def test_xlsb_error_cells_read_as_blank():
    df = pd.DataFrame({"GENDER": ["MENS", "0x2a", "0x17"], "QTY": [1, 2, 3]})

    assert blank_xlsb_errors(df)["GENDER"].tolist() == ["MENS", None, None]


@pytest.mark.django_db
def test_purchase_brand_is_gender_first_then_voucher_type(pepe):
    kids = DimBrand.objects.get(brand_code="PEPE_KIDS")

    result = run_backfill_pipeline(
        pepe,
        _config(pepe, DocumentType.PRIMARY_PURCHASE),
        _workbook("PURCHASE", PURCHASE_HEADERS, PURCHASES),
        "ovd.xlsx",
    )

    assert result.errors == []
    assert result.skipped == 1  # the cancelled line
    by_ean = {r["barcode"]: r["brand_id"] for r in result.valid_rows if r["quantity"] > 0}
    assert by_ean == {
        "8905875483069": pepe.brand_id,
        "8905875610717": kids.brand_id,
        "8905875610724": kids.brand_id,
        "8905875483076": pepe.brand_id,
    }


@pytest.mark.django_db
def test_a_return_without_a_supplier_invoice_is_billed_on_its_voucher(pepe):
    result = run_backfill_pipeline(
        pepe,
        _config(pepe, DocumentType.PRIMARY_PURCHASE),
        _workbook("PURCHASE", PURCHASE_HEADERS, PURCHASES),
        "ovd.xlsx",
    )

    bills = {r["bill_no"] for r in result.valid_rows}
    assert bills == {"1192294191", "1192294200", "1192294300", "PR/1"}


@pytest.mark.django_db
def test_sales_brand_is_the_invoice_series_then_gender(pepe):
    """The client, 9 Dec: SIPS / SIPSR are men's (Pepe), SIPKS / SIPKSR
    boys' (Pepe Kids) -- whatever the item's gender. A series the rule does
    not name falls back to gender."""
    kids = DimBrand.objects.get(brand_code="PEPE_KIDS")
    rows = [
        _sale("Sales", "SIPS/25-26/9", "8905875610717", 1, gender="BOYS"),
        _sale("SALE RETURN KIDS", "SIPKSR/25-26/9", "8905875610717", -1, gender="BOYS"),
        _sale("Sales Return", "SR/25-26/9", "8905875610717", -1, gender="BOYS"),
    ]

    result = run_backfill_pipeline(
        pepe,
        _config(pepe, DocumentType.SECONDARY_SALES),
        _workbook("SECONDARY", SECONDARY_HEADERS, rows),
        "ovd.xlsx",
    )

    assert {r["bill_no"]: r["brand_id"] for r in result.valid_rows} == {
        "SIPS/25-26/9": pepe.brand_id,
        "SIPKSR/25-26/9": kids.brand_id,
        "SR/25-26/9": kids.brand_id,
    }


@pytest.mark.django_db
@patch("apps.ingestion.backfill.storage")
def test_a_bill_refiled_under_another_brand_leaves_no_copy_behind(
    mock_storage, pepe, super_admin_user
):
    """A re-upload replaces a bill wherever the last upload filed it. When
    the brand rule moved SIPS bills from Pepe Kids to Pepe, replacing by
    (brand, party, bill) left the old Pepe Kids copies in place and
    double-counted 2,332 lines."""
    kids = DimBrand.objects.get(brand_code="PEPE_KIDS")
    config = _config(pepe, DocumentType.SECONDARY_SALES)
    one_line = [_sale("Sales", "SIPS/25-26/2", "8905875610717", 2, gender="BOYS")]
    mock_storage.get.return_value = _workbook("SECONDARY", SECONDARY_HEADERS, one_line)
    batch = UploadBatch.objects.create(
        brand=pepe, config=config, uploaded_by=super_admin_user,
        file_name="ovd.xlsx", object_key="x/ovd.xlsx",
    )  # fmt: skip
    execute_backfill(batch)
    # As the gender rule once filed it: under Pepe Kids.
    ensure_financial_year_partition(
        kids.brand_id, 2026, table="fact_secondary", range_column="bill_date"
    )
    FactSecondary.objects.filter(bill_no="SIPS/25-26/2").update(brand=kids)

    mock_storage.get.return_value = _workbook("SECONDARY", SECONDARY_HEADERS, one_line)
    again = UploadBatch.objects.create(
        brand=pepe, config=config, uploaded_by=super_admin_user,
        file_name="ovd.xlsx", object_key="x/ovd.xlsx",
    )  # fmt: skip
    execute_backfill(again)

    assert list(
        FactSecondary.objects.filter(bill_no="SIPS/25-26/2").values_list("brand_id", "quantity")
    ) == [(pepe.brand_id, 2)]


@pytest.mark.django_db
@patch("apps.ingestion.backfill.storage")
def test_both_registers_load_and_reload_without_duplicating(mock_storage, pepe, super_admin_user):
    kids = DimBrand.objects.get(brand_code="PEPE_KIDS")
    for _ in range(2):
        for document_type, workbook in (
            (
                DocumentType.PRIMARY_PURCHASE,
                lambda: _workbook("PURCHASE", PURCHASE_HEADERS, PURCHASES),
            ),
            (
                DocumentType.SECONDARY_SALES,
                lambda: _workbook("SECONDARY", SECONDARY_HEADERS, SALES),
            ),
        ):
            mock_storage.get.return_value = workbook()
            batch = UploadBatch.objects.create(
                brand=pepe,
                config=_config(pepe, document_type),
                uploaded_by=super_admin_user,
                file_name="ovd.xlsx",
                object_key="x/ovd.xlsx",
            )
            execute_backfill(batch)
            batch.refresh_from_db()
            assert batch.status == UploadBatch.Status.LOADED, batch.failure_reason

    purchase = FactPurchase.objects.filter(brand__in=[pepe, kids])
    assert purchase.count() == 5
    assert sum(purchase.values_list("quantity", flat=True)) == 12
    returned = purchase.get(bill_no="PR/1")
    assert (returned.quantity, returned.is_return) == (-4, True)
    assert returned.extra["voucher_type"] == "Purchase Return"

    sales = FactSecondary.objects.filter(brand__in=[pepe, kids])
    assert sales.count() == 4  # freight and the cancelled line skipped
    assert {(s.brand_id, s.bill_no, s.quantity) for s in sales} == {
        (pepe.brand_id, "SIPS/25-26/1", 6),
        (pepe.brand_id, "SIPS/25-26/2", 2),
        (kids.brand_id, "SIPKS/25-26/1", 1),
        (pepe.brand_id, "SIPSR/25-26/1", -1),
    }
    assert sales.get(quantity=6).season.season_code == "AW26"
