"""Killer's sales register: sales to retailers, their returns, and a
purchase return to the brand, all in one export.

The real 15-30 Oct file loaded and reconciled exactly against its own bill
series -- GST 22,623 and JKL 1,951 units of sales, GSR -392 of retailer
returns, and bill R-16's 676 units returned to Kewal Kiran, routed to the
purchase table as -676. These tests reproduce that shape with a fixture.
"""

from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from openpyxl import Workbook

from apps.ingestion.backfill import execute_backfill, route_register_rows
from apps.ingestion.derivations import tax_amount_from_components
from apps.ingestion.models import FactPurchase, FactSecondary, UploadBatch
from apps.masterdata.models import BrandUploadConfig, DimBrand, DimParty, DocumentType, PartyType

HEADERS = [
    "SNO.", "BRANCH CODE", "BRANCH NAME", "BILL NO.", "BILL DATE", "PARTY NAME", "CITY NAME",
    "GST NO.", "COMPANY NAME", "GROUP NAME", "ITEM NAME", "SHADE NAME", "EAN CODE",
    "ITEM CODE", "PACK / SIZE", "PACKING", "SALE QUANTITY", "M.R.P.", "LOT NUMBER",
    "TAX-1(RS)", "TAX-2(RS)", "TAX-3(RS)", "GROUP1.GRP1", "GROUP4.GRP1", "GROUP9.GRP1",
    "GROSS AMOUNT", "NET AMOUNT", "RATE/UNIT", "GODOWN NAME", "HSN CODE", "GROUP-10",
]  # fmt: skip

RETAILER = "SHANKER REDYMADE STORE        -SIT"
SUPPLIER = "KEWAL KIRAN CLOTHING LIMITED.SI -DABHEL"


def _line(bill_no, ean, qty, party=RETAILER, company="KILLER", interstate=False):
    rate = Decimal("1000.00")
    gross = rate * qty
    half = (gross * Decimal("0.025")).quantize(Decimal("0.01"))
    tax1, tax3 = (None, half * 2) if interstate else (half, half)
    net = gross + (tax1 or 0) + tax3
    return [
        1, "2536", "SOUL INDIA", bill_no, "15/10/2026", party, "SITAMARHI", "10BAYPK5480R1ZU",
        company, None, "3353-ST STFT", "DARK INDIGO", ean, "3175236", "30", "76 cm", qty,
        "2624", None, None if tax1 is None else str(tax1), None, str(tax3), "JEANS",
        "KILLER FASH MENS JEANS", "AW26", str(gross), str(net), str(rate), "MAIN", "62034200",
        "STRAIGHT",
    ]  # fmt: skip


def _subtotal():
    row = [None] * len(HEADERS)
    row[3] = "BILL NO. WISE TOTALS"
    row[16] = 99
    return row


def _workbook(lines):
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws.append([None] * len(HEADERS))
    ws.append(["ITEMCODEWISE SALE REGISTER"] * len(HEADERS))
    ws.append(HEADERS)
    for line in lines:
        ws.append(line)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


FILE = [
    _line("GST-2052", "8909622412388", 3),
    _line("GST-2052", "8909622414603", 2),
    _subtotal(),
    _line("JKL-101", "8909622410667", 4, company="JUNIOR KILLER"),
    _line("GSR-540", "8909622412388", -1),
    _line("R-16", "8909544203712", 5, party=SUPPLIER, interstate=True),
    _subtotal(),
]


