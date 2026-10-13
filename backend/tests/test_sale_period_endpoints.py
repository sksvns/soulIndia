"""HTTP layer for the sale-period settings endpoints.

Mirrors test_gross_earning_rate_endpoints.py, minus everything to do with
overlap resolution -- windows are allowed to overlap, so there is no
preview/change pair and saving one has no side effects on any other.
"""

from datetime import date
from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.masterdata.models import BrandSalePeriod, DimBrand

LIST_URL = "/api/masterdata/sale-periods/"


def _authed_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def killer_brand(db):
    call_command("seed_brands", stdout=StringIO())
    return DimBrand.objects.get(brand_code="KILLER")


def _payload(**overrides):
    return {
        "brand_code": "KILLER",
        "season_label": "SS26",
        "sale_period": "EOSS",
        "start_date": "2026-06-15",
        "end_date": "2026-06-30",
        **overrides,
    }


@pytest.mark.django_db
def test_create_endpoint_stores_a_window(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.post(LIST_URL, _payload(), format="json")

    assert response.status_code == 201
    stored = BrandSalePeriod.objects.get()
    assert stored.brand == killer_brand
    assert stored.season_label == "SS26"
    assert stored.sale_period == "EOSS"
    assert stored.start_date == date(2026, 6, 15)
    assert stored.end_date == date(2026, 6, 30)


@pytest.mark.django_db
def test_create_endpoint_strips_and_uppercases_the_season_label(killer_brand, data_inserter_user):
    """Equality matching against the Dashboard dropdown only works if
    what's stored is exactly what's offered."""
    client = _authed_client(data_inserter_user)

    response = client.post(LIST_URL, _payload(season_label=" ss26 "), format="json")

    assert response.status_code == 201
    assert BrandSalePeriod.objects.get().season_label == "SS26"


@pytest.mark.django_db
@pytest.mark.parametrize("label", ["SS2", "SS260"])
def test_create_endpoint_rejects_a_season_label_that_is_not_four_characters(
    killer_brand, data_inserter_user, label
):
    """A 400 from the serializer, not a 500 from the database constraint."""
    client = _authed_client(data_inserter_user)

    response = client.post(LIST_URL, _payload(season_label=label), format="json")

    assert response.status_code == 400
    assert BrandSalePeriod.objects.count() == 0


@pytest.mark.django_db
def test_create_endpoint_rejects_an_unknown_sale_period(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.post(LIST_URL, _payload(sale_period="OFFER"), format="json")

    assert response.status_code == 400


@pytest.mark.django_db
def test_create_endpoint_rejects_end_before_start(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.post(
        LIST_URL, _payload(start_date="2026-06-30", end_date="2026-06-15"), format="json"
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_create_endpoint_rejects_an_unknown_brand(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    response = client.post(LIST_URL, _payload(brand_code="NOPE"), format="json")

    assert response.status_code == 400


@pytest.mark.django_db
def test_list_endpoint_without_a_brand_code_returns_every_brands_windows(
    killer_brand, data_inserter_user
):
    """Same as the gross-earning list: the Setup page shows what's stored
    the moment it opens, before any brand is picked."""
    pepe = DimBrand.objects.get(brand_code="PEPE")
    BrandSalePeriod.objects.create(
        brand=killer_brand,
        season_label="SS26",
        sale_period="EOSS",
        start_date="2026-06-15",
        end_date="2026-06-30",
    )
    BrandSalePeriod.objects.create(
        brand=pepe,
        season_label="AW26",
        sale_period="ATV",
        start_date="2026-10-01",
        end_date="2026-11-30",
    )
    client = _authed_client(data_inserter_user)

    response = client.get(LIST_URL)

    assert response.status_code == 200
    assert {p["brand_code"] for p in response.data["periods"]} == {"KILLER", "PEPE"}


@pytest.mark.django_db
def test_list_endpoint_with_a_brand_code_returns_only_that_brand(killer_brand, data_inserter_user):
    pepe = DimBrand.objects.get(brand_code="PEPE")
    BrandSalePeriod.objects.create(
        brand=killer_brand,
        season_label="SS26",
        sale_period="EOSS",
        start_date="2026-06-15",
        end_date="2026-06-30",
    )
    BrandSalePeriod.objects.create(
        brand=pepe,
        season_label="AW26",
        sale_period="ATV",
        start_date="2026-10-01",
        end_date="2026-11-30",
    )
    client = _authed_client(data_inserter_user)

    response = client.get(LIST_URL, {"brand_code": "KILLER"})

    assert [p["brand_code"] for p in response.data["periods"]] == ["KILLER"]


@pytest.mark.django_db
def test_patch_endpoint_edits_the_dates(killer_brand, data_inserter_user):
    period = BrandSalePeriod.objects.create(
        brand=killer_brand,
        season_label="SS26",
        sale_period="EOSS",
        start_date="2026-06-15",
        end_date="2026-06-30",
    )
    client = _authed_client(data_inserter_user)

    response = client.patch(
        f"{LIST_URL}{period.sale_period_id}/", {"end_date": "2026-07-15"}, format="json"
    )

    assert response.status_code == 200
    period.refresh_from_db()
    assert period.end_date == date(2026, 7, 15)


@pytest.mark.django_db
def test_patch_endpoint_cannot_move_a_window_to_another_brand(killer_brand, data_inserter_user):
    """brand is write-once: moving a window would have to bust two
    brands' caches, and the row is cheap to delete and recreate. The
    field is ignored rather than rejected, so a client echoing the whole
    row back on a PATCH doesn't get a confusing error."""
    period = BrandSalePeriod.objects.create(
        brand=killer_brand,
        season_label="SS26",
        sale_period="EOSS",
        start_date="2026-06-15",
        end_date="2026-06-30",
    )
    client = _authed_client(data_inserter_user)

    response = client.patch(
        f"{LIST_URL}{period.sale_period_id}/", {"brand_code": "PEPE"}, format="json"
    )

    assert response.status_code == 200
    period.refresh_from_db()
    assert period.brand == killer_brand


@pytest.mark.django_db
def test_delete_endpoint_removes_a_window_and_leaves_its_siblings_alone(
    killer_brand, data_inserter_user
):
    """Documents the no-overlap-machinery decision: deleting one window
    has no side effects on any other, unlike a gross-earning period."""
    doomed = BrandSalePeriod.objects.create(
        brand=killer_brand,
        season_label="SS26",
        sale_period="EOSS",
        start_date="2026-06-15",
        end_date="2026-06-30",
    )
    survivor = BrandSalePeriod.objects.create(
        brand=killer_brand,
        season_label="SS26",
        sale_period="ATV",
        start_date="2026-06-20",
        end_date="2026-07-10",
    )
    client = _authed_client(data_inserter_user)

    response = client.delete(f"{LIST_URL}{doomed.sale_period_id}/")

    assert response.status_code == 204
    survivor.refresh_from_db()
    assert survivor.start_date == date(2026, 6, 20)
    assert survivor.end_date == date(2026, 7, 10)
    assert BrandSalePeriod.objects.count() == 1


@pytest.mark.django_db
def test_delete_endpoint_404s_for_an_unknown_id(killer_brand, data_inserter_user):
    client = _authed_client(data_inserter_user)

    assert client.delete(f"{LIST_URL}999999/").status_code == 404


@pytest.mark.django_db
def test_data_inserter_can_manage_sale_periods_same_as_super_admin(
    killer_brand, data_inserter_user, super_admin_user
):
    """Open to both roles, matching the gross-earning settings -- not
    gated behind Super Admin the way Delete Data is."""
    for user in (data_inserter_user, super_admin_user):
        BrandSalePeriod.objects.all().delete()
        response = _authed_client(user).post(LIST_URL, _payload(), format="json")
        assert response.status_code == 201


@pytest.mark.django_db
def test_unauthenticated_cannot_manage_sale_periods(killer_brand):
    client = APIClient()

    assert client.get(LIST_URL).status_code == 401
    assert client.post(LIST_URL, _payload(), format="json").status_code == 401
