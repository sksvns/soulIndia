"""The Dashboard's universal date range (client feedback, 5 Dec).

A date range is a date window, like a sale period, so it travels the
same road: per-brand windows over fact_sales. These tests pin the two
ways that can go wrong silently -- a range that is ignored, and a range
that combines wrongly with a sale period -- and that a range covering a
whole financial year reproduces the materialized-view numbers exactly.
"""

from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.analytics import queries
from apps.analytics.filters import build_where, clip_to_date_range, pop_date_range
from apps.analytics.materialized_views import refresh_all
from apps.masterdata.models import DimBrand
from tests.test_sale_period_dashboard import EOSS, _sale, _window


@pytest.fixture
def killer(db):
    return DimBrand.objects.create(brand_code="KILLER", brand_name="Killer")


@pytest.fixture
def pepe(db):
    return DimBrand.objects.create(brand_code="PEPE", brand_name="Pepe")


D = date.fromisoformat


# --------------------------------------------------------------------------
# The seam
# --------------------------------------------------------------------------


def test_build_where_raises_on_date_keys_rather_than_dropping_them():
    with pytest.raises(ValueError, match="pop_date_range"):
        build_where("fact_sales", {"date_from": D("2026-04-01")})


def test_pop_date_range_does_not_mutate_the_cache_keyed_dict():
    filters = {"date_from": D("2026-04-01"), "category": "JEANS"}

    remaining, (date_from, date_to) = pop_date_range(filters)

    assert remaining == {"category": "JEANS"}
    assert (date_from, date_to) == (D("2026-04-01"), None)
    assert "date_from" in filters


def test_no_range_leaves_the_windows_alone():
    assert clip_to_date_range([1], None, None, None) is None
    assert clip_to_date_range([1], [], None, None) == []


def test_a_range_alone_becomes_one_window_per_brand():
    assert clip_to_date_range([1, 2], None, D("2026-04-01"), D("2026-12-06")) == [
        (1, D("2026-04-01"), D("2026-12-06")),
        (2, D("2026-04-01"), D("2026-12-06")),
    ]


def test_sale_period_windows_are_clipped_and_empty_ones_dropped():
    windows = [(1, D("2026-06-01"), D("2026-07-15")), (2, D("2026-01-01"), D("2026-02-28"))]

    clipped = clip_to_date_range([1, 2], windows, D("2026-07-01"), D("2026-12-31"))

    assert clipped == [(1, D("2026-07-01"), D("2026-07-15"))]


# --------------------------------------------------------------------------
# End to end over fact_sales
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_range_is_inclusive_at_both_ends(killer, seed_calendar):
    _sale(killer, D("2026-03-31"), "1")
    _sale(killer, D("2026-04-01"), "10")
    _sale(killer, D("2026-04-30"), "100")
    _sale(killer, D("2026-05-01"), "1000")
    refresh_all()

    total = queries.dashboard_summary(
        [killer.brand_id], {"date_from": D("2026-04-01"), "date_to": D("2026-04-30")}
    )["total"]

    assert total["net_value"] == 110


@pytest.mark.django_db
def test_a_range_covering_a_financial_year_matches_the_view_path(killer, pepe, seed_calendar):
    """The view path is what every number before this feature came from;
    the range path must not disagree with it, card by card."""
    for brand, day, store in [
        (killer, "2025-04-01", "S1"),
        (killer, "2025-11-15", "S2"),
        (killer, "2026-03-31", "S1"),
        (pepe, "2025-08-01", "P1"),
        (killer, "2026-04-01", "S3"),  # next FY: excluded by both
    ]:
        _sale(brand, D(day), "500", store_code=store, quantity=2)
    refresh_all()
    brand_ids = [killer.brand_id, pepe.brand_id]

    by_view = queries.dashboard_summary(brand_ids, {"financial_year": "25-26"})["total"]
    by_range = queries.dashboard_summary(
        brand_ids, {"date_from": D("2025-04-01"), "date_to": D("2026-03-31")}
    )["total"]

    assert by_range == by_view
    assert by_range["active_doors"] == 3


@pytest.mark.django_db
def test_a_range_and_a_sale_period_intersect(killer, seed_calendar):
    _window(killer, "2026-06-01", "2026-07-15")
    for day, value in [("2026-06-10", "1"), ("2026-07-05", "10"), ("2026-07-20", "100")]:
        _sale(killer, D(day), value)
    refresh_all()

    total = queries.dashboard_summary(
        [killer.brand_id], {**EOSS, "date_from": D("2026-07-01"), "date_to": D("2026-12-31")}
    )["total"]

    assert total["net_value"] == 10


@pytest.mark.django_db
def test_a_range_missing_the_sale_period_reads_zero(killer, seed_calendar):
    """Not the unfiltered total: the same safety contract as a sale
    period with nothing configured."""
    _window(killer, "2026-06-01", "2026-07-15")
    _sale(killer, D("2026-06-10"), "1")
    _sale(killer, D("2026-09-10"), "10")
    refresh_all()

    total = queries.dashboard_summary(
        [killer.brand_id], {**EOSS, "date_from": D("2026-09-01"), "date_to": D("2026-09-30")}
    )["total"]

    assert total["net_value"] == 0


@pytest.mark.django_db
def test_the_endpoint_takes_the_range_and_keys_the_cache_on_it(
    killer, seed_calendar, data_inserter_user
):
    _sale(killer, D("2026-04-10"), "10")
    _sale(killer, D("2026-05-10"), "100")
    refresh_all()
    api = APIClient()
    api.force_authenticate(user=data_inserter_user)

    april = api.get(
        "/api/analytics/dashboard/",
        {"brand_code": "KILLER", "date_from": "2026-04-01", "date_to": "2026-04-30"},
    )
    may = api.get(
        "/api/analytics/dashboard/",
        {"brand_code": "KILLER", "date_from": "2026-05-01", "date_to": "2026-05-31"},
    )

    assert april.data["total"]["net_value"] == 10
    assert may.data["total"]["net_value"] == 100
    assert may.data["cache_hit"] is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params", [{"date_from": "01/04/2026"}, {"date_from": "2026-05-01", "date_to": "2026-04-01"}]
)
def test_the_endpoint_rejects_a_malformed_range(killer, data_inserter_user, params):
    api = APIClient()
    api.force_authenticate(user=data_inserter_user)

    assert api.get("/api/analytics/dashboard/", params).status_code == 400