@pytest.fixture
def killer(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    return DimBrand.objects.get(brand_code="KILLER")


@pytest.fixture
def config(killer):
    return BrandUploadConfig.objects.get(brand=killer, document_type=DocumentType.SECONDARY_SALES)


def _batch(killer, config, user, name="sales.xlsx"):
    return UploadBatch.objects.create(
        brand=killer, config=config, uploaded_by=user, file_name=name, object_key=f"x/{name}"
    )


# --------------------------------------------------------------------------
# Tax
# --------------------------------------------------------------------------


def test_tax_is_the_sum_of_whichever_components_are_present():
    """Intra-state lines carry two halves, inter-state one whole. Keeping
    only the first non-blank -- which is what mapping all three columns to
    one field would do -- halves the tax on most lines."""
    components = ["tax_1", "tax_2", "tax_3"]

    assert tax_amount_from_components(
        {"tax_1": Decimal("44.99"), "tax_3": Decimal("44.99")}, components
    ) == Decimal("89.98")
    assert tax_amount_from_components({"tax_3": Decimal("89.98")}, components) == Decimal("89.98")
    assert tax_amount_from_components({}, components) is None


# --------------------------------------------------------------------------
# Routing
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_lines_to_the_supplier_route_to_purchases_negated(config):
    """Bill R-16 is goods going back to Kewal Kiran, recorded positive in
    the sales register. As primary-tier movement it belongs in purchases,
    negative, matching Pepe's own purchase-return convention."""
    rows = [
        {"party_name": SUPPLIER, "quantity": 5, "net_value": Decimal("5250.00"),
         "tax_amount": Decimal("250.00"), "unit_mrp": Decimal("2624"), "is_return": False},
        {"party_name": RETAILER, "quantity": 3, "net_value": Decimal("3150.00"),
         "unit_mrp": Decimal("2624"), "is_return": False},
    ]  # fmt: skip

    routed = route_register_rows(config, rows)

    purchase_return = routed[DocumentType.PRIMARY_PURCHASE][0]
    assert purchase_return["quantity"] == -5
    assert purchase_return["net_value"] == Decimal("-5250.00")
    assert purchase_return["tax_amount"] == Decimal("-250.00")
    assert purchase_return["unit_mrp"] == Decimal("2624")  # a price, not a movement
    assert purchase_return["is_return"] is True
    assert routed[DocumentType.SECONDARY_SALES][0]["quantity"] == 3


@pytest.mark.django_db
def test_a_retailer_return_stays_in_secondary(config):
    """The client described negative lines as purchase returns; in his file
    every negative line is a retailer returning goods, on a GSR bill."""
    rows = [{"party_name": RETAILER, "quantity": -1, "net_value": Decimal("-1050.00")}]

    routed = route_register_rows(config, rows)

    assert list(routed) == [DocumentType.SECONDARY_SALES]
    assert routed[DocumentType.SECONDARY_SALES][0]["quantity"] == -1


# --------------------------------------------------------------------------
# End to end
# --------------------------------------------------------------------------


@pytest.mark.django_db
@patch("apps.ingestion.backfill.storage")
def test_one_file_loads_sales_returns_and_the_purchase_return(
    mock_storage, killer, config, data_inserter_user
):
    junior = DimBrand.objects.get(brand_code="JUNIOR_KILLER")
    mock_storage.get.return_value = _workbook(FILE)
    batch = _batch(killer, config, data_inserter_user)

    result = execute_backfill(batch)

    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.LOADED
    assert result.skipped == 2
    by_bill: dict[tuple, int] = {}
    for r in FactSecondary.objects.all():
        by_bill[(r.bill_no, r.brand_id)] = by_bill.get((r.bill_no, r.brand_id), 0) + r.quantity
    assert by_bill == {
        ("GST-2052", killer.brand_id): 5,
        ("JKL-101", junior.brand_id): 4,
        ("GSR-540", killer.brand_id): -1,
    }

    returned = FactPurchase.objects.get(bill_no="R-16")
    assert returned.quantity == -5
    assert returned.is_return is True
    assert returned.extra["route"] == "purchase_return_from_sales_register"
    assert returned.party.party_type == PartyType.SUPPLIER

    retailer = DimParty.objects.get(party_type=PartyType.RETAILER, brand=killer)
    assert retailer.party_name == "SHANKER REDYMADE STORE -SIT"
    assert retailer.gst_no == "10BAYPK5480R1ZU"
    assert retailer.city == "SITAMARHI"

    line = FactSecondary.objects.filter(bill_no="GST-2052").first()
    assert line.tax_amount == Decimal(line.extra["tax_1"]) + Decimal(line.extra["tax_3"])
    assert line.season.season_code == "AW26"
    assert {s["table"] for s in batch.slices} == {"fact_secondary", "fact_purchase"}


@pytest.mark.django_db
@patch("apps.ingestion.backfill.storage")
def test_reuploading_replaces_both_tables(mock_storage, killer, config, super_admin_user):
    for name in ("first.xlsx", "second.xlsx"):
        mock_storage.get.return_value = _workbook(FILE)
        execute_backfill(_batch(killer, config, super_admin_user, name))

    assert FactSecondary.objects.count() == 4
    assert FactPurchase.objects.filter(bill_no="R-16").count() == 1


@pytest.mark.django_db
@patch("apps.ingestion.backfill.storage")
def test_a_blocked_sales_half_takes_the_purchase_return_with_it(
    mock_storage, killer, config, super_admin_user, data_inserter_user
):
    """Both halves of one file load together or not at all. Here the sales
    bills already exist, so a Data Inserter's re-upload is blocked -- and
    the purchase return, which on its own would have been a fresh load,
    must not land either."""
    mock_storage.get.return_value = _workbook(FILE[:2])
    execute_backfill(_batch(killer, config, super_admin_user, "earlier.xlsx"))
    assert not FactPurchase.objects.filter(bill_no="R-16").exists()

    # R-16 first, so the purchase return genuinely loads BEFORE the sales
    # half is blocked. With the sales lines first, the block would fire
    # before R-16 was ever attempted and this test would pass even with no
    # transaction at all.
    r16_first = [FILE[5]] + FILE[:5] + FILE[6:]
    mock_storage.get.return_value = _workbook(r16_first)
    blocked = _batch(killer, config, data_inserter_user, "later.xlsx")
    execute_backfill(blocked)

    blocked.refresh_from_db()
    assert blocked.status == UploadBatch.Status.FAILED
    assert "Super Admin" in blocked.failure_reason
    assert not FactPurchase.objects.filter(bill_no="R-16").exists()
    assert FactSecondary.objects.count() == 2


@pytest.mark.django_db
@patch("apps.ingestion.backfill.storage")
def test_uploaded_from_junior_killer_each_line_still_goes_to_its_own_brand(
    mock_storage, killer, super_admin_user
):
    """Junior Killer's Upload page offers the same register (also_for). A
    file mixing both brands lands exactly as it would under Killer."""
    junior = DimBrand.objects.get(brand_code="JUNIOR_KILLER")
    junior_config = BrandUploadConfig.objects.get(
        brand=junior, document_type=DocumentType.SECONDARY_SALES
    )
    mock_storage.get.return_value = _workbook(FILE)
    batch = UploadBatch.objects.create(
        brand=junior,
        config=junior_config,
        uploaded_by=super_admin_user,
        file_name="jk.xlsx",
        object_key="x/jk.xlsx",
    )

    execute_backfill(batch)

    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.LOADED, batch.failure_reason
    assert {(r.bill_no, r.brand_id) for r in FactSecondary.objects.all()} == {
        ("GST-2052", killer.brand_id),
        ("JKL-101", junior.brand_id),
        ("GSR-540", killer.brand_id),
    }
    assert FactPurchase.objects.get(bill_no="R-16").brand_id == killer.brand_id
