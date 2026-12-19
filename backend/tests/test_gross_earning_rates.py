from datetime import date
from decimal import Decimal

import pytest

from apps.masterdata.gross_earning_rates import apply_period_change, plan_period_change
from apps.masterdata.models import BrandGrossEarningRate, DimBrand


@pytest.fixture
def brand(db):
    return DimBrand.objects.create(brand_code="KILLER", brand_name="Killer")


def _rate(brand, start, end, pct):
    return BrandGrossEarningRate.objects.create(
        brand=brand, start_date=start, end_date=end, percentage=Decimal(pct)
    )


@pytest.mark.django_db
def test_no_existing_periods_is_a_pure_create(brand):
    plan = plan_period_change(brand, date(2026, 1, 1), date(2026, 12, 31), Decimal("5.00"))

    assert plan.primary == {
        "rate_id": None,
        "start_date": date(2026, 1, 1),
        "end_date": date(2026, 12, 31),
        "percentage": Decimal("5.00"),
        "basis": "MRP",
    }
    assert plan.updates == []
    assert plan.creates == []
    assert plan.deletes == []


@pytest.mark.django_db
def test_adjacent_non_overlapping_period_is_untouched(brand):
    existing = _rate(brand, date(2025, 1, 1), date(2025, 12, 31), "6.00")

    plan = plan_period_change(brand, date(2026, 1, 1), date(2026, 12, 31), Decimal("5.00"))

    assert plan.updates == []
    assert plan.creates == []
    assert plan.deletes == []
    # Untouched in the DB too.
    existing.refresh_from_db()
    assert existing.end_date == date(2025, 12, 31)


@pytest.mark.django_db
def test_new_period_tail_overlap_truncates_existing_end(brand):
    """The exact scenario from the client's own example: existing 1 Jan
    23 - 30 Aug 26 @ 6%, new 1 Jan 26 - 30 Aug 26 @ 5% -- existing must
    end up truncated to 1 Jan 23 - 31 Dec 25, still @ 6%."""
    existing = _rate(brand, date(2023, 1, 1), date(2026, 8, 30), "6.00")

    plan = plan_period_change(brand, date(2026, 1, 1), date(2026, 8, 30), Decimal("5.00"))

    assert len(plan.updates) == 1
    update = plan.updates[0]
    assert update["rate_id"] == existing.rate_id
    assert update["new_start_date"] == date(2023, 1, 1)
    assert update["new_end_date"] == date(2025, 12, 31)
    assert update["percentage"] == Decimal("6.00")
    assert plan.creates == []
    assert plan.deletes == []


@pytest.mark.django_db
def test_new_period_head_overlap_truncates_existing_start(brand):
    """New period overlaps the START of an existing one: existing starts
    within the new period's range and extends past its end."""
    existing = _rate(brand, date(2026, 6, 1), date(2027, 6, 30), "6.00")

    plan = plan_period_change(brand, date(2026, 1, 1), date(2026, 12, 31), Decimal("5.00"))

    assert len(plan.updates) == 1
    update = plan.updates[0]
    assert update["rate_id"] == existing.rate_id
    assert update["new_start_date"] == date(2027, 1, 1)
    assert update["new_end_date"] == date(2027, 6, 30)
    assert plan.creates == []
    assert plan.deletes == []


@pytest.mark.django_db
def test_new_period_entirely_inside_existing_splits_it_in_two(brand):
    existing = _rate(brand, date(2025, 1, 1), date(2027, 12, 31), "6.00")

    plan = plan_period_change(brand, date(2026, 3, 1), date(2026, 6, 30), Decimal("5.00"))

    assert len(plan.updates) == 1
    assert plan.updates[0] == {
        "rate_id": existing.rate_id,
        "percentage": Decimal("6.00"),
        "basis": "MRP",
        "old_start_date": date(2025, 1, 1),
        "old_end_date": date(2027, 12, 31),
        "new_start_date": date(2025, 1, 1),
        "new_end_date": date(2026, 2, 28),
    }
    assert len(plan.creates) == 1
    assert plan.creates[0] == {
        "start_date": date(2026, 7, 1),
        "end_date": date(2027, 12, 31),
        "percentage": Decimal("6.00"),
        "basis": "MRP",
    }
    assert plan.deletes == []


@pytest.mark.django_db
def test_new_period_fully_covering_existing_deletes_it(brand):
    existing = _rate(brand, date(2026, 3, 1), date(2026, 6, 30), "6.00")

    plan = plan_period_change(brand, date(2025, 1, 1), date(2027, 12, 31), Decimal("5.00"))

    assert plan.updates == []
    assert plan.creates == []
    assert len(plan.deletes) == 1
    assert plan.deletes[0]["rate_id"] == existing.rate_id


@pytest.mark.django_db
def test_open_ended_existing_period_split_by_a_bounded_new_one(brand):
    """Existing is open-ended (in effect indefinitely); a bounded new
    period lands in the middle of it -- existing truncates to end just
    before the new period, and a fresh open-ended period picks back up
    right after it."""
    _rate(brand, date(2024, 1, 1), None, "6.00")

    plan = plan_period_change(brand, date(2026, 3, 1), date(2026, 5, 31), Decimal("5.00"))

    assert len(plan.updates) == 1
    assert plan.updates[0]["new_start_date"] == date(2024, 1, 1)
    assert plan.updates[0]["new_end_date"] == date(2026, 2, 28)
    assert len(plan.creates) == 1
    assert plan.creates[0] == {
        "start_date": date(2026, 6, 1),
        "end_date": None,
        "percentage": Decimal("6.00"),
        "basis": "MRP",
    }


