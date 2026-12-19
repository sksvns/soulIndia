"""What a gross-earning % is applied to: MRP value or net sales, per period
(client, 20 Dec). Every sale below is MRP Rs 1,000, net Rs 600.
"""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.analytics import queries
from apps.masterdata.gross_earning_rates import apply_period_change, plan_period_change
from apps.masterdata.models import DEFAULT_GROSS_EARNING_PCT, BrandGrossEarningRate, DimBrand
from tests.test_sale_period_dashboard import _sale

D = date.fromisoformat


@pytest.fixture
def killer(db):
    return DimBrand.objects.create(brand_code="KILLER", brand_name="Killer")


def _period(brand, start, end, pct, basis):
    return BrandGrossEarningRate.objects.create(
        brand=brand,
        start_date=D(start),
        end_date=D(end) if end else None,
        percentage=Decimal(pct),
        basis=basis,
    )


@pytest.mark.django_db
def test_each_period_applies_its_own_basis(killer, seed_calendar):
    _period(killer, "2026-01-01", "2026-06-30", "5.00", "MRP")
    _period(killer, "2026-07-01", None, "10.00", "NSV")
    _sale(killer, D("2026-03-10"), "600")
    _sale(killer, D("2026-09-10"), "600")

    earning = queries.gross_earning([killer.brand_id])

    assert earning == Decimal("110.00")  # 1,000 x 5% + 600 x 10%


@pytest.mark.django_db
def test_a_day_no_period_covers_stays_on_mrp_at_the_default(killer, seed_calendar):
    _period(killer, "2026-07-01", None, "10.00", "NSV")
    _sale(killer, D("2026-03-10"), "600")

    earning = queries.gross_earning([killer.brand_id])

    assert earning == Decimal("1000") * DEFAULT_GROSS_EARNING_PCT / 100


@pytest.mark.django_db
def test_periods_default_to_mrp(killer):
    period = BrandGrossEarningRate.objects.create(
        brand=killer, start_date=D("2026-01-01"), percentage=Decimal("5.00")
    )

    assert period.basis == "MRP"


@pytest.mark.django_db
def test_a_split_period_keeps_its_basis_on_both_parts(killer):
    """A new MRP period inside an existing net-sales one: the before- and
    after-parts are still net sales."""
    _period(killer, "2025-01-01", "2027-12-31", "6.00", "NSV")

    plan = plan_period_change(
        killer, D("2026-03-01"), D("2026-06-30"), Decimal("5.00"), basis="MRP"
    )
    apply_period_change(killer, D("2026-03-01"), D("2026-06-30"), Decimal("5.00"), basis="MRP")

    assert plan.creates[0]["basis"] == "NSV"
    assert plan.updates[0]["basis"] == "NSV"
    assert list(
        BrandGrossEarningRate.objects.filter(brand=killer)
        .order_by("start_date")
        .values_list("start_date", "basis")
    ) == [(D("2025-01-01"), "NSV"), (D("2026-03-01"), "MRP"), (D("2026-07-01"), "NSV")]


@pytest.fixture
def api(data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)
    return client


@pytest.mark.django_db
def test_endpoints_carry_the_basis(killer, api):
    created = api.post(
        "/api/masterdata/gross-earning-rates/change/",
        {"brand_code": "KILLER", "start_date": "2026-01-01", "percentage": "5.00", "basis": "NSV"},
        format="json",
    )
    listed = api.get("/api/masterdata/gross-earning-rates/", {"brand_code": "KILLER"})

    assert created.status_code == 200, created.data
    assert listed.data["periods"][0]["basis"] == "NSV"


@pytest.mark.django_db
def test_an_unknown_basis_is_refused(killer, api):
    response = api.post(
        "/api/masterdata/gross-earning-rates/change/",
        {"brand_code": "KILLER", "start_date": "2026-01-01", "percentage": "5.00", "basis": "TSP"},
        format="json",
    )

    assert response.status_code == 400
