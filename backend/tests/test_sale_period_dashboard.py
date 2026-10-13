"""The Dashboard's Season > Sale Period filter.

Two failure modes dominate this feature and most of these tests exist for
them: a filter that is quietly ignored (showing the unfiltered total under
a season label), and a window applied to the wrong brand when several are
combined. Both produce plausible numbers, so neither would be caught by
eye.
"""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.analytics import queries
from apps.analytics.filters import build_sale_period_where, build_where, pop_sale_period
from apps.analytics.materialized_views import refresh_all
from apps.ingestion.models import FactSales
from apps.ingestion.partitioning import ensure_partition_for_date
from apps.masterdata.models import (
    BrandSalePeriod,
    DimBrand,
    DimCalendar,
    DimProduct,
    DimStore,
)


@pytest.fixture
def killer(db):
    return DimBrand.objects.create(brand_code="KILLER", brand_name="Killer")


@pytest.fixture
def pepe(db):
    return DimBrand.objects.create(brand_code="PEPE", brand_name="Pepe")


def _sale(brand, sale_date, net_value, category="SHIRTS", store_code="S1", quantity=1):
    store, _ = DimStore.objects.get_or_create(
        brand=brand, store_code=store_code, defaults={"store_name": store_code}
    )
    product, _ = DimProduct.objects.get_or_create(
        brand=brand, barcode=f"BC-{category}", defaults={"category": category}
    )
    calendar_date = DimCalendar.objects.get(date=sale_date)
    ensure_partition_for_date(brand.brand_id, sale_date)
    return FactSales.objects.create(
        brand=brand,
        store=store,
        product=product,
        date=calendar_date,
        sale_date=sale_date,
        invoice_no="INV1",
        quantity=quantity,
        unit_mrp=Decimal("1000.00"),
        mrp_value=Decimal("1000.00") * quantity,
        net_value=Decimal(net_value),
        discount_value=Decimal("0.00"),
    )


def _window(brand, start, end, season="SS26", period="EOSS"):
    return BrandSalePeriod.objects.create(
        brand=brand,
        season_label=season,
        sale_period=period,
        start_date=date.fromisoformat(start),
        end_date=date.fromisoformat(end),
    )


EOSS = {"sale_season": "SS26", "sale_period": "EOSS"}


# --------------------------------------------------------------------------
# The fail-loud seam
# --------------------------------------------------------------------------


def test_build_where_raises_on_sale_period_keys_rather_than_dropping_them():
    """The "not silently dropped" test. Every other unsupported key is a
    no-op; these two would turn an unfiltered total into a confidently
    wrong answer, so they have to fail loudly instead."""
    with pytest.raises(ValueError, match="sale_period"):
        build_where("fact_sales", {"sale_period": "EOSS"})
    with pytest.raises(ValueError, match="sale_season"):
        build_where("dashboard_category_perf", {"sale_season": "SS26"})


def test_build_where_still_silently_drops_ordinary_unsupported_filters():
    """Guards against over-correcting the above into a global strict mode
    -- the existing silent-drop behaviour is deliberate and load-bearing."""
    sql, params = build_where("mv_store_perf", {"category": "SHIRTS", "financial_year": "26-27"})

    assert sql == "financial_year = %(filter_financial_year)s"
    assert params == {"filter_financial_year": "26-27"}


def test_pop_sale_period_splits_the_dict_without_mutating_it():
    """The original dict is what the cache key hashed, so it has to keep
    both keys or two selections collide on one cache entry."""
    original = {"category": "SHIRTS", **EOSS}

    remaining, selection = pop_sale_period(original)

    assert remaining == {"category": "SHIRTS"}
    assert selection == EOSS
    assert original == {"category": "SHIRTS", **EOSS}


def test_no_filter_and_nothing_configured_are_different_conditions():
    """None means no filter active. [] means the filter IS active but the
    settings screen has no row for it, which must read as zeros, never as
    the unfiltered total. That one distinction is the safety contract."""
    assert build_sale_period_where(None) == ("", {})
    assert build_sale_period_where([])[0] == "FALSE"


