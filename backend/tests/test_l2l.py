from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.analytics import queries
from apps.analytics.materialized_views import refresh_all
from apps.ingestion.loader import load_batch
from apps.ingestion.models import UploadBatch
from apps.ingestion.pipeline import run_pipeline
from apps.masterdata.models import BrandUploadConfig, DimBrand
from tests.ingestion_fixtures import KILLER_GOOD_ROWS, killer_workbook


@pytest.fixture
def killer_brand_and_config(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    brand = DimBrand.objects.get(brand_code="KILLER")
    return brand, BrandUploadConfig.objects.get(document_type="tertiary_sales", brand=brand)


@pytest.fixture
def two_years_of_data(killer_brand_and_config, data_inserter_user):
    """Deliberately sparse and uneven across two financial years, so the
    fixed April..March axis and its zero-filling both get exercised:

    FY 23-24: April (qty 4, net 1000), July (qty 2, net 500)
    FY 24-25: April (qty 6, net 3000)  -- no July at all
    """
    brand, config = killer_brand_and_config
    rows = [
        _row(1, date(2023, 4, 5), qty=4, net=1000, mrp=2000),
        _row(2, date(2023, 7, 10), qty=2, net=500, mrp=1000),
        _row(3, date(2024, 4, 20), qty=6, net=3000, mrp=4000),
    ]
    batch = UploadBatch.objects.create(
        brand=brand,
        config=config,
        uploaded_by=data_inserter_user,
        file_name="l2l.xlsx",
        object_key="uploads/killer/menswear/l2l.xlsx",
    )
    result = run_pipeline(brand, config, killer_workbook(rows), "l2l.xlsx")
    assert result.ok, result.errors
    load_batch(batch, result.rows)
    refresh_all()
    return brand


def _row(invoice_no, sale_date, qty, net, mrp, store_code="ESIS170", store_name=None):
    return {
        **KILLER_GOOD_ROWS[0],
        "BILL NO \nINVOICE NO": invoice_no,
        "NEW DATE": sale_date,
        "STORE CODE": store_code,
        **({"NAME": store_name} if store_name else {}),
        "QTY \nSALE": qty,
        "NET \nSALE \nVALUE": net,
        "MRP \nSALE \nVALUE": mrp,
        "DISCOUNT \nVALUE": mrp - net,
    }


@pytest.mark.django_db
def test_l2l_axis_is_always_all_twelve_fiscal_months(two_years_of_data):
    """The x-axis is fixed April..March regardless of what data exists --
    comparing April year-on-year only lines up if every series shares the
    same twelve slots."""
    result = queries.l2l_comparison([two_years_of_data.brand_id], ["23-24"])

    assert result["months"] == [
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
        "January",
        "February",
        "March",
    ]
    assert len(result["series"][0]["breakdown"]) == 12


@pytest.mark.django_db
def test_l2l_returns_one_series_per_selected_year_in_chronological_order(two_years_of_data):
    result = queries.l2l_comparison([two_years_of_data.brand_id], ["24-25", "23-24"])

    assert [s["financial_year"] for s in result["series"]] == ["23-24", "24-25"]


@pytest.mark.django_db
def test_l2l_aligns_the_same_month_across_years_and_zero_fills_gaps(two_years_of_data):
    """April exists in both years, July only in 23-24 -- July must still
    be present (as zero) in 24-25 so the bars stay aligned."""
    result = queries.l2l_comparison([two_years_of_data.brand_id], ["23-24", "24-25"])
    by_year = {
        s["financial_year"]: {r["label"]: r for r in s["breakdown"]} for s in result["series"]
    }

    assert by_year["23-24"]["April"]["quantity"] == 4
    assert by_year["24-25"]["April"]["quantity"] == 6

    assert by_year["23-24"]["July"]["quantity"] == 2
    assert by_year["24-25"]["July"]["quantity"] == 0
    assert by_year["24-25"]["July"]["net_value"] == 0
    assert by_year["24-25"]["July"]["discount_pct"] is None

    # A month neither year has data for is still charted, as zero.
    assert by_year["23-24"]["December"]["quantity"] == 0
    assert by_year["24-25"]["December"]["quantity"] == 0


@pytest.mark.django_db
def test_l2l_computes_discount_pct_per_month_per_year(two_years_of_data):
    """Same blended formula every other chart uses: 1 - net/mrp."""
    result = queries.l2l_comparison([two_years_of_data.brand_id], ["23-24", "24-25"])
    by_year = {
        s["financial_year"]: {r["label"]: r for r in s["breakdown"]} for s in result["series"]
    }

    assert by_year["23-24"]["April"]["discount_pct"] == Decimal("50.00")  # 1 - 1000/2000
    assert by_year["24-25"]["April"]["discount_pct"] == Decimal("25.00")  # 1 - 3000/4000


@pytest.mark.django_db
def test_l2l_selecting_no_years_charts_nothing_rather_than_everything(two_years_of_data):
    """The year selection drives the series, so an empty selection is an
    empty chart -- never silently "all years combined"."""
    result = queries.l2l_comparison([two_years_of_data.brand_id], [])

    assert result["series"] == []
    assert len(result["months"]) == 12


@pytest.mark.django_db
def test_l2l_excludes_years_that_were_not_selected(two_years_of_data):
    result = queries.l2l_comparison([two_years_of_data.brand_id], ["24-25"])

    assert [s["financial_year"] for s in result["series"]] == ["24-25"]
    april = next(r for r in result["series"][0]["breakdown"] if r["label"] == "April")
    assert april["quantity"] == 6  # 24-25's April only, not 23-24's 4


@pytest.mark.django_db
def test_l2l_respects_the_store_filter(killer_brand_and_config, data_inserter_user):
    """The retailer dropdown narrows the comparison to one store."""
    brand, config = killer_brand_and_config
    rows = [
        _row(
            1, date(2023, 4, 5), qty=4, net=1000, mrp=2000, store_code="S1", store_name="STORE ONE"
        ),
        _row(
            2, date(2023, 4, 6), qty=9, net=9000, mrp=9000, store_code="S2", store_name="STORE TWO"
        ),
    ]
    batch = UploadBatch.objects.create(
        brand=brand,
        config=config,
        uploaded_by=data_inserter_user,
        file_name="l2l_stores.xlsx",
        object_key="uploads/killer/menswear/l2l_stores.xlsx",
    )
    result = run_pipeline(brand, config, killer_workbook(rows), "l2l_stores.xlsx")
    assert result.ok, result.errors
    load_batch(batch, result.rows)
    refresh_all()

    one_store = queries.l2l_comparison([brand.brand_id], ["23-24"], {"store": "STORE ONE"})
    april = next(r for r in one_store["series"][0]["breakdown"] if r["label"] == "April")

    assert april["quantity"] == 4  # STORE TWO's 9 excluded


@pytest.mark.django_db
def test_l2l_endpoint_returns_the_comparison(two_years_of_data, data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)

    response = client.get(
        "/api/analytics/l2l/", {"brand_code": "KILLER", "financial_years": "23-24,24-25"}
    )

    assert response.status_code == 200
    assert [s["financial_year"] for s in response.data["series"]] == ["23-24", "24-25"]
    assert len(response.data["months"]) == 12
    assert response.data["brand_code"] == "KILLER"


@pytest.mark.django_db
def test_l2l_endpoint_ignores_a_singular_financial_year_filter(
    two_years_of_data, data_inserter_user
):
    """A stray singular financial_year param must not narrow a multi-year
    comparison down to one year."""
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)

    response = client.get(
        "/api/analytics/l2l/",
        {"brand_code": "KILLER", "financial_years": "23-24,24-25", "financial_year": "23-24"},
    )

    assert [s["financial_year"] for s in response.data["series"]] == ["23-24", "24-25"]


