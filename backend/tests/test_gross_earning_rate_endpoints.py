from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.masterdata.models import BrandGrossEarningRate, DimBrand


def _authed_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def killer_brand(db):
    call_command("seed_brands", stdout=StringIO())
    return DimBrand.objects.get(brand_code="KILLER")


@pytest.mark.django_db
def test_change_endpoint_creates_a_new_period(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.post(
        "/api/masterdata/gross-earning-rates/change/",
        {
            "brand_code": "KILLER",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "percentage": "5.00",
        },
        format="json",
    )

    assert response.status_code == 200, response.data
    assert response.data["primary"]["rate_id"] is None
    assert BrandGrossEarningRate.objects.filter(brand=killer_brand).count() == 1
    period = BrandGrossEarningRate.objects.get(brand=killer_brand)
    assert str(period.start_date) == "2026-01-01"
    assert str(period.percentage) == "5.00"


@pytest.mark.django_db
def test_change_endpoint_open_ended_period_has_null_end_date(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.post(
        "/api/masterdata/gross-earning-rates/change/",
        {"brand_code": "KILLER", "start_date": "2026-01-01", "percentage": "5.00"},
        format="json",
    )

    assert response.status_code == 200, response.data
    period = BrandGrossEarningRate.objects.get(brand=killer_brand)
    assert period.end_date is None


@pytest.mark.django_db
def test_preview_endpoint_does_not_write_anything(killer_brand, data_inserter_user):
    BrandGrossEarningRate.objects.create(
        brand=killer_brand, start_date="2023-01-01", end_date="2026-08-30", percentage="6.00"
    )
    client = _authed_client(data_inserter_user)

    response = client.post(
        "/api/masterdata/gross-earning-rates/preview/",
        {
            "brand_code": "KILLER",
            "start_date": "2026-01-01",
            "end_date": "2026-08-30",
            "percentage": "5.00",
        },
        format="json",
    )

    assert response.status_code == 200
    assert len(response.data["updates"]) == 1
    assert response.data["updates"][0]["new_end_date"] == "2025-12-31"
    # Nothing actually written -- still exactly the one original period.
    assert BrandGrossEarningRate.objects.filter(brand=killer_brand).count() == 1
    assert BrandGrossEarningRate.objects.get().end_date.isoformat() == "2026-08-30"


@pytest.mark.django_db
def test_change_endpoint_applies_the_client_example_end_to_end(killer_brand, data_inserter_user):
    BrandGrossEarningRate.objects.create(
        brand=killer_brand, start_date="2023-01-01", end_date="2026-08-30", percentage="6.00"
    )
    client = _authed_client(data_inserter_user)

    response = client.post(
        "/api/masterdata/gross-earning-rates/change/",
        {
            "brand_code": "KILLER",
            "start_date": "2026-01-01",
            "end_date": "2026-08-30",
            "percentage": "5.00",
        },
        format="json",
    )

    assert response.status_code == 200, response.data
    periods = list(BrandGrossEarningRate.objects.filter(brand=killer_brand).order_by("start_date"))
    assert len(periods) == 2
    assert periods[0].end_date.isoformat() == "2025-12-31"
    assert str(periods[0].percentage) == "6.00"
    assert periods[1].start_date.isoformat() == "2026-01-01"
    assert str(periods[1].percentage) == "5.00"


@pytest.mark.django_db
def test_change_endpoint_edits_an_existing_period_in_place(killer_brand, data_inserter_user):
    period = BrandGrossEarningRate.objects.create(
        brand=killer_brand, start_date="2026-01-01", end_date="2026-06-30", percentage="5.00"
    )
    client = _authed_client(data_inserter_user)

    response = client.post(
        "/api/masterdata/gross-earning-rates/change/",
        {
            "brand_code": "KILLER",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "percentage": "7.00",
            "rate_id": period.rate_id,
        },
        format="json",
    )

    assert response.status_code == 200, response.data
    assert BrandGrossEarningRate.objects.filter(brand=killer_brand).count() == 1
    period.refresh_from_db()
    assert period.end_date.isoformat() == "2026-12-31"
    assert str(period.percentage) == "7.00"


@pytest.mark.django_db
def test_change_endpoint_rejects_end_before_start(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.post(
        "/api/masterdata/gross-earning-rates/change/",
        {
            "brand_code": "KILLER",
            "start_date": "2026-06-01",
            "end_date": "2026-01-01",
            "percentage": "5.00",
        },
        format="json",
    )

    assert response.status_code == 400
    assert not BrandGrossEarningRate.objects.filter(brand=killer_brand).exists()


@pytest.mark.django_db
def test_change_endpoint_rejects_percentage_out_of_range(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.post(
        "/api/masterdata/gross-earning-rates/change/",
        {"brand_code": "KILLER", "start_date": "2026-01-01", "percentage": "150.00"},
        format="json",
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_list_endpoint_returns_periods_oldest_first(killer_brand, data_inserter_user):
    BrandGrossEarningRate.objects.create(
        brand=killer_brand, start_date="2027-01-01", end_date=None, percentage="7.00"
    )
    BrandGrossEarningRate.objects.create(
        brand=killer_brand, start_date="2026-01-01", end_date="2026-12-31", percentage="5.00"
    )
    client = _authed_client(data_inserter_user)

    response = client.get("/api/masterdata/gross-earning-rates/?brand_code=KILLER")

    assert response.status_code == 200
    dates = [p["start_date"] for p in response.data["periods"]]
    assert dates == ["2026-01-01", "2027-01-01"]


@pytest.mark.django_db
def test_list_endpoint_without_a_brand_code_returns_every_brands_periods(
    killer_brand, data_inserter_user
):
    """The Setup page shows what's stored the moment it opens, before any
    brand is picked (client feedback) -- so an omitted brand_code is
    every active brand, not a 400."""
    pepe = DimBrand.objects.get(brand_code="PEPE")
    BrandGrossEarningRate.objects.create(
        brand=killer_brand, start_date="2026-01-01", end_date=None, percentage="5.00"
    )
    BrandGrossEarningRate.objects.create(
        brand=pepe, start_date="2026-01-01", end_date=None, percentage="8.00"
    )
    client = _authed_client(data_inserter_user)

    response = client.get("/api/masterdata/gross-earning-rates/")

    assert response.status_code == 200
    assert {p["brand_code"] for p in response.data["periods"]} == {"KILLER", "PEPE"}


@pytest.mark.django_db
def test_list_endpoint_with_a_brand_code_still_returns_only_that_brand(
    killer_brand, data_inserter_user
):
    pepe = DimBrand.objects.get(brand_code="PEPE")
    BrandGrossEarningRate.objects.create(
        brand=killer_brand, start_date="2026-01-01", end_date=None, percentage="5.00"
    )
    BrandGrossEarningRate.objects.create(
        brand=pepe, start_date="2026-01-01", end_date=None, percentage="8.00"
    )
    client = _authed_client(data_inserter_user)

    response = client.get("/api/masterdata/gross-earning-rates/?brand_code=KILLER")

    assert [p["brand_code"] for p in response.data["periods"]] == ["KILLER"]


@pytest.mark.django_db
def test_delete_endpoint_removes_a_period_with_no_overlap_side_effects(
    killer_brand, data_inserter_user
):
    period = BrandGrossEarningRate.objects.create(
        brand=killer_brand, start_date="2026-01-01", end_date="2026-12-31", percentage="5.00"
    )
    client = _authed_client(data_inserter_user)

    response = client.delete(f"/api/masterdata/gross-earning-rates/{period.rate_id}/")

    assert response.status_code == 204
    assert not BrandGrossEarningRate.objects.filter(rate_id=period.rate_id).exists()


@pytest.mark.django_db
def test_delete_endpoint_404s_for_unknown_rate_id(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.delete("/api/masterdata/gross-earning-rates/999999/")

    assert response.status_code == 404


@pytest.mark.django_db
def test_data_inserter_can_manage_gross_earning_rates_same_as_super_admin(
    killer_brand, data_inserter_user
):
    """Explicitly open to both roles (client feedback) -- not gated
    behind a Super-Admin-only permission the way Delete Data is."""
    client = _authed_client(data_inserter_user)

    response = client.post(
        "/api/masterdata/gross-earning-rates/change/",
        {"brand_code": "KILLER", "start_date": "2026-01-01", "percentage": "5.00"},
        format="json",
    )

    assert response.status_code == 200


@pytest.mark.django_db
def test_unauthenticated_cannot_manage_gross_earning_rates(killer_brand):
    client = APIClient()

    response = client.get("/api/masterdata/gross-earning-rates/?brand_code=KILLER")

    assert response.status_code == 401