@pytest.mark.django_db
def test_open_ended_new_period_can_only_truncate_existing_never_create_an_after_part(brand):
    """An open-ended new period consumes everything from its start
    onward forever, so an existing period it overlaps can only ever lose
    its tail -- there is no "after" the new period to preserve."""
    _rate(brand, date(2020, 1, 1), date(2030, 12, 31), "6.00")

    plan = plan_period_change(brand, date(2024, 1, 1), None, Decimal("5.00"))

    assert len(plan.updates) == 1
    assert plan.updates[0]["new_end_date"] == date(2023, 12, 31)
    assert plan.creates == []
    assert plan.deletes == []


@pytest.mark.django_db
def test_open_ended_new_period_starting_before_existing_deletes_it(brand):
    existing = _rate(brand, date(2024, 1, 1), date(2024, 12, 31), "6.00")

    plan = plan_period_change(brand, date(2023, 6, 1), None, Decimal("5.00"))

    assert plan.updates == []
    assert plan.creates == []
    assert len(plan.deletes) == 1
    assert plan.deletes[0]["rate_id"] == existing.rate_id


@pytest.mark.django_db
def test_editing_a_period_excludes_itself_from_overlap_detection(brand):
    period = _rate(brand, date(2026, 1, 1), date(2026, 6, 30), "5.00")

    # Widening this same period's own end date must not treat itself as
    # an overlapping "other" period.
    plan = plan_period_change(
        brand, date(2026, 1, 1), date(2026, 12, 31), Decimal("7.00"), rate_id=period.rate_id
    )

    assert plan.primary["rate_id"] == period.rate_id
    assert plan.updates == []
    assert plan.creates == []
    assert plan.deletes == []


@pytest.mark.django_db
def test_editing_a_period_still_resolves_overlaps_against_other_periods(brand):
    period_a = _rate(brand, date(2026, 1, 1), date(2026, 6, 30), "5.00")
    period_b = _rate(brand, date(2027, 1, 1), date(2027, 12, 31), "8.00")

    # Extending period_a's end date to overlap period_b's start.
    plan = plan_period_change(
        brand, date(2026, 1, 1), date(2027, 6, 30), Decimal("5.00"), rate_id=period_a.rate_id
    )

    assert plan.primary["rate_id"] == period_a.rate_id
    assert len(plan.updates) == 1
    assert plan.updates[0]["rate_id"] == period_b.rate_id
    assert plan.updates[0]["new_start_date"] == date(2027, 7, 1)


@pytest.mark.django_db
def test_new_period_overlaps_several_existing_periods_at_once(brand):
    early = _rate(brand, date(2024, 1, 1), date(2024, 12, 31), "4.00")
    late = _rate(brand, date(2026, 6, 1), date(2026, 12, 31), "8.00")

    plan = plan_period_change(brand, date(2024, 6, 1), date(2026, 8, 31), Decimal("5.00"))

    assert len(plan.updates) == 2
    by_id = {u["rate_id"]: u for u in plan.updates}
    assert by_id[early.rate_id]["new_end_date"] == date(2024, 5, 31)
    assert by_id[late.rate_id]["new_start_date"] == date(2026, 9, 1)


@pytest.mark.django_db
def test_apply_actually_writes_the_client_example_to_the_database(brand):
    _rate(brand, date(2023, 1, 1), date(2026, 8, 30), "6.00")

    apply_period_change(brand, date(2026, 1, 1), date(2026, 8, 30), Decimal("5.00"))

    periods = list(BrandGrossEarningRate.objects.filter(brand=brand).order_by("start_date"))
    assert len(periods) == 2
    assert periods[0].start_date == date(2023, 1, 1)
    assert periods[0].end_date == date(2025, 12, 31)
    assert periods[0].percentage == Decimal("6.00")
    assert periods[1].start_date == date(2026, 1, 1)
    assert periods[1].end_date == date(2026, 8, 30)
    assert periods[1].percentage == Decimal("5.00")


@pytest.mark.django_db
def test_apply_writes_a_split_as_an_update_plus_a_new_row(brand):
    _rate(brand, date(2025, 1, 1), date(2027, 12, 31), "6.00")

    apply_period_change(brand, date(2026, 3, 1), date(2026, 6, 30), Decimal("5.00"))

    periods = list(BrandGrossEarningRate.objects.filter(brand=brand).order_by("start_date"))
    assert len(periods) == 3
    assert (periods[0].start_date, periods[0].end_date, periods[0].percentage) == (
        date(2025, 1, 1),
        date(2026, 2, 28),
        Decimal("6.00"),
    )
    assert (periods[1].start_date, periods[1].end_date, periods[1].percentage) == (
        date(2026, 3, 1),
        date(2026, 6, 30),
        Decimal("5.00"),
    )
    assert (periods[2].start_date, periods[2].end_date, periods[2].percentage) == (
        date(2026, 7, 1),
        date(2027, 12, 31),
        Decimal("6.00"),
    )
