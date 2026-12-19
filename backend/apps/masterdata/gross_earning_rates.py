"""Overlap resolution for BrandGrossEarningRate: submitting a period that
overlaps existing one(s) for the same brand truncates/splits/deletes
them rather than being rejected or silently coexisting -- the newly
submitted period always wins over whatever date range it covers.
Planning (pure, no DB writes) is shared by the preview endpoint (shown
to the user for confirmation before anything changes) and the endpoint
that actually applies it -- both recompute a fresh plan against current
data rather than trusting a client-supplied one, so a race between
preview and confirm can't apply a stale plan.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction

from .models import BrandGrossEarningRate, GrossEarningBasis

# A sentinel for comparison purposes only, never stored -- lets an
# open-ended (end_date=None) period compare correctly against a bounded
# one without a separate branch for "one side is open-ended" everywhere.
_FAR_FUTURE = date(9999, 12, 31)


def _effective_end(end_date: date | None) -> date:
    return end_date or _FAR_FUTURE


@dataclass
class GrossEarningRatePlan:
    """The exact set of changes submitting one period would cause.
    `primary` is the period actually being submitted (rate_id is None
    for a brand-new period, or the id being edited); everything else is
    a side effect on *other* periods this one overlaps."""

    primary: dict
    updates: list[dict] = field(default_factory=list)
    creates: list[dict] = field(default_factory=list)
    deletes: list[dict] = field(default_factory=list)


def plan_period_change(
    brand,
    start_date: date,
    end_date: date | None,
    percentage: Decimal,
    rate_id: int | None = None,
    basis: str = GrossEarningBasis.MRP,
) -> GrossEarningRatePlan:
    """rate_id is the period being edited (excluded from overlap
    detection against itself), or None for a brand-new period."""
    new_end_eff = _effective_end(end_date)
    existing = BrandGrossEarningRate.objects.filter(brand=brand).order_by("start_date")
    if rate_id is not None:
        existing = existing.exclude(rate_id=rate_id)

    plan = GrossEarningRatePlan(
        primary={
            "rate_id": rate_id,
            "start_date": start_date,
            "end_date": end_date,
            "percentage": percentage,
            "basis": basis,
        }
    )

    for period in existing:
        existing_end_eff = _effective_end(period.end_date)
        overlaps = period.start_date <= new_end_eff and existing_end_eff >= start_date
        if not overlaps:
            continue

        has_before = period.start_date < start_date
        # A new open-ended period (end_date is None) consumes everything
        # from its start onward forever, so nothing can extend past it.
        has_after = end_date is not None and existing_end_eff > new_end_eff

        if has_before:
            plan.updates.append(
                {
                    "rate_id": period.rate_id,
                    "percentage": period.percentage,
                    "basis": period.basis,
                    "old_start_date": period.start_date,
                    "old_end_date": period.end_date,
                    "new_start_date": period.start_date,
                    "new_end_date": start_date - timedelta(days=1),
                }
            )
        if has_after:
            after_start = end_date + timedelta(days=1)
            if has_before:
                # Split: the existing row keeps its before-part (the
                # update above); the after-part becomes a new row.
                plan.creates.append(
                    {
                        "start_date": after_start,
                        "end_date": period.end_date,
                        "percentage": period.percentage,
                        "basis": period.basis,
                    }
                )
            else:
                plan.updates.append(
                    {
                        "rate_id": period.rate_id,
                        "percentage": period.percentage,
                        "basis": period.basis,
                        "old_start_date": period.start_date,
                        "old_end_date": period.end_date,
                        "new_start_date": after_start,
                        "new_end_date": period.end_date,
                    }
                )
        if not has_before and not has_after:
            plan.deletes.append(
                {
                    "rate_id": period.rate_id,
                    "start_date": period.start_date,
                    "end_date": period.end_date,
                    "percentage": period.percentage,
                    "basis": period.basis,
                }
            )

    return plan


@transaction.atomic
def apply_period_change(
    brand,
    start_date: date,
    end_date: date | None,
    percentage: Decimal,
    rate_id: int | None = None,
    basis: str = GrossEarningBasis.MRP,
) -> GrossEarningRatePlan:
    """Recomputes the plan fresh (see module docstring) and applies it in
    one transaction. Returns the plan that was actually applied."""
    plan = plan_period_change(brand, start_date, end_date, percentage, rate_id=rate_id, basis=basis)

    if plan.primary["rate_id"] is None:
        BrandGrossEarningRate.objects.create(
            brand=brand,
            start_date=start_date,
            end_date=end_date,
            percentage=percentage,
            basis=basis,
        )
    else:
        BrandGrossEarningRate.objects.filter(rate_id=plan.primary["rate_id"]).update(
            start_date=start_date, end_date=end_date, percentage=percentage, basis=basis
        )

    for update in plan.updates:
        BrandGrossEarningRate.objects.filter(rate_id=update["rate_id"]).update(
            start_date=update["new_start_date"], end_date=update["new_end_date"]
        )
    for create in plan.creates:
        BrandGrossEarningRate.objects.create(
            brand=brand,
            start_date=create["start_date"],
            end_date=create["end_date"],
            percentage=create["percentage"],
            # The after-part of a split period keeps that period's basis.
            basis=create["basis"],
        )
    for delete in plan.deletes:
        BrandGrossEarningRate.objects.filter(rate_id=delete["rate_id"]).delete()

    return plan
