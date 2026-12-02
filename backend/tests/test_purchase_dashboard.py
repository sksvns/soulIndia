"""The Dashboard's Purchase section, over data loaded through the real
register pipeline.

Against the real Oct files the cards matched the purchase register
exactly: Killer 21,429 units / Rs 3,56,83,289.06 billed / Rs 20,13,018.03
IGST / Rs 6,99,53,826 MRP, Junior Killer 576 / Rs 6,67,213.12, with
R-16's 676 units shown as returns rather than netted in.
"""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.analytics.register_queries import register_filter_options, register_summary
from apps.ingestion.backfill import execute_backfill
from apps.ingestion.models import UploadBatch
from apps.masterdata.models import BrandUploadConfig, DimBrand, DimProduct, DocumentType
from tests import test_killer_purchase as purchase_file
from tests import test_killer_secondary as sales_file

# 8909622412388 is also sold to a retailer in sales_file.FILE, under
# AW26; the other two EANs never appear in the sales register.
PURCHASES = [
    purchase_file._line("KILLER", "KGD1-1", "8909622412388", 10),
    purchase_file._line("KILLER", "KGD1-2", "8909544220221", 4),
    purchase_file._line("JUNIOR KILLER", "KGD1-3", "8909435037280", 2),
]


def _upload(brand, document_type, workbook, user, name):
    config = BrandUploadConfig.objects.get(brand=brand, document_type=document_type)
    batch = UploadBatch.objects.create(
        brand=brand, config=config, uploaded_by=user, file_name=name, object_key=f"x/{name}"
    )
    with patch("apps.ingestion.backfill.storage") as storage:
        storage.get.return_value = workbook
        execute_backfill(batch)
    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.LOADED, batch.failure_reason


@pytest.fixture
def brands(killer):
    return killer, DimBrand.objects.get(brand_code="JUNIOR_KILLER")


@pytest.fixture
def loaded(brands, super_admin_user):
    killer, _ = brands
    _upload(
        killer,
        DocumentType.PRIMARY_PURCHASE,
        purchase_file._workbook(PURCHASES),
        super_admin_user,
        "purchase.xlsx",
    )
    _upload(
        killer,
        DocumentType.SECONDARY_SALES,
        sales_file._workbook(sales_file.FILE),
        super_admin_user,
        "sales.xlsx",
    )
    return brands


killer = sales_file.killer  # seeds brands, calendar and upload configs


def _ids(*brands):
    return [b.brand_id for b in brands]


@pytest.mark.django_db
def test_cards_total_the_purchases_with_returns_beside_them(loaded):
    """Each line is 1,000 a unit + 5% tax at MRP 2,199. R-16, the return
    from the sales register, is 5 units at 1,000 + 250 IGST, MRP 2,624."""
    killer, _ = loaded

    summary = register_summary("purchase", _ids(killer), {})

    assert summary["total"] == {
        "quantity": 14,
        "net_value": Decimal("14700.00"),
        "mrp_value": Decimal("30786.00"),
        "tax_amount": Decimal("700.00"),
    }
    assert summary["returns"] == {
        "quantity": -5,
        "net_value": Decimal("-5250.00"),
        "mrp_value": Decimal("-13120.00"),
        "tax_amount": Decimal("-250.00"),
    }


@pytest.mark.django_db
def test_all_brands_combined_adds_junior_killer(loaded):
    killer, junior = loaded

    assert register_summary("purchase", _ids(junior), {})["total"]["quantity"] == 2
    assert register_summary("purchase", _ids(killer, junior), {})["total"]["quantity"] == 16


@pytest.mark.django_db
def test_a_purchase_takes_its_season_from_the_sales_register(loaded):
    """The purchase register has no season column. KGD1-1's EAN is sold
    under AW26, so it counts as AW26; KGD1-2's is never sold, so it has no
    season and drops out. R-16 carries AW26 on its own line."""
    killer, junior = loaded

    summary = register_summary("purchase", _ids(killer, junior), {"season": "AW26"})

    assert summary["total"]["quantity"] == 10
    assert summary["returns"]["quantity"] == -5


@pytest.mark.django_db
def test_month_and_bill_date_filter_on_the_bill_date(loaded):
    """The purchases are billed 30 Sep; R-16 on 15 Oct."""
    killer, _ = loaded

    september = register_summary("purchase", _ids(killer), {"month": 9})
    october = register_summary("purchase", _ids(killer), {"date_from": date(2026, 10, 1)})
    one_day = register_summary(
        "purchase", _ids(killer), {"date_from": date(2026, 9, 30), "date_to": date(2026, 9, 30)}
    )

    assert (september["total"]["quantity"], september["returns"]["quantity"]) == (14, 0)
    assert (october["total"]["quantity"], october["returns"]["quantity"]) == (0, -5)
    assert one_day["total"]["quantity"] == 14


@pytest.mark.django_db
def test_category_filter(loaded):
    killer, _ = loaded
    DimProduct.objects.filter(brand=killer, barcode="8909544220221").update(category="BLAZERS")

    summary = register_summary("purchase", _ids(killer), {"category": "BLAZERS"})

    assert summary["total"]["quantity"] == 4
    assert summary["returns"]["quantity"] == 0


@pytest.mark.django_db
def test_no_purchases_reads_as_zeros(brands):
    killer, _ = brands

    summary = register_summary("purchase", _ids(killer), {})

    assert summary["total"]["quantity"] == 0
    assert summary["returns"]["net_value"] == 0


@pytest.mark.django_db
def test_filter_options_list_only_what_has_data(loaded):
    killer, junior = loaded

    options = register_filter_options("purchase", _ids(killer, junior))

    assert options["financial_years"] == ["26-27"]
    assert options["seasons"] == ["AW26"]
    assert options["categories"] == ["JEANS", "SHIRTS"]  # JEANS: R-16's returned stock
    assert (options["date_min"], options["date_max"]) == ("2026-09-30", "2026-10-15")


# --------------------------------------------------------------------------
# Endpoint
# --------------------------------------------------------------------------


@pytest.fixture
def api(data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)
    return client


@pytest.mark.django_db
def test_endpoint_serves_one_brand_from_cache(loaded, api):
    first = api.get("/api/analytics/purchases/", {"brand_code": "KILLER", "month": "9"})
    second = api.get("/api/analytics/purchases/", {"brand_code": "KILLER", "month": "9"})

    assert first.status_code == 200
    assert first.data["total"]["quantity"] == 14
    assert first.data["brand_code"] == "KILLER"
    assert (first.data["cache_hit"], second.data["cache_hit"]) == (False, True)


@pytest.mark.django_db
def test_endpoint_defaults_to_every_brand(loaded, api):
    response = api.get("/api/analytics/purchases/")

    assert response.data["total"]["quantity"] == 16
    assert response.data["brand_code"] is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "30/09/2026"},
        {"date_from": "2026-10-02", "date_to": "2026-10-01"},
        {"month": "Sept"},
    ],
)
def test_endpoint_rejects_malformed_filters(loaded, api, params):
    """A filter that cannot be honoured is refused, never ignored -- an
    ignored date range would show every bill under a label saying it
    shows some."""
    assert api.get("/api/analytics/purchases/", params).status_code == 400


@pytest.mark.django_db
def test_filter_options_endpoint(loaded, api):
    response = api.get("/api/analytics/purchases/filter-options/", {"brand_code": "KILLER"})

    assert response.status_code == 200
    assert response.data["seasons"] == ["AW26"]