@pytest.mark.django_db
def test_unauthenticated_cannot_read_l2l():
    response = APIClient().get("/api/analytics/l2l/", {"financial_years": "23-24"})

    assert response.status_code == 401


@pytest.mark.django_db
def test_l2l_flags_which_months_actually_have_data(two_years_of_data):
    """Zero-filling keeps the bars aligned, but it also makes "no sales
    recorded" look identical to "sales netted to zero". has_data keeps
    them apart -- without it a partial year's not-yet-happened months get
    fitted as real zeros and drag its trend line down into negative
    quantities, which is what this flag exists to prevent.

    23-24 here has April and July only, so those two are the only months
    flagged; 24-25 has April alone.
    """
    result = queries.l2l_comparison([two_years_of_data.brand_id], ["23-24", "24-25"])
    flagged = {
        s["financial_year"]: [r["label"] for r in s["breakdown"] if r["has_data"]]
        for s in result["series"]
    }

    assert flagged["23-24"] == ["April", "July"]
    assert flagged["24-25"] == ["April"]

    # The zero-filled months still carry zeros, so the chart is unchanged.
    by_month = {r["label"]: r for r in result["series"][1]["breakdown"]}
    assert by_month["July"]["has_data"] is False
    assert by_month["July"]["quantity"] == 0


