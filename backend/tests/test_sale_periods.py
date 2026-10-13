"""The BrandSalePeriod model, its database constraints, and resolving a
selection to date windows.

The constraints are tested at the database level deliberately: this table
is written from the admin and from data migrations as well as the API, and
Django's `choices` is validation-layer only -- it creates no constraint.
"""

from datetime import date
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, transaction

from apps.masterdata.models import BrandSalePeriod, DimBrand
from apps.masterdata.sale_periods import (
    configured_sale_periods,
    configured_seasons,
    sale_period_ranges,
)


@pytest.fixture
def brands(db):
    call_command("seed_brands", stdout=StringIO())
    return {
        "killer": DimBrand.objects.get(brand_code="KILLER"),
        "pepe": DimBrand.objects.get(brand_code="PEPE"),
    }


def _window(brand, season="SS26", period="EOSS", start="2026-06-15", end="2026-06-30"):
    return BrandSalePeriod.objects.create(
        brand=brand,
        season_label=season,
        sale_period=period,
        start_date=date.fromisoformat(start),
        end_date=date.fromisoformat(end),
    )


@pytest.mark.django_db
def test_rejects_an_end_date_before_its_start(brands):
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            _window(brands["killer"], start="2026-06-30", end="2026-06-15")


@pytest.mark.django_db
@pytest.mark.parametrize("label", ["SS2", "SS260", ""])
def test_rejects_a_season_label_that_is_not_four_characters(brands, label):
    """The client's rule: "will always be 4 chars long". Enforced in the
    database so an admin or data-migration write can't bypass it.

    DatabaseError rather than IntegrityError because the two directions
    are caught by two different mechanisms: too long trips the
    varchar(4) column type (DataError), too short trips the
    CheckConstraint (IntegrityError). Both are the database refusing the
    row, which is what this test is about.
    """
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            _window(brands["killer"], season=label)


@pytest.mark.django_db
def test_rejects_an_unknown_sale_period_at_the_database_level(brands):
    """`choices` is validation-layer only -- Django creates no constraint
    for it, so the CheckConstraint has to carry this."""
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            _window(brands["killer"], period="OFFER")


@pytest.mark.django_db
def test_two_windows_for_the_same_brand_season_and_sale_period_are_allowed(brands):
    """Two EOSS waves inside one season is a real retail pattern -- the
    filter reads them as a union, not a conflict. This is the deliberate
    divergence from BrandGrossEarningRate, where overlap is forbidden
    because one date must resolve to exactly one rate."""
    _window(brands["killer"], start="2026-06-15", end="2026-06-30")
    _window(brands["killer"], start="2026-12-01", end="2026-12-24")

    assert BrandSalePeriod.objects.filter(brand=brands["killer"]).count() == 2


@pytest.mark.django_db
def test_two_different_sale_periods_may_overlap_in_time(brands):
    """ATV and EOSS both covering 20 June is two answers to two different
    questions, not an ambiguity to resolve."""
    _window(brands["killer"], period="ATV", start="2026-06-01", end="2026-06-25")
    _window(brands["killer"], period="EOSS", start="2026-06-20", end="2026-07-10")

    assert BrandSalePeriod.objects.filter(brand=brands["killer"]).count() == 2


@pytest.mark.django_db
def test_the_same_window_cannot_be_saved_twice_by_accident(brands):
    """The one uniqueness rule -- a double-submit guard, nothing more."""
    _window(brands["killer"])
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            _window(brands["killer"])


@pytest.mark.django_db
def test_ranges_are_never_unioned_across_brands(brands):
    """The same season and period legitimately start on different dates
    per brand, and the Dashboard's default view is every brand combined.
    Flattening to one min..max range would sweep Pepe's sales into
    Killer's window."""
    _window(brands["killer"], start="2026-06-15", end="2026-06-30")
    _window(brands["pepe"], start="2026-06-20", end="2026-07-05")

    ranges = sale_period_ranges(
        [brands["killer"].brand_id, brands["pepe"].brand_id],
        {"sale_season": "SS26", "sale_period": "EOSS"},
    )

    assert sorted(ranges) == sorted(
        [
            (brands["killer"].brand_id, date(2026, 6, 15), date(2026, 6, 30)),
            (brands["pepe"].brand_id, date(2026, 6, 20), date(2026, 7, 5)),
        ]
    )


@pytest.mark.django_db
def test_a_season_without_a_sale_period_means_the_whole_season(brands):
    """The cascade's natural intermediate state -- it should show real
    data rather than an error."""
    _window(brands["killer"], period="ATV", start="2026-04-01", end="2026-06-14")
    _window(brands["killer"], period="EOSS", start="2026-06-15", end="2026-06-30")

    ranges = sale_period_ranges([brands["killer"].brand_id], {"sale_season": "SS26"})

    assert len(ranges) == 2


@pytest.mark.django_db
def test_ranges_are_empty_for_a_selection_nothing_is_configured_for(brands):
    """Callers must turn this into a match-nothing condition, never a
    skipped filter -- see filters.build_sale_period_where."""
    _window(brands["killer"])

    assert sale_period_ranges([brands["killer"].brand_id], {"sale_season": "XX99"}) == []


@pytest.mark.django_db
def test_seasons_are_listed_chronologically_not_alphabetically(brands):
    """ "AW25" sorts before "SS26" lexically but runs after it."""
    _window(brands["killer"], season="SS25", start="2025-01-01", end="2025-06-30")
    _window(brands["killer"], season="AW25", start="2025-10-01", end="2025-12-31")

    assert configured_seasons([brands["killer"].brand_id]) == ["SS25", "AW25"]


@pytest.mark.django_db
def test_sale_periods_cascade_from_the_selected_season(brands):
    _window(brands["killer"], season="SS26", period="EOSS")
    _window(brands["killer"], season="AW26", period="ATV", start="2026-10-01", end="2026-11-30")

    assert configured_sale_periods([brands["killer"].brand_id]) == ["ATV", "EOSS"]
    assert configured_sale_periods([brands["killer"].brand_id], "SS26") == ["EOSS"]


@pytest.mark.django_db
def test_seasons_are_scoped_to_the_selected_brand(brands):
    _window(brands["killer"], season="SS26")
    _window(brands["pepe"], season="AW26", start="2026-10-01", end="2026-11-30")

    assert configured_seasons([brands["killer"].brand_id]) == ["SS26"]
    assert configured_seasons([brands["pepe"].brand_id]) == ["AW26"]
