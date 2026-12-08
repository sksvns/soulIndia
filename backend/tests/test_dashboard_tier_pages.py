"""The per-tier Dashboard pages: breakdown granularity driven by the date
range, and the register pages' period breakdown and ranking.

Against the real Oct files: purchases over the FY-to-date range chart as
September 9,003 / October 13,002 (returns -676 in October), summing to
the 22,005 on the cards; the sales register charts as three weeks of
October summing to 24,574; the top retailer is CHANDA MAMA. -HAJIPUR at
578 units, as in the file.
"""

from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.analytics import queries
from apps.analytics.filters import range_period
from apps.analytics.materialized_views import refresh_all
from apps.analytics.register_queries import register_breakdown, register_ranking
from tests import test_purchase_dashboard as purchase_dashboard
from tests.test_sale_period_dashboard import _sale

D = date.fromisoformat

# Fixtures: the Killer registers loaded through the real pipeline.
killer = purchase_dashboard.killer
brands = purchase_dashboard.brands
loaded = purchase_dashboard.loaded


# --------------------------------------------------------------------------
# Granularity from the range
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "date_from, date_to, expected",
    [
        ("2026-04-01", "2026-12-08", ("26-27", None)),  # the default: FY so far
        ("2026-10-01", "2026-10-31", ("26-27", 10)),
        ("2027-02-03", "2027-02-20", ("26-27", 2)),  # Jan-Mar: second calendar year
        ("2026-03-15", "2026-04-15", (None, None)),  # straddles two FYs
        ("2026-10-25", "2026-11-05", ("26-27", None)),  # two months of one FY
    ],
)
def test_range_period(date_from, date_to, expected):
    assert range_period(D(date_from), D(date_to)) == expected


def test_no_range_no_period():
    assert range_period(None, D("2026-10-31")) == (None, None)


@pytest.mark.django_db
def test_sell_through_charts_the_default_range_by_month(seed_calendar):
    """Before this, a range with no Year picked charted as one bar."""
    from apps.masterdata.models import DimBrand

    brand = DimBrand.objects.create(brand_code="KILLER", brand_name="Killer")
    _sale(brand, D("2026-04-10"), "10")
    _sale(brand, D("2026-06-10"), "100")
    refresh_all()

    by_range = queries.dashboard_summary(
        [brand.brand_id], {"date_from": D("2026-04-01"), "date_to": D("2026-12-08")}
    )
    one_month = queries.dashboard_summary(
        [brand.brand_id], {"date_from": D("2026-06-01"), "date_to": D("2026-06-30")}
    )
    two_years = queries.dashboard_summary(
        [brand.brand_id], {"date_from": D("2025-04-01"), "date_to": D("2026-12-08")}
    )

    assert by_range["granularity"] == "month"
    assert [r["label"] for r in by_range["breakdown"]] == ["April", "June"]
    assert one_month["granularity"] == "week"
    assert one_month["total"]["net_value"] == 100
    assert two_years["granularity"] == "year"


# --------------------------------------------------------------------------
# Register pages
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_purchase_breakdown_by_month_splits_returns_out(loaded):
    """Purchases are billed 30 Sep (16 units across both brands); R-16,
    the return, on 15 Oct."""
    killer_brand, junior = loaded

    result = register_breakdown(
        "purchase",
        [killer_brand.brand_id, junior.brand_id],
        {"date_from": D("2026-04-01"), "date_to": D("2026-12-08")},
    )

    assert result["granularity"] == "month"
    assert [(r["label"], r["quantity"], r["returned_quantity"]) for r in result["breakdown"]] == [
        ("September 2026", 16, 0),
        ("October 2026", 0, -5),
    ]


@pytest.mark.django_db
def test_breakdown_sums_to_the_cards(loaded):
    from apps.analytics.register_queries import register_summary

    killer_brand, junior = loaded
    ids = [killer_brand.brand_id, junior.brand_id]
    scope = {"date_from": D("2026-09-01"), "date_to": D("2026-10-31")}

    rows = register_breakdown("secondary", ids, scope)["breakdown"]
    cards = register_summary("secondary", ids, scope)

    assert sum(r["net_value"] for r in rows) == cards["total"]["net_value"]
    assert sum(r["returned_quantity"] for r in rows) == cards["returns"]["quantity"]


@pytest.mark.django_db
def test_retailer_ranking_combines_brands_and_orders_by_value(loaded):
    killer_brand, junior = loaded

    ranking = register_ranking("secondary", [killer_brand.brand_id, junior.brand_id], {}, "party")

    assert [(r["label"], r["quantity"], r["returned_quantity"]) for r in ranking] == [
        ("SHANKER REDYMADE STORE -SIT", 9, -1)
    ]
    assert ranking[0]["city"] == "SITAMARHI"


@pytest.mark.django_db
def test_category_ranking(loaded):
    killer_brand, _ = loaded

    ranking = register_ranking("purchase", [killer_brand.brand_id], {}, "category")

    assert [(r["label"], r["quantity"], r["returned_quantity"]) for r in ranking] == [
        ("SHIRTS", 14, 0),
        ("JEANS", 0, -5),
    ]


@pytest.mark.django_db
def test_detail_endpoints(loaded, data_inserter_user):
    api = APIClient()
    api.force_authenticate(user=data_inserter_user)
    scope = {"date_from": "2026-04-01", "date_to": "2026-12-08"}

    purchases = api.get("/api/analytics/purchases/detail/", {"brand_code": "KILLER", **scope})
    again = api.get("/api/analytics/purchases/detail/", {"brand_code": "KILLER", **scope})
    sales = api.get("/api/analytics/sales/detail/", scope)
    bad = api.get("/api/analytics/sales/detail/", {"by": "store"})

    assert purchases.data["granularity"] == "month"
    assert purchases.data["ranking_by"] == "category"
    assert again.data["cache_hit"] is True
    assert sales.data["ranking_by"] == "party"
    assert sales.data["ranking"][0]["label"] == "SHANKER REDYMADE STORE -SIT"
    assert bad.status_code == 400