# --------------------------------------------------------------------------
# Category and Fit filters (client feedback, 5 Dec)
# --------------------------------------------------------------------------


def _product_row(invoice_no, ean, category, fit, qty):
    return {
        **_row(invoice_no, date(2024, 4, 5), qty=qty, net=100 * qty, mrp=200 * qty),
        "NEW EAN CODE": ean,
        "MAIN\nCATEGORY": category,
        "FIT": fit,
    }


@pytest.fixture
def jeans_and_shirts(killer_brand_and_config, data_inserter_user):
    """FY 24-25, April: jeans in two fits, shirts in one, and one jeans
    line with no fit at all -- the line mv_fit_perf leaves out."""
    brand, config = killer_brand_and_config
    rows = [
        _product_row(1, 8905646000011, "JEANS", "SLIM FIT", 3),
        _product_row(2, 8905646000028, "JEANS", "STRAIGHT FIT", 5),
        _product_row(3, 8905646000035, "SHIRTS", "SLIM FIT", 7),
        _product_row(4, 8905646000042, "JEANS", None, 11),
    ]
    batch = UploadBatch.objects.create(
        brand=brand,
        config=config,
        uploaded_by=data_inserter_user,
        file_name="fits.xlsx",
        object_key="uploads/killer/menswear/fits.xlsx",
    )
    result = run_pipeline(brand, config, killer_workbook(rows), "fits.xlsx")
    assert result.ok, result.errors
    load_batch(batch, result.rows)
    refresh_all()
    return brand


def _april_quantity(brand, filters):
    series = queries.l2l_comparison([brand.brand_id], ["24-25"], filters)["series"][0]
    return series["breakdown"][0]["quantity"]


@pytest.mark.django_db
def test_l2l_category_filter(jeans_and_shirts):
    assert _april_quantity(jeans_and_shirts, {"category": "JEANS"}) == 19
    assert _april_quantity(jeans_and_shirts, {"category": "SHIRTS"}) == 7


@pytest.mark.django_db
def test_l2l_fit_filter_alone_and_within_a_category(jeans_and_shirts):
    assert _april_quantity(jeans_and_shirts, {"fit": "SLIM FIT"}) == 10
    assert _april_quantity(jeans_and_shirts, {"category": "JEANS", "fit": "SLIM FIT"}) == 3


@pytest.mark.django_db
def test_l2l_without_a_fit_still_counts_lines_that_have_none(jeans_and_shirts):
    """The fit view drops fit-less lines, so it must only be used when a
    fit is picked -- otherwise the unfiltered total silently shrinks."""
    assert _april_quantity(jeans_and_shirts, {}) == 26
    assert _april_quantity(jeans_and_shirts, {"category": "JEANS"}) == 19


@pytest.mark.django_db
def test_fit_options_cascade_from_category(jeans_and_shirts, data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)

    every = client.get("/api/analytics/dashboard/filter-options/", {"brand_code": "KILLER"})
    shirts = client.get(
        "/api/analytics/dashboard/filter-options/", {"brand_code": "KILLER", "category": "SHIRTS"}
    )

    assert every.data["fits"] == ["SLIM FIT", "STRAIGHT FIT"]
    assert shirts.data["fits"] == ["SLIM FIT"]


@pytest.mark.django_db
def test_l2l_endpoint_takes_category_and_fit(jeans_and_shirts, data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)

    response = client.get(
        "/api/analytics/l2l/",
        {
            "brand_code": "KILLER",
            "financial_years": "24-25",
            "category": "JEANS",
            "fit": "SLIM FIT",
        },
    )

    assert response.data["series"][0]["breakdown"][0]["quantity"] == 3