def test_the_window_condition_is_a_semi_join_not_a_join():
    """Structural guard: a JOIN would fan out and double-count a sale
    inside two overlapping windows, and no DISTINCT undoes that in a SUM."""
    sql, _ = build_sale_period_where([(1, date(2026, 6, 15), date(2026, 6, 30))])

    assert "EXISTS" in sql
    assert "JOIN brand_sale_period" not in sql


# --------------------------------------------------------------------------
# Query behaviour
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_filter_narrows_to_the_configured_window_exactly(killer, seed_calendar):
    """Both boundary days are inside; the days either side are not."""
    _sale(killer, date(2026, 6, 14), "1000.00")
    _sale(killer, date(2026, 6, 15), "2000.00")
    _sale(killer, date(2026, 6, 30), "3000.00")
    _sale(killer, date(2026, 7, 1), "4000.00")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], dict(EOSS))

    assert result["total"]["net_value"] == Decimal("5000.00")


@pytest.mark.django_db
def test_a_selection_with_no_configured_window_shows_zeros_not_the_unfiltered_total(
    killer, seed_calendar
):
    """The single most important test in this file. If the filter were
    dropped instead, this would return every rupee the brand has ever
    taken, labelled as one season's sale period."""
    _sale(killer, date(2026, 6, 20), "9999.00")
    refresh_all()

    result = queries.dashboard_summary(
        [killer.brand_id], {"sale_season": "XX99", "sale_period": "EOSS"}
    )

    assert result["total"]["net_value"] == 0
    assert result["total"]["active_doors"] == 0
    assert result["total"]["gross_earning"] == Decimal("0")
    assert result["breakdown"] == []


@pytest.mark.django_db
def test_without_the_filter_the_numbers_are_unchanged(killer, seed_calendar):
    """Pins the materialized-view path against regression: a falsy or
    absent selection must behave exactly as it did before this feature."""
    _sale(killer, date(2026, 6, 20), "1000.00")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()

    baseline = queries.dashboard_summary([killer.brand_id], {})
    with_empty_keys = queries.dashboard_summary(
        [killer.brand_id], {"sale_season": None, "sale_period": ""}
    )

    assert with_empty_keys["total"] == baseline["total"]
    assert with_empty_keys["breakdown"] == baseline["breakdown"]


@pytest.mark.django_db
def test_windows_are_applied_per_brand_when_brands_are_combined(killer, pepe, seed_calendar):
    """The hardest bug this design avoids. The same season legitimately
    starts on different dates per brand, and the Dashboard's default view
    is every brand at once -- so a 17 June sale is inside Killer's window
    and outside Pepe's, and flattening the two to one min..max range would
    wrongly include both."""
    _sale(killer, date(2026, 6, 17), "1000.00", store_code="K1")
    _sale(pepe, date(2026, 6, 17), "5000.00", store_code="P1")
    _window(killer, "2026-06-15", "2026-06-30")
    _window(pepe, "2026-06-20", "2026-07-05")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id, pepe.brand_id], dict(EOSS))

    assert result["total"]["net_value"] == Decimal("1000.00")


@pytest.mark.django_db
def test_a_sale_inside_two_overlapping_windows_is_counted_once(killer, seed_calendar):
    """Overlapping windows for the same brand/season/period are legal (two
    EOSS waves), so the condition has to be set membership, not a join."""
    _sale(killer, date(2026, 6, 20), "1000.00")
    _window(killer, "2026-06-15", "2026-06-25")
    _window(killer, "2026-06-18", "2026-06-30")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], dict(EOSS))

    assert result["total"]["net_value"] == Decimal("1000.00")
    assert result["total"]["quantity"] == 1


@pytest.mark.django_db
def test_a_season_without_a_sale_period_covers_every_period_in_it(killer, seed_calendar):
    _sale(killer, date(2026, 4, 10), "1000.00")
    _sale(killer, date(2026, 6, 20), "2000.00")
    _sale(killer, date(2026, 9, 1), "4000.00")
    _window(killer, "2026-04-01", "2026-06-14", period="ATV")
    _window(killer, "2026-06-15", "2026-06-30", period="EOSS")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], {"sale_season": "SS26"})

    assert result["total"]["net_value"] == Decimal("3000.00")  # the September sale is outside


