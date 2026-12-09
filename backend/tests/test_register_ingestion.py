"""Loading ERP billing registers -- the purchase register first.

The fixtures reproduce the real Killer register's shape rather than an
idealised one: a blank row and a title banner above the header, bill
subtotal rows interleaved with the lines, and a grand total at the bottom.
Every one of those was measured in the 15-30 Oct 2026 file, and each would
corrupt the load if mishandled -- the subtotals alone double the unit count.
"""

from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from openpyxl import Workbook

from apps.ingestion.backfill import run_backfill_pipeline
from apps.ingestion.loader import DataAlterationNotPermitted
from apps.ingestion.models import DataAlterationAudit, FactPurchase, UploadBatch
from apps.ingestion.register_loader import load_register_batch, spec_for
from apps.ingestion.validation import validate_rows
from apps.masterdata.models import (
    BrandUploadConfig,
    DimBrand,
    DimParty,
    DocumentType,
    PartyType,
)

HEADERS = [
    "SNO.",
    "VOUCHER NO.",
    "BILL NO.",
    "BILL DATE",
    "PARTY NAME",
    "COMPANY NAME",
    "GROUP1.GRP1",
    "ADDLTIONAL ITEM CODE",
    "PACK / SIZE",
    "SHADE NAME",
    "TOTAL QUANTITY",
    "IGST",
    "RATE",
    "MRP",
    "NET AMOUNT",
]

COLUMN_MAP = {
    "bill_date": {"source": ["BILL DATE"], "cast": "excel_serial_date"},
    "bill_no": {"source": ["BILL NO."], "cast": "str"},
    "party_name": {"source": ["PARTY NAME"], "cast": "str"},
    "barcode": {"source": ["ADDLTIONAL ITEM CODE"], "cast": "barcode"},
    "category": {"source": ["GROUP1.GRP1"], "cast": "str"},
    "size": {"source": ["PACK / SIZE"], "cast": "str"},
    "color": {"source": ["SHADE NAME"], "cast": "str"},
    "quantity": {"source": ["TOTAL QUANTITY"], "cast": "int"},
    "tax_amount": {"source": ["IGST"], "cast": "decimal"},
    "item_rate": {"source": ["RATE"], "cast": "decimal"},
    "unit_mrp": {"source": ["MRP"], "cast": "decimal"},
    "net_value": {"source": ["NET AMOUNT"], "cast": "decimal"},
}

VALIDATION_RULES = {
    "required_canonical_fields": [
        "bill_date",
        "bill_no",
        "party_name",
        "barcode",
        "quantity",
        "net_value",
    ],
    "header_row": 2,
    "skip_row_when_blank": ["barcode", "party_name"],
}


def _line(bill_no, ean, qty, net, bill_date="30/09/2026", party="KEWAL KIRAN CLOTHING"):
    return [
        1,
        "PU-2026-10-15-1",
        bill_no,
        bill_date,
        party,
        "KILLER",
        "SHIRTS",
        ean,
        "M",
        "NAVY",
        qty,
        "10.00",
        "1055.52",
        "2199",
        net,
    ]


def _subtotal(qty, net):
    """A bill subtotal, shaped as the real export writes it: no item, no
    party, a label, and a quantity -- which is what makes it dangerous."""
    row = [None] * len(HEADERS)
    row[2] = "BILL NO. WISE TOTALS"
    row[10] = qty
    row[14] = net
    return row


def register_workbook(lines):
    """Blank row, banner, header, then lines -- the real file's layout."""
    wb = Workbook()
    ws = wb.active
    ws.append([None] * len(HEADERS))
    ws.append(["PURCHASE REGISTER CROSS TAB From 15/10/2026 to 30/10/2026"] * len(HEADERS))
    ws.append(HEADERS)
    for line in lines:
        ws.append(line)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    buffer.name = "purchase.xlsx"
    return buffer


