"""Orders vs dispatch, on both tiers.

Against the real Pepe AW26 sheet, over the financial year so far:

- Primary: 39,446 ordered, 33,484 purchased against them (84.89%), with
  7,932 short and 1,970 over across 3,996 EANs -- 286 EANs got nothing
  and 672 fell short. 335 units in season were bought unordered. TEES
  show why Short is reported: 103% dispatched, yet 316 units short.
- Secondary: 22,963 of the same 39,446 reached the retailer who ordered
  them (58.21%); 5,342 of 17,920 retailer-EAN lines got nothing.

The fixture below is small enough to work out by hand.
"""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.analytics.order_variance import order_seasons, order_variance
from apps.ingestion.backfill import execute_backfill
from apps.ingestion.models import UploadBatch
from apps.masterdata.models import BrandUploadConfig, DimBrand, DocumentType
from tests import test_orders as orders
from tests import test_pepe_registers as registers

pepe = registers.pepe  # seeds brands, calendar and upload configs

BUFFER = "PEPE JEANS - SOUL INDIA - BUFFER"

# Purchases (registers.PURCHASES, all AW26, billed 6 Oct 2026):
#   ...483069 Pepe 10 bought, 4 returned; ...610717 Kids 3; ...610724 Kids 2;
#   ...483076 Pepe 1.
# Sales (registers.SALES, 11 Oct 2026), all to the retailer:
#   ...483069 6 sold, 1 returned; ...610717 2.
# Orders (orders.ORDER): the retailer ...483069 4 + 2 and ...610717 3;
#   the buffer ...483076 5. Nothing for ...610724.
EXTRA_PURCHASES = [
    # Another season, never ordered: outside the report entirely.
    registers._purchase("Purchase", "P/9", "1192299001", "8905875499999", 7, season="SS26"),
    # A perennial line, never ordered: counts as dispatched unordered.
    registers._purchase(
        "Purchase", "P/9", "1192299001", "8905875488888", 2, season="FASHION BASICS"
    ),
]


@patch("apps.ingestion.backfill.storage")
def _load(user, pepe, document_type, workbook, mock_storage, season=None):
    mock_storage.get.return_value = workbook
    batch = UploadBatch.objects.create(
        brand=pepe,
        config=BrandUploadConfig.objects.get(brand=pepe, document_type=document_type),
        uploaded_by=user,
        file_name="ovd.xlsx",
        object_key="x/ovd.xlsx",
        season=season,
    )
    execute_backfill(batch)
    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.LOADED, batch.failure_reason


@pytest.fixture
def loaded(pepe, super_admin_user):
    _load(
        super_admin_user,
        pepe,
        DocumentType.PRIMARY_PURCHASE,
        registers._workbook(
            "PURCHASE", registers.PURCHASE_HEADERS, registers.PURCHASES + EXTRA_PURCHASES
        ),
    )
    _load(
        super_admin_user,
        pepe,
        DocumentType.SECONDARY_SALES,
        registers._workbook("SECONDARY", registers.SECONDARY_HEADERS, registers.SALES),
    )
    _load(super_admin_user, pepe, DocumentType.ORDER, orders._workbook(orders.ORDER), season="AW26")
    return [b.brand_id for b in DimBrand.objects.filter(brand_code__in=["PEPE", "PEPE_KIDS"])]


def _by_label(report):
    return {r["label"]: r for r in report["rows"]}


@pytest.mark.django_db
def test_primary_by_ean(loaded):
    report = order_variance("primary", loaded, "AW26", {}, "ean")
    rows = _by_label(report)

    def measures(ean):
        r = rows[ean]
        return (
            r["ordered"],
            r["dispatched"],
            r["short"],
            r["over"],
            r["not_ordered"],
            r["outcome"],
        )

    assert measures("8905875483069") == (6, 10, 0, 4, 0, "complete")
    assert measures("8905875610717") == (3, 3, 0, 0, 0, "complete")
    assert measures("8905875483076") == (5, 1, 4, 0, 0, "short")
    assert measures("8905875610724") == (0, 0, 0, 0, 2, "not_ordered")
    assert measures("8905875488888") == (0, 0, 0, 0, 2, "not_ordered")  # perennial
    assert "8905875499999" not in rows  # SS26, never ordered: another season's goods