@pytest.mark.django_db
def test_the_window_and_the_financial_year_filter_intersect(killer, seed_calendar):
    _sale(killer, date(2026, 6, 20), "1000.00")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], {**EOSS, "financial_year": "26-27"})

    assert result["total"]["net_value"] == Decimal("1000.00")


@pytest.mark.django_db
def test_a_financial_year_that_cannot_contain_the_window_yields_zeros(killer, seed_calendar):
    """Contradictory filters AND to nothing. Empty is the right answer
    here, not an error and not the window ignored."""
    _sale(killer, date(2026, 6, 20), "1000.00")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], {**EOSS, "financial_year": "25-26"})

    assert result["total"]["net_value"] == 0
    assert result["total"]["discount_pct"] is None
    assert result["breakdown"] == []


@pytest.mark.django_db
def test_a_month_cut_in_half_by_the_window_still_reads_as_that_month(killer, seed_calendar):
    """A partial month is legitimate: the label is the month, the bar is
    that month's sales *within the window*."""
    _sale(killer, date(2026, 6, 1), "500.00")
    _sale(killer, date(2026, 6, 20), "1000.00")
    _sale(killer, date(2026, 7, 5), "2000.00")
    _window(killer, "2026-06-15", "2026-07-31")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], {**EOSS, "financial_year": "26-27"})

    assert [row["label"] for row in result["breakdown"]] == ["June", "July"]
    june = result["breakdown"][0]
    assert june["net_value"] == Decimal("1000.00")  # the 1 June sale is before the window


@pytest.mark.django_db
def test_the_category_filter_still_narrows_inside_a_window(killer, seed_calendar):
    """The ordinary column filters have to keep working on the fact path
    -- they go through build_where against different column aliases there."""
    _sale(killer, date(2026, 6, 20), "1000.00", category="SHIRTS")
    _sale(killer, date(2026, 6, 20), "4000.00", category="TROUSERS")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], {**EOSS, "category": "SHIRTS"})

    assert result["total"]["net_value"] == Decimal("1000.00")


@pytest.mark.django_db
def test_active_doors_counts_only_stores_selling_inside_the_window(killer, seed_calendar):
    _sale(killer, date(2026, 6, 20), "1000.00", store_code="IN")
    _sale(killer, date(2026, 7, 5), "1000.00", store_code="OUT")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], dict(EOSS))

    assert result["total"]["active_doors"] == 1


@pytest.mark.django_db
def test_active_doors_matches_the_view_path_when_the_window_covers_everything(
    killer, seed_calendar
):
    """Guards against the two paths drifting onto different notions of
    store identity -- the count must not move just because a filter was
    applied."""
    _sale(killer, date(2026, 6, 20), "1000.00", store_code="A")
    _sale(killer, date(2026, 6, 21), "1000.00", store_code="B")
    _window(killer, "2026-04-01", "2027-03-31")
    refresh_all()

    unfiltered = queries.dashboard_summary([killer.brand_id], {})
    filtered = queries.dashboard_summary([killer.brand_id], dict(EOSS))

    assert filtered["total"]["active_doors"] == unfiltered["total"]["active_doors"] == 2


@pytest.mark.django_db
def test_gross_earning_respects_the_window(killer, seed_calendar):
    _sale(killer, date(2026, 6, 20), "1000.00")
    _sale(killer, date(2026, 7, 5), "9000.00")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()

    result = queries.dashboard_summary([killer.brand_id], dict(EOSS))

    # Default 5% of the one in-window sale, not of both.
    assert result["total"]["gross_earning"] == Decimal("50.0000")


@pytest.mark.django_db
def test_the_weekly_breakdown_is_narrowed_by_the_window(killer, seed_calendar):
    """Week granularity is reached with a year and month pinned; the
    window narrows it further rather than being ignored there."""
    _sale(killer, date(2026, 6, 2), "500.00")
    _sale(killer, date(2026, 6, 20), "1000.00")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()

    result = queries.dashboard_summary(
        [killer.brand_id], {**EOSS, "financial_year": "26-27", "month": 6}
    )

    assert result["granularity"] == "week"
    assert result["total"]["net_value"] == Decimal("1000.00")


