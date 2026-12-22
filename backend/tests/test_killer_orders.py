"""Killer order sheets, in Pepe's PEPE - ORDER layout (client, 23 Dec:
"same format me enable killer as well"), and upload errors the client can
act on: sheet, Excel row and his own column heading, listed on the Upload
page ("kuch error aaye to actual error do so that he can fix and
reupload").
"""

from io import BytesIO, StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from openpyxl import Workbook

from apps.ingestion.backfill import execute_backfill
from apps.ingestion.error_report import summarize_errors
from apps.ingestion.models import FactOrder, UploadBatch
from apps.ingestion.validation import IngestionError
from apps.masterdata.models import BrandUploadConfig, DimBrand, DocumentType

HEADERS = ["LINE", "STORE CODE", "VLOOKUP", "COMPANY NAME", "GENDER", "EAN Code", "CATEGORY",
           "SIZE", "MRP", "ORDER QTY"]  # fmt: skip
RETAILER = "GURUNANAK DRESSES -NARKATIAGANJ"


def _line(ean, qty, company="KILLER", gender="MENS", retailer=RETAILER):
    return ["MAIN", "S1", retailer, company, gender, ean, "SHIRTS", "L", 2999, qty]


def _workbook(lines, headers=HEADERS, banner=True):
    wb = Workbook()
    ws = wb.active
    ws.title = "KILLER ORDER AW26"
    if banner:
        ws.append(["KILLER AW26 ORDER"])  # a title above the header
    ws.append(headers)
    for line in lines:
        ws.append(line)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


@pytest.fixture
def brands(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    return {b.brand_code: b for b in DimBrand.objects.all()}


@patch("apps.ingestion.backfill.storage")
def _upload(user, brand, workbook, mock_storage, season="AW26"):
    mock_storage.get.return_value = workbook
    batch = UploadBatch.objects.create(
        brand=brand,
        config=BrandUploadConfig.objects.get(brand=brand, document_type=DocumentType.ORDER),
        uploaded_by=user,
        file_name="killer order.xlsx",
        object_key="x/killer.xlsx",
        season=season,
    )
    execute_backfill(batch)
    batch.refresh_from_db()
    return batch


def _units_by_brand(batch):
    totals = {}
    for line in FactOrder.objects.filter(upload_batch=batch).select_related("brand"):
        code = line.brand.brand_code
        totals[code] = totals.get(code, 0) + line.quantity
    return totals


@pytest.mark.django_db
def test_lines_go_to_killer_and_junior_killer_by_company_name(brands, super_admin_user):
    lines = [
        _line("8909342772076", 4),
        _line("8909342772083", 3, company="JUNIOR KILLER", gender="BOYS"),
        _line("8909342772090", 5, retailer="KILLER - SOUL INDIA - BUFFER"),
    ]

    batch = _upload(super_admin_user, brands["KILLER"], _workbook(lines))

    assert batch.status == UploadBatch.Status.LOADED, batch.error_summary
    assert _units_by_brand(batch) == {"KILLER": 9, "JUNIOR_KILLER": 3}
    assert FactOrder.objects.get(upload_batch=batch, quantity=5).extra["own_stock"] is True


@pytest.mark.django_db
def test_without_company_name_gender_decides(brands, super_admin_user):
    headers = [h for h in HEADERS if h != "COMPANY NAME"]
    lines = [_line("8909342772076", 4, gender="Mens"), _line("8909342772083", 2, gender="Girls")]
    lines = [line[:3] + line[4:] for line in lines]

    batch = _upload(super_admin_user, brands["KILLER"], _workbook(lines, headers))

    assert _units_by_brand(batch) == {"KILLER": 4, "JUNIOR_KILLER": 2}


@pytest.mark.django_db
def test_junior_killer_uploads_the_same_sheet(brands, super_admin_user):
    lines = [_line("8909342772076", 4), _line("8909342772083", 3, company="JUNIOR KILLER")]

    batch = _upload(super_admin_user, brands["JUNIOR_KILLER"], _workbook(lines))

    assert _units_by_brand(batch) == {"KILLER": 4, "JUNIOR_KILLER": 3}


# --------------------------------------------------------------------------
# Errors he can fix
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_errors_name_the_excel_row_and_his_column_heading(brands, super_admin_user):
    lines = [
        _line("8909342772076", 4),  # Excel row 3: title on 1, header on 2
        _line(None, 2),  # row 4: no EAN
        _line("8909342772090", 1, company="ADDICTION", gender=None),  # row 5
        _line(None, 6),  # row 6: no EAN
    ]

    batch = _upload(super_admin_user, brands["KILLER"], _workbook(lines))

    assert batch.status == UploadBatch.Status.LOADED
    assert (batch.row_count, batch.error_count) == (1, 3)
    missing_ean, addiction = batch.error_summary
    assert missing_ean == {
        "sheet": "KILLER ORDER AW26",
        "column": "EAN Code",
        "problem": "required field is missing",
        "count": 2,
        "rows": [4, 6],
        "values": [],
    }
    assert (addiction["column"], addiction["rows"]) == ("COMPANY NAME", [5])
    assert "ADDICTION" in addiction["problem"]


@pytest.mark.django_db
def test_a_missing_column_fails_the_upload_and_says_which(brands, super_admin_user):
    headers = [h for h in HEADERS if h != "ORDER QTY"]
    lines = [_line("8909342772076", 4)[:-1]]

    batch = _upload(super_admin_user, brands["KILLER"], _workbook(lines, headers))

    assert batch.status == UploadBatch.Status.FAILED
    [problem] = batch.error_summary
    assert problem["rows"] == []
    assert "ORDER QTY" in problem["problem"]
    assert "sheet 'KILLER ORDER AW26' row 2 has: LINE, STORE CODE" in problem["problem"]


def test_the_summary_is_grouped_largest_first_and_capped():
    errors = [IngestionError(n, "barcode", None, "required field is missing") for n in range(2, 30)]
    errors += [IngestionError(n, f"f{n}", "x", "bad") for n in range(40, 60)]

    summary = summarize_errors(errors, "S", {"barcode": ["EAN CODE"]})

    assert len(summary) == 10
    assert (summary[0]["column"], summary[0]["count"]) == ("EAN CODE", 28)
    assert summary[0]["rows"] == [2, 3, 4, 5, 6]
