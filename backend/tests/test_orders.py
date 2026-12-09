"""Order sheets: what retailers ordered, per EAN, for a season.

The real sheet (PEPE - ORDER in Soul India PEPE AW26 OVD Tracking.xlsb)
loaded all 20,424 lines, none rejected, and reconciled exactly: Pepe
36,556 units (Rs 13,48,02,244 at MRP), Pepe Kids 2,890 (Rs 66,90,210).
30 of its 33 retailer rows are the very parties the SECONDARY sheet
bills. A Super Admin re-upload replaced the season; a Data Inserter's
was blocked and audited; an upload naming no season was refused.
"""

from io import BytesIO, StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from openpyxl import Workbook
from rest_framework.test import APIClient

from apps.ingestion.backfill import execute_backfill
from apps.ingestion.models import DataAlterationAudit, FactOrder, UploadBatch
from apps.ingestion.order_loader import normalize_order_season
from apps.masterdata.models import BrandUploadConfig, DimBrand, DimParty, DocumentType
from tests import test_pepe_registers as pepe_registers

HEADERS = [
    "REGION", "LINE", "CHANNEL", "PARTNER", "Sub Parner", "STORE CODE", "PO NAME", "VLOOKUP",
    "CATEGORY", "SUB CAT", "GENDER", "STYLECOLOR", "MATERIAL", "EAN Code", "NEW OPTION CODE",
    "OPTION", "ARTICLE NO", "Fit", "COLOUR", "Shade", "FINAL CATEGORY", "CATAGORY1", "SIZE",
    "MRP", "ORDER QTY", "ORDER MRP VAL", "INWARD FILE DT 020626", "INWARD FILE month 020626",
]  # fmt: skip

RETAILER = pepe_registers.RETAILER  # billed on the SECONDARY sheet too


def _line(ean, qty, store="Teens World", retailer=RETAILER, gender="Mens", line="MAIN LINE"):
    return [
        "East", line, "DIST-O/R", "SOUL INDIA", "SOUL INDIA", store, store, retailer, "Denim",
        "73", gender, "PM2", "PM2-30", ean, "MD_KARTER", "MD_KARTER", "PM207620S913", "Vapour",
        "DENIM", "000", "Denim", "Non Winter", "30", 3599, qty, 3599 * qty / 100000, 46200, "JUL",
    ]  # fmt: skip


def _workbook(lines):
    wb = Workbook()
    ws = wb.active
    ws.title = "PEPE - ORDER"
    total = [None] * len(HEADERS)
    total[24] = sum(line[24] for line in lines)  # the totals row above the header
    ws.append(total)
    ws.append(HEADERS)
    for line in lines:
        ws.append(line)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


ORDER = [
    _line("8905875483069", 4),
    _line("8905875483069", 2, store="Teens World Kids"),  # same retailer and EAN again
    _line("8905875610717", 3, gender="Boys"),
    _line("8905875483076", 5, retailer="PEPE JEANS - SOUL INDIA - BUFFER", store="Buffer"),
]

pepe = pepe_registers.pepe  # seeds brands, calendar and upload configs


def _config(pepe):
    return BrandUploadConfig.objects.get(brand=pepe, document_type=DocumentType.ORDER)


@patch("apps.ingestion.backfill.storage")
def _upload(user, lines, season, pepe, mock_storage):
    mock_storage.get.return_value = _workbook(lines)
    batch = UploadBatch.objects.create(
        brand=pepe,
        config=_config(pepe),
        uploaded_by=user,
        file_name="ovd.xlsx",
        object_key="x/ovd.xlsx",
        season=season,
    )
    execute_backfill(batch)
    batch.refresh_from_db()
    return batch


def test_season_is_normalised():
    assert normalize_order_season("  aw26 ") == "AW26"
    assert normalize_order_season("   ") is None
    assert normalize_order_season(None) is None