@pytest.fixture
def killer(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    return DimBrand.objects.get(brand_code="KILLER")


@pytest.fixture
def purchase_config(killer):
    return BrandUploadConfig.objects.create(
        brand=killer,
        product_line="menswear",
        document_type=DocumentType.PRIMARY_PURCHASE,
        name="KILLER menswear purchase",
        column_map=COLUMN_MAP,
        date_source="BILL DATE",
        validation_rules=VALIDATION_RULES,
    )


def _load(killer, config, user, lines, name="purchase.xlsx"):
    result = run_backfill_pipeline(killer, config, register_workbook(lines), name)
    batch = UploadBatch.objects.create(
        brand=killer, config=config, uploaded_by=user, file_name=name, object_key=f"x/{name}"
    )
    slices = load_register_batch(batch, result.valid_rows, spec_for(config.document_type))
    return result, slices


# --------------------------------------------------------------------------
# Reading the file
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_header_is_found_below_the_banner(killer, purchase_config):
    """Read with the default header row, the title banner becomes the
    column names and every required column is reported missing."""
    result = run_backfill_pipeline(
        killer,
        purchase_config,
        register_workbook([_line("B1", "8909544220221", 15, "16624.44")]),
        "purchase.xlsx",
    )

    assert result.errors == []
    assert len(result.valid_rows) == 1
    assert result.valid_rows[0]["bill_no"] == "B1"


@pytest.mark.django_db
def test_subtotal_and_grand_total_rows_are_skipped_not_loaded(killer, purchase_config):
    """The real sales register sums to 99,432 units with its subtotals and
    24,858 without. Loading them would quadruple every total."""
    lines = [
        _line("B1", "8909544220221", 15, "100.00"),
        _line("B1", "8909435037280", 7, "50.00"),
        _subtotal(22, "150.00"),
        _line("B2", "8909435012829", 3, "30.00"),
        _subtotal(3, "30.00"),
        _subtotal(25, "180.00"),  # grand total
    ]

    result = run_backfill_pipeline(
        killer, purchase_config, register_workbook(lines), "purchase.xlsx"
    )

    assert len(result.valid_rows) == 3
    assert sum(r["quantity"] for r in result.valid_rows) == 25
    assert result.skipped == 3
    assert result.errors == []


@pytest.mark.django_db
def test_a_real_line_missing_only_its_ean_is_reported_not_skipped(killer, purchase_config):
    """Skipping needs EVERY listed field blank. A genuine line that lost its
    EAN still has a party, so it must reach the error report rather than
    vanish silently with the furniture."""
    lines = [_line("B1", None, 15, "100.00")]

    result = run_backfill_pipeline(
        killer, purchase_config, register_workbook(lines), "purchase.xlsx"
    )

    assert result.skipped == 0
    assert result.valid_rows == []
    assert [e.field for e in result.errors] == ["barcode"]


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------


def _row(**fields):
    return {"_row_no": 1, "_coercion_errors": {}, **fields}


def test_a_register_accepts_zero_quantity():
    """On a register a zero is a meaningful line, and on the variance report
    it is the very case being measured."""
    errors = validate_rows(
        [_row(quantity=0, net_value=Decimal("0"))],
        COLUMN_MAP,
        {"required_canonical_fields": []},
        document_type=DocumentType.PRIMARY_PURCHASE,
    )

    assert errors == []


def test_sell_through_still_rejects_zero_quantity():
    """The split must not loosen the Phase 1 rules."""
    errors = validate_rows(
        [_row(quantity=0, unit_mrp=Decimal("100"), mrp_value=Decimal("0"), net_value=Decimal("0"))],
        {},
        {"required_canonical_fields": []},
    )

    assert [e.field for e in errors] == ["quantity"]


def test_a_register_return_with_a_positive_net_is_rejected():
    """All 322 real returns pair a negative quantity with a negative net.
    The opposite pairing has no legitimate example."""
    errors = validate_rows(
        [_row(quantity=-2, net_value=Decimal("500"))],
        COLUMN_MAP,
        {"required_canonical_fields": []},
        document_type=DocumentType.PRIMARY_PURCHASE,
    )

    assert [e.field for e in errors] == ["net_value"]


def test_a_register_return_with_a_negative_net_is_accepted():
    errors = validate_rows(
        [_row(quantity=-2, net_value=Decimal("-500"))],
        COLUMN_MAP,
        {"required_canonical_fields": []},
        document_type=DocumentType.PRIMARY_PURCHASE,
    )

    assert errors == []


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_purchase_register_loads_into_fact_purchase(killer, purchase_config, data_inserter_user):
    _result, slices = _load(
        killer,
        purchase_config,
        data_inserter_user,
        [_line("B1", "8909544220221", 15, "100.00"), _line("B2", "8909435012829", 3, "30.00")],
    )

    rows = FactPurchase.objects.filter(brand=killer)
    assert rows.count() == 2
    assert {r.bill_no for r in rows} == {"B1", "B2"}
    assert rows.get(bill_no="B1").bill_date == date(2026, 9, 30)
    assert rows.get(bill_no="B1").tax_amount == Decimal("10.00")
    assert DimParty.objects.get(brand=killer).party_type == PartyType.SUPPLIER
    assert [s["bill_no"] for s in slices] == ["B1", "B2"]


@pytest.mark.django_db
def test_reuploading_the_same_file_replaces_rather_than_duplicates(
    killer, purchase_config, super_admin_user
):
    lines = [_line("B1", "8909544220221", 15, "100.00")]

    _load(killer, purchase_config, super_admin_user, lines, "first.xlsx")
    _load(killer, purchase_config, super_admin_user, lines, "second.xlsx")

    assert FactPurchase.objects.filter(brand=killer).count() == 1


@pytest.mark.django_db
def test_a_file_only_replaces_the_bills_it_contains(killer, purchase_config, super_admin_user):
    """The reason the correction unit is the bill and not the month. The
    real purchase register is filtered by receipt date but 806 of its 1,100
    lines carry a September bill date, so date ranges never line up between
    files. A later file must never delete bills it does not contain."""
    _load(
        killer,
        purchase_config,
        super_admin_user,
        [_line("B1", "8909544220221", 15, "100.00"), _line("B2", "8909435012829", 3, "30.00")],
        "first.xlsx",
    )
    _load(
        killer,
        purchase_config,
        super_admin_user,
        [_line("B2", "8909435012829", 9, "90.00")],
        "second.xlsx",
    )

    rows = {r.bill_no: r.quantity for r in FactPurchase.objects.filter(brand=killer)}
    assert rows == {"B1": 15, "B2": 9}


@pytest.mark.django_db
def test_replacing_a_loaded_bill_needs_super_admin_and_is_audited(
    killer, purchase_config, super_admin_user, data_inserter_user
):
    """Same ADR-0003 protection the sales data has. A fresh bill is never
    gated; overwriting one is."""
    lines = [_line("B1", "8909544220221", 15, "100.00")]
    _load(killer, purchase_config, super_admin_user, lines, "first.xlsx")

    with pytest.raises(DataAlterationNotPermitted):
        _load(killer, purchase_config, data_inserter_user, lines, "second.xlsx")

    audit = DataAlterationAudit.objects.get()
    assert audit.allowed is False
    assert audit.details["bills"][0]["bill_no"] == "B1"
    assert FactPurchase.objects.get().quantity == 15


@pytest.mark.django_db
def test_a_fresh_bill_is_never_gated(killer, purchase_config, data_inserter_user):
    _load(killer, purchase_config, data_inserter_user, [_line("B1", "8909544220221", 15, "100.00")])

    assert DataAlterationAudit.objects.count() == 0
    assert FactPurchase.objects.count() == 1


@pytest.mark.django_db
def test_rows_carrying_their_own_brand_land_in_that_brands_partition(
    killer, purchase_config, data_inserter_user
):
    """Killer's registers mix Killer and Junior Killer in one file. The
    loader honours a row's own brand, so Day 4 only has to work out which
    brand a row is, not change how rows are stored."""
    junior = DimBrand.objects.get(brand_code="JUNIOR_KILLER")
    result = run_backfill_pipeline(
        killer,
        purchase_config,
        register_workbook(
            [_line("B1", "8909544220221", 15, "100.00"), _line("B2", "8909435012829", 3, "30.00")]
        ),
        "purchase.xlsx",
    )
    result.valid_rows[1]["brand_id"] = junior.brand_id
    from apps.ingestion.backfill import _resolve_register_dimensions

    _resolve_register_dimensions(
        killer, spec_for(DocumentType.PRIMARY_PURCHASE).party_type, result.valid_rows
    )
    batch = UploadBatch.objects.create(
        brand=killer,
        config=purchase_config,
        uploaded_by=data_inserter_user,
        file_name="mixed.xlsx",
        object_key="x/mixed.xlsx",
    )
    load_register_batch(batch, result.valid_rows, spec_for(DocumentType.PRIMARY_PURCHASE))

    assert FactPurchase.objects.filter(brand=killer).count() == 1
    assert FactPurchase.objects.filter(brand=junior).count() == 1
    # Parties are brand-scoped, so the same supplier exists once per brand.
    assert DimParty.objects.filter(party_name="KEWAL KIRAN CLOTHING").count() == 2


@pytest.mark.django_db
@patch("apps.ingestion.backfill.refresh_all")
@patch("apps.ingestion.backfill.storage")
def test_a_register_load_does_not_refresh_the_sales_views(
    mock_storage, mock_refresh, killer, purchase_config, data_inserter_user
):
    """All five materialized views are built over fact_sales, and refreshing
    them is the slowest step of a load. A purchase load changes none of
    them."""
    from apps.ingestion.backfill import execute_backfill

    mock_storage.get.return_value = register_workbook([_line("B1", "8909544220221", 15, "1.00")])
    batch = UploadBatch.objects.create(
        brand=killer,
        config=purchase_config,
        uploaded_by=data_inserter_user,
        file_name="purchase.xlsx",
        object_key="x/purchase.xlsx",
    )

    execute_backfill(batch)

    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.LOADED
    assert batch.row_count == 1
    mock_refresh.assert_not_called()
