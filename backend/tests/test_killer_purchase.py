"""Killer's purchase register through the seeded config.

The real file (15-30 Oct 2026, 1,100 lines) loaded and reconciled exactly --
22,005 units, 921 Killer and 179 Junior Killer lines -- but client data does
not belong in the repo, so these tests use a fixture built to the same
layout: banner rows, both brands in one file, and a grand total at the foot.
"""

from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from openpyxl import Workbook

from apps.ingestion.backfill import run_backfill_pipeline
from apps.ingestion.derivations import mrp_value_from_unit_mrp_and_quantity
from apps.ingestion.models import FactPurchase, UploadBatch
from apps.masterdata.models import BrandUploadConfig, DimBrand, DimParty, DocumentType

HEADERS = [
    "SNO.", "VOUCHER NO.", "BILL NO.", "BILL DATE", "PARTY NAME", "COMPANY NAME",
    "GROUP1.GRP1", "GROUP18.GRP1", "GROUP25.GRP1", "ADDLTIONAL ITEM CODE", "ITEM CODE",
    "ITEM NAME", "PACK / SIZE", "SHADE NAME", "TOTAL QUANTITY", "IGST", "TAX-(%)",
    "RATE", "MRP", "GROSS AMOUNT", "NET AMOUNT",
]  # fmt: skip


def _line(company, bill_no, ean, qty, rate="1000.00", mrp="2199", party=None):
    party = party or (
        "KEWAL KIRAN CLOTHING LTD (JUNIOR KILLER) -DABHEL"
        if company == "JUNIOR KILLER"
        else "KEWAL KIRAN CLOTHING LIMITED.SI -DABHEL"
    )
    gross = Decimal(rate) * qty
    tax = (gross * Decimal("0.05")).quantize(Decimal("0.01"))
    return [
        1, "PU-2026-10-15-1", bill_no, "30/09/2026", party, company, "SHIRTS", "(NIL)",
        "62052000", ean, "2895424", "4800 IND-FS", "M", "NAVY", qty, str(tax), "5",
        rate, mrp, str(gross), str(gross + tax),
    ]  # fmt: skip


def _workbook(lines):
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws.append([None] * len(HEADERS))
    ws.append(["PURCHASE REGISTER CROSS TAB From 15/10/2026 to 30/10/2026"] * len(HEADERS))
    ws.append(HEADERS)
    for line in lines:
        ws.append(line)
    total = [None] * len(HEADERS)
    total[14] = sum(line[14] for line in lines)  # the grand total the export appends
    ws.append(total)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


@pytest.fixture
def config(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    return BrandUploadConfig.objects.get(
        brand__brand_code="KILLER", document_type=DocumentType.PRIMARY_PURCHASE
    )


def test_mrp_value_is_unit_mrp_times_quantity():
    row = {"unit_mrp": Decimal("2199.00"), "quantity": 15}

    assert mrp_value_from_unit_mrp_and_quantity(row) == Decimal("32985.00")


def test_mrp_value_follows_the_sign_of_a_return():
    row = {"unit_mrp": Decimal("2199.00"), "quantity": -2}

    assert mrp_value_from_unit_mrp_and_quantity(row) == Decimal("-4398.00")


@pytest.mark.django_db
def test_the_seeded_config_reads_the_real_layout(config):
    rules = config.validation_rules

    assert rules["header_row"] == 2
    assert rules["sheet_name"] == "Report"
    assert rules["skip_row_when_blank"] == ["barcode", "party_name"]
    assert config.brand.brand_code == "KILLER"


@pytest.mark.django_db
def test_each_row_goes_to_the_brand_its_company_name_says(config):
    """The file mixes Killer and Junior Killer. The upload names one brand;
    each row is routed by its own COMPANY NAME."""
    killer = DimBrand.objects.get(brand_code="KILLER")
    junior = DimBrand.objects.get(brand_code="JUNIOR_KILLER")

    result = run_backfill_pipeline(
        killer,
        config,
        _workbook(
            [
                _line("KILLER", "KGD1-17160", "8909544220221", 15),
                _line("JUNIOR KILLER", "KGD1-17170", "8909435037280", 4),
            ]
        ),
        "purchase.xlsx",
    )

    assert result.errors == []
    assert {r["bill_no"]: r["brand_id"] for r in result.valid_rows} == {
        "KGD1-17160": killer.brand_id,
        "KGD1-17170": junior.brand_id,
    }
    assert result.skipped == 1  # the grand total


@pytest.mark.django_db
def test_company_name_matching_tolerates_case_and_padding(config):
    killer = DimBrand.objects.get(brand_code="KILLER")

    result = run_backfill_pipeline(
        killer,
        config,
        _workbook([_line("  junior   killer ", "KGD1-1", "8909435037280", 4)]),
        "purchase.xlsx",
    )

    assert result.errors == []
    assert (
        result.valid_rows[0]["brand_id"]
        == DimBrand.objects.get(brand_code="JUNIOR_KILLER").brand_id
    )


@pytest.mark.django_db
def test_an_unexpected_company_is_an_error_not_filed_under_the_upload_brand(config):
    """The dangerous failure would be a Pepe line arriving in a Killer file
    and being counted as Killer stock. It is rejected and reported instead."""
    killer = DimBrand.objects.get(brand_code="KILLER")

    result = run_backfill_pipeline(
        killer,
        config,
        _workbook(
            [
                _line("KILLER", "KGD1-1", "8909544220221", 15),
                _line("PEPE", "KGD1-2", "8909435037280", 4),
            ]
        ),
        "purchase.xlsx",
    )

    assert [r["bill_no"] for r in result.valid_rows] == ["KGD1-1"]
    assert [(e.field, e.row_no) for e in result.errors] == [("company_name", 5)]  # Excel row
    assert "PEPE" in result.errors[0].reason


@pytest.mark.django_db
@patch("apps.ingestion.backfill.analytics_cache")
@patch("apps.ingestion.backfill.storage")
def test_a_mixed_file_loads_both_brands_and_busts_both_caches(
    mock_storage, mock_cache, config, data_inserter_user
):
    """Busting only the upload's brand would leave Junior Killer's dashboard
    showing pre-upload numbers until the cache expired."""
    from apps.ingestion.backfill import execute_backfill

    killer = DimBrand.objects.get(brand_code="KILLER")
    junior = DimBrand.objects.get(brand_code="JUNIOR_KILLER")
    mock_storage.get.return_value = _workbook(
        [
            _line("KILLER", "KGD1-17160", "8909544220221", 15),
            _line("KILLER", "KGD1-17160", "8909435012829", 7),
            _line("JUNIOR KILLER", "KGD1-17170", "8909435037280", 4),
        ]
    )
    batch = UploadBatch.objects.create(
        brand=killer,
        config=config,
        uploaded_by=data_inserter_user,
        file_name="purchase.xlsx",
        object_key="x/purchase.xlsx",
    )

    execute_backfill(batch)

    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.LOADED
    assert FactPurchase.objects.filter(brand=killer).count() == 2
    assert FactPurchase.objects.filter(brand=junior).count() == 1
    assert sum(FactPurchase.objects.values_list("quantity", flat=True)) == 26
    line = FactPurchase.objects.get(brand=killer, quantity=15)
    assert line.mrp_value == Decimal("32985.00")
    assert line.item_rate == Decimal("1000.00")
    assert DimParty.objects.filter(brand=junior).get().party_name == (
        "KEWAL KIRAN CLOTHING LTD (JUNIOR KILLER) -DABHEL"
    )
    busted = {call.args[0] for call in mock_cache.bust.call_args_list}
    assert busted == {killer.brand_id, junior.brand_id}