@pytest.mark.django_db
def test_order_lines_load_by_gender_for_the_named_season(pepe, super_admin_user):
    kids = DimBrand.objects.get(brand_code="PEPE_KIDS")

    batch = _upload(super_admin_user, ORDER, "AW26", pepe)

    assert batch.status == UploadBatch.Status.LOADED, batch.failure_reason
    orders = FactOrder.objects.all()
    assert orders.count() == 4  # repeated (retailer, EAN) lines are all kept
    assert {o.season.season_code for o in orders} == {"AW26"}
    assert sum(o.quantity for o in orders.filter(brand=pepe)) == 11
    assert [o.quantity for o in orders.filter(brand=kids)] == [3]
    line = orders.filter(brand=pepe, quantity=4).get()
    assert line.mrp_value == 3599 * 4
    assert line.order_line == "MAIN LINE"
    assert line.extra["STORE CODE"] == "Teens World"
    assert line.extra["order_category"] == "DENIM"
    assert "own_stock" not in line.extra
    buffer = orders.get(party__party_name="PEPE JEANS - SOUL INDIA - BUFFER")
    assert buffer.extra["own_stock"] is True


@pytest.mark.django_db
@patch("apps.ingestion.backfill.storage")
def test_an_order_is_placed_by_the_party_the_sales_register_bills(
    mock_storage, pepe, super_admin_user
):
    """The order sheet's VLOOKUP name is the register's party name, so
    orders and dispatch meet on one DimParty row."""
    mock_storage.get.return_value = pepe_registers._workbook(
        "SECONDARY", pepe_registers.SECONDARY_HEADERS, pepe_registers.SALES
    )
    sales = UploadBatch.objects.create(
        brand=pepe,
        config=BrandUploadConfig.objects.get(
            brand=pepe, document_type=DocumentType.SECONDARY_SALES
        ),
        uploaded_by=super_admin_user,
        file_name="ovd.xlsx",
        object_key="x/ovd.xlsx",
    )
    execute_backfill(sales)

    _upload(super_admin_user, ORDER, "AW26", pepe)

    retailer = DimParty.objects.get(brand=pepe, party_name="M/S TEENS WORLD _ PEPE JEANS")
    assert FactOrder.objects.filter(party=retailer).count() == 2


@pytest.mark.django_db
def test_reuploading_a_season_replaces_it_and_leaves_other_seasons(pepe, super_admin_user):
    """The revised sheet has no Boys lines at all: Pepe Kids' AW26 order
    is cancelled with it, not left behind."""
    _upload(super_admin_user, ORDER, "SS26", pepe)
    _upload(super_admin_user, ORDER, "AW26", pepe)

    batch = _upload(super_admin_user, ORDER[:1], "AW26", pepe)

    assert batch.status == UploadBatch.Status.LOADED
    assert FactOrder.objects.filter(season__season_code="AW26").count() == 1
    assert FactOrder.objects.filter(season__season_code="SS26").count() == 4


@pytest.mark.django_db
def test_replacing_a_season_needs_super_admin_and_is_audited(
    pepe, super_admin_user, data_inserter_user
):
    _upload(super_admin_user, ORDER, "AW26", pepe)

    blocked = _upload(data_inserter_user, ORDER[:1], "AW26", pepe)

    assert blocked.status == UploadBatch.Status.FAILED
    assert "Super Admin" in blocked.failure_reason
    assert FactOrder.objects.count() == 4
    audit = DataAlterationAudit.objects.get(allowed=False)
    assert audit.details["table"] == "fact_order"


@pytest.mark.django_db
def test_a_season_first_load_is_never_gated(pepe, data_inserter_user):
    batch = _upload(data_inserter_user, ORDER, "AW26", pepe)

    assert batch.status == UploadBatch.Status.LOADED


@pytest.mark.django_db
def test_an_order_for_nothing_is_reported_not_loaded(pepe, super_admin_user):
    batch = _upload(super_admin_user, [ORDER[0], _line("8905875483083", 0)], "AW26", pepe)

    assert batch.row_count == 1
    assert batch.error_count == 1


# --------------------------------------------------------------------------
# Upload endpoint
# --------------------------------------------------------------------------


@pytest.fixture
def api(data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)
    return client


def _post(api, **data):
    upload = _workbook(ORDER)
    upload.name = "ovd.xlsx"
    return api.post(
        "/api/ingestion/uploads/",
        {
            "file": upload,
            "brand_code": "PEPE",
            "product_line": "menswear",
            "document_type": "order",
            **data,
        },
        format="multipart",
    )


@pytest.mark.django_db
@patch("apps.ingestion.views.process_upload_batch.delay")
def test_an_order_upload_must_name_its_season(_delay, pepe, api):
    assert _post(api).status_code == 400

    response = _post(api, season="aw26")

    assert response.status_code == 201, response.data
    assert response.data["season"] == "AW26"


@pytest.fixture(autouse=True)
def _quiet(db):
    call_command("seed_brands", stdout=StringIO())
