from datetime import date
from decimal import Decimal

import pytest

from apps.analytics import queries
from apps.ingestion.models import FactSales
from apps.ingestion.partitioning import ensure_partition_for_date
from apps.masterdata.models import (
    BrandGrossEarningRate,
    DimBrand,
    DimCalendar,
    DimProduct,
    DimStore,
)


@pytest.fixture
def killer(db):
    return DimBrand.objects.create(brand_code="KILLER", brand_name="Killer")


def _sale(brand, sale_date, mrp_value, category="SHIRTS", store_code="S1", net_value=None):
    """mrp_value is the amount gross earning is computed on. net_value
    defaults to 25% below it -- deliberately different, so every test in
    this file would fail if gross earning slipped back to a net-sales basis
    (which is how it was first built, and what the client caught)."""
    mrp = Decimal(mrp_value)
    net = Decimal(net_value) if net_value is not None else (mrp * Decimal("0.75"))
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
        quantity=1,
        unit_mrp=mrp,
        mrp_value=mrp,
        net_value=net,
        discount_value=mrp - net,
    )


@pytest.mark.django_db
def test_gross_earning_falls_back_to_the_default_rate_with_no_configured_period(
    killer, seed_calendar
):
    _sale(killer, date(2026, 4, 10), "1000.00")
    _sale(killer, date(2026, 4, 20), "2000.00")

    result = queries.gross_earning([killer.brand_id])

    assert result == Decimal("150.00")  # (1000 + 2000) * 5% default


@pytest.mark.django_db
def test_gross_earning_is_computed_on_mrp_value_not_net_sales(killer, seed_calendar):
    """The client's own check, 25 Nov 2026: MRP sales of 5,71,57,363 at a
    5.5% setup rate should give 31,43,654.97. It was coming out lower
    because it was being computed on net sales, which drops the whole
    discount out of the base. Same arithmetic, smaller numbers."""
    BrandGrossEarningRate.objects.create(
        brand=killer, start_date=date(2026, 1, 1), end_date=None, percentage=Decimal("5.50")
    )
    _sale(killer, date(2026, 4, 10), "4000.00", net_value="3000.00")

    result = queries.gross_earning([killer.brand_id])

    assert result == Decimal("220.00")  # 4000 MRP * 5.5%
    assert result != Decimal("165.00")  # what net sales (3000) would have given


@pytest.mark.django_db
def test_gross_earning_uses_the_one_configured_rate_when_it_covers_the_whole_range(
    killer, seed_calendar
):
    BrandGrossEarningRate.objects.create(
        brand=killer, start_date=date(2026, 1, 1), end_date=None, percentage=Decimal("10.00")
    )
    _sale(killer, date(2026, 4, 10), "1000.00")
    _sale(killer, date(2026, 4, 20), "2000.00")

    result = queries.gross_earning([killer.brand_id])

    assert result == Decimal("300.00")  # (1000 + 2000) * 10%


@pytest.mark.django_db
def test_gross_earning_is_period_aware_across_a_rate_change_mid_range(killer, seed_calendar):
    """The actual point of this feature (client feedback): a rate change
    partway through the selected range must apply to each side of that
    change separately, not one flat rate for the whole total. If this
    were naively flattened to the latest rate (20%), the total would
    wrongly come out to 600.00 instead of 500.00."""
    BrandGrossEarningRate.objects.create(
        brand=killer,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 4, 15),
        percentage=Decimal("10.00"),
    )
    BrandGrossEarningRate.objects.create(
        brand=killer, start_date=date(2026, 4, 16), end_date=None, percentage=Decimal("20.00")
    )
    _sale(killer, date(2026, 4, 10), "1000.00")  # under the 10% period -> 100.00
    _sale(killer, date(2026, 4, 20), "2000.00")  # under the 20% period -> 400.00

    result = queries.gross_earning([killer.brand_id])

    assert result == Decimal("500.00")


@pytest.mark.django_db
def test_gross_earning_respects_the_category_filter(killer, seed_calendar):
    _sale(killer, date(2026, 4, 10), "1000.00", category="SHIRTS")
    _sale(killer, date(2026, 4, 20), "2000.00", category="JEANS")

    shirts_only = queries.gross_earning([killer.brand_id], {"category": "SHIRTS"})

    assert shirts_only == Decimal("50.00")  # 1000 * 5% default, JEANS row excluded


@pytest.mark.django_db
def test_gross_earning_respects_the_financial_year_filter(killer, seed_calendar):
    _sale(killer, date(2025, 4, 10), "1000.00")  # FY 25-26
    _sale(killer, date(2026, 4, 20), "2000.00")  # FY 26-27

    fy_25_26_only = queries.gross_earning([killer.brand_id], {"financial_year": "25-26"})

    assert fy_25_26_only == Decimal("50.00")  # 1000 * 5% default, FY 26-27 row excluded


@pytest.mark.django_db
def test_gross_earning_is_zero_for_a_brand_with_no_sales(killer, seed_calendar):
    result = queries.gross_earning([killer.brand_id])

    assert result == Decimal("0")


@pytest.mark.django_db
def test_dashboard_summary_includes_gross_earning_in_the_total(killer, seed_calendar):
    _sale(killer, date(2026, 4, 10), "1000.00")

    result = queries.dashboard_summary([killer.brand_id])

    assert result["total"]["gross_earning"] == Decimal("50.00")