# --------------------------------------------------------------------------
# The API surface
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_endpoint_rejects_a_sale_period_with_no_season(killer, seed_calendar, data_inserter_user):
    """ "EOSS" names a different window every season, so a period with
    nothing to anchor it is a UI bug. Rejected rather than ignored --
    ignoring it would show unfiltered totals under an EOSS label."""
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)

    response = client.get("/api/analytics/dashboard/", {"sale_period": "EOSS"})

    assert response.status_code == 400


@pytest.mark.django_db
def test_endpoint_accepts_a_season_on_its_own(killer, seed_calendar, data_inserter_user):
    """The cascade's natural intermediate state -- real data, not an error."""
    _sale(killer, date(2026, 6, 20), "1000.00")
    _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)

    response = client.get(
        "/api/analytics/dashboard/", {"brand_code": "KILLER", "sale_season": "SS26"}
    )

    assert response.status_code == 200
    assert Decimal(str(response.data["total"]["net_value"])) == Decimal("1000.00")


@pytest.mark.django_db
def test_two_sale_period_selections_do_not_share_a_cache_entry(
    killer, seed_calendar, data_inserter_user
):
    """Proves the selection reaches the cache key. If it were popped before
    hashing, the second request would serve the first's numbers."""
    _sale(killer, date(2026, 6, 20), "1000.00")
    _sale(killer, date(2026, 8, 10), "7000.00")
    _window(killer, "2026-06-15", "2026-06-30", period="EOSS")
    _window(killer, "2026-08-01", "2026-08-31", period="FRESH")
    refresh_all()
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)
    params = {"brand_code": "KILLER", "sale_season": "SS26"}

    eoss = client.get("/api/analytics/dashboard/", {**params, "sale_period": "EOSS"})
    fresh = client.get("/api/analytics/dashboard/", {**params, "sale_period": "FRESH"})

    assert Decimal(str(eoss.data["total"]["net_value"])) == Decimal("1000.00")
    assert Decimal(str(fresh.data["total"]["net_value"])) == Decimal("7000.00")


@pytest.mark.django_db
def test_editing_a_window_busts_the_dashboard_cache(killer, seed_calendar, data_inserter_user):
    _sale(killer, date(2026, 6, 20), "1000.00")
    _sale(killer, date(2026, 7, 10), "4000.00")
    window = _window(killer, "2026-06-15", "2026-06-30")
    refresh_all()
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)
    params = {"brand_code": "KILLER", **EOSS}

    first = client.get("/api/analytics/dashboard/", params)
    client.patch(
        f"/api/masterdata/sale-periods/{window.sale_period_id}/",
        {"end_date": "2026-07-31"},
        format="json",
    )
    after = client.get("/api/analytics/dashboard/", params)

    assert Decimal(str(first.data["total"]["net_value"])) == Decimal("1000.00")
    assert after.data["cache_hit"] is False
    assert Decimal(str(after.data["total"]["net_value"])) == Decimal("5000.00")


@pytest.mark.django_db
def test_filter_options_offer_configured_seasons_and_cascade_their_periods(
    killer, seed_calendar, data_inserter_user
):
    _window(killer, "2025-01-01", "2025-06-30", season="SS25", period="ATV")
    _window(killer, "2025-10-01", "2025-12-31", season="AW25", period="EOSS")
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)

    everything = client.get("/api/analytics/dashboard/filter-options/", {"brand_code": "KILLER"})
    narrowed = client.get(
        "/api/analytics/dashboard/filter-options/",
        {"brand_code": "KILLER", "sale_season": "AW25"},
    )

    # Chronological, not alphabetical -- AW25 sorts first lexically but
    # runs second.
    assert everything.data["sale_seasons"] == ["SS25", "AW25"]
    assert everything.data["sale_periods"] == ["ATV", "EOSS"]
    assert narrowed.data["sale_periods"] == ["EOSS"]


@pytest.mark.django_db
def test_another_page_ignores_a_stray_sale_period_param(killer, seed_calendar, data_inserter_user):
    """Navigating away from the Dashboard with the params still in the URL
    must not 500 on the fail-loud guard in build_where."""
    _sale(killer, date(2026, 6, 20), "1000.00")
    refresh_all()
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)

    response = client.get("/api/analytics/stores/", {"brand_code": "KILLER", "sale_season": "SS26"})

    assert response.status_code == 200