@pytest.mark.django_db
def test_primary_total_shows_the_shortfall_the_percentage_hides(loaded):
    """100% dispatched overall -- and still 4 units short, because ...483069
    was over-delivered by exactly as much as ...483076 fell short."""
    total = order_variance("primary", loaded, "AW26", {}, "category")["total"]

    assert (total["ordered"], total["dispatched"]) == (14, 14)
    assert total["dispatch_pct"] == Decimal("100.00")
    assert (total["short"], total["over"]) == (4, 4)
    assert total["returned"] == 4
    assert total["return_pct_of_ordered"] == Decimal("28.57")
    assert (total["complete_lines"], total["short_lines"], total["not_ordered_lines"]) == (2, 1, 2)


@pytest.mark.django_db
def test_secondary_matches_each_retailer_to_its_own_order(loaded):
    report = order_variance("secondary", loaded, "AW26", {}, "party")
    rows = _by_label(report)

    retailer = rows[registers.RETAILER]
    assert (retailer["ordered"], retailer["dispatched"], retailer["short"]) == (9, 8, 1)
    assert retailer["returned"] == 1
    assert report["total"]["dispatch_pct"] == Decimal("88.89")


@pytest.mark.django_db
def test_boys_goods_on_a_mens_invoice_still_fill_the_kids_order(loaded):
    """...610717 is ordered under Pepe Kids (gender Boys) but billed on a
    men's SIPS invoice, so it is Pepe's sale (client, 9 Dec). Viewing Pepe
    Kids alone, the sale still counts against its order."""
    kids = list(DimBrand.objects.filter(brand_code="PEPE_KIDS").values_list("brand_id", flat=True))

    rows = _by_label(order_variance("secondary", kids, "AW26", {}, "ean"))

    boys = rows["8905875610717"]
    assert (boys["ordered"], boys["dispatched"], boys["short"]) == (3, 2, 1)
    assert rows["8905875610724"]["not_ordered"] == 1  # a SIPKS sale, never ordered
    assert "8905875483069" not in rows  # Pepe's line, not asked for


@pytest.mark.django_db
def test_own_buffer_stock_is_the_brands_order_not_a_retailers(loaded):
    """Soul India's buffer order counts against the brand -- it was asked
    for -- but no retailer placed it, so it is not a retailer shortfall.
    On the real sheet it is a third of the order: left in, retailer
    fulfilment reads 58% instead of 87%."""
    primary = _by_label(order_variance("primary", loaded, "AW26", {}, "ean"))
    secondary = _by_label(order_variance("secondary", loaded, "AW26", {}, "party"))

    assert primary["8905875483076"]["ordered"] == 5
    assert BUFFER not in secondary


@pytest.mark.django_db
def test_dispatch_outside_the_date_range_does_not_fill_the_order(loaded):
    report = order_variance("primary", loaded, "AW26", {"date_from": date(2026, 10, 7)}, "category")

    assert report["total"]["ordered"] == 14
    assert report["total"]["dispatched"] == 0
    assert report["total"]["nothing_lines"] == 3


@pytest.mark.django_db
def test_outcome_filter_lists_the_mismatched_eans(loaded):
    report = order_variance("primary", loaded, "AW26", {"outcome": "short"}, "ean")

    assert [r["label"] for r in report["rows"]] == ["8905875483076"]


@pytest.mark.django_db
def test_a_season_with_no_orders_reports_nothing_ordered(loaded):
    total = order_variance("primary", loaded, "SS27", {}, "category")["total"]

    assert total["ordered"] == 0
    assert total["dispatch_pct"] is None


@pytest.mark.django_db
def test_order_seasons(loaded):
    assert order_seasons(loaded) == ["AW26"]


# --------------------------------------------------------------------------
# Endpoint
# --------------------------------------------------------------------------


@pytest.fixture
def api(data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)
    return client


@pytest.mark.django_db
def test_endpoint_defaults_to_the_latest_season(loaded, api):
    response = api.get("/api/analytics/orders-vs-dispatch/", {"tier": "primary"})

    assert response.status_code == 200, response.data
    assert response.data["season"] == "AW26"
    assert response.data["seasons"] == ["AW26"]
    assert response.data["total"]["ordered"] == 14


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params",
    [
        {"tier": "tertiary"},
        {"tier": "primary", "by": "party"},
        {"tier": "secondary", "by": "store"},
        {"tier": "primary", "outcome": "lost"},
    ],
)
def test_endpoint_rejects_what_it_cannot_serve(loaded, api, params):
    assert api.get("/api/analytics/orders-vs-dispatch/", params).status_code == 400
