"""Resolving a Dashboard sale-period selection to the configured date
windows.

Sibling of gross_earning_rates.py, but deliberately much smaller: sale
periods are allowed to overlap, so there is no plan/preview/apply
machinery here -- just the lookup the analytics layer needs.
"""

from datetime import date

from django.db.models import Min

from .models import BrandSalePeriod


def sale_period_ranges(brand_ids: list[int], selection: dict) -> list[tuple[int, date, date]]:
    """Resolves a {"sale_season": ..., "sale_period": ...} selection to the
    configured windows, one (brand_id, start_date, end_date) triple per
    window.

    Never unioned across brands: the same season and sale period
    legitimately start on different dates for different brands, and the
    Dashboard's default view is every active brand combined. Flattening
    them to a single min..max range would sweep Pepe's sales into
    Killer's EOSS window.

    Resolved once here rather than joined in SQL for two reasons: the
    same ranges feed several statements in one dashboard_summary() call,
    and a JOIN against brand_sale_period would double-count any sale
    falling inside two overlapping windows -- a bug no DISTINCT can undo
    inside a SUM.

    sale_period is optional: a season on its own means the whole season,
    the union of every period configured for it. That's the cascade's
    natural intermediate state and should show real data, not an error.

    Returns [] for a selection nothing is configured for. Callers must
    turn that into a match-nothing condition, never a skipped filter --
    see apps.analytics.filters.build_sale_period_where.
    """
    season = (selection or {}).get("sale_season")
    if not season:
        return []
    periods = BrandSalePeriod.objects.filter(brand_id__in=brand_ids, season_label=season)
    if selection.get("sale_period"):
        periods = periods.filter(sale_period=selection["sale_period"])
    return list(periods.values_list("brand_id", "start_date", "end_date"))


def configured_seasons(brand_ids: list[int]) -> list[str]:
    """Season labels configured for these brands, chronologically.

    Ordered by earliest configured start date, not alphabetically:
    "AW25" sorts before "SS26" lexically but runs after it. Same
    data-driven approach _trend already uses to order seasons.
    """
    rows = (
        BrandSalePeriod.objects.filter(brand_id__in=brand_ids)
        .values("season_label")
        .annotate(first_start=Min("start_date"))
        .order_by("first_start")
    )
    return [row["season_label"] for row in rows]


def configured_sale_periods(brand_ids: list[int], season_label: str | None = None) -> list[str]:
    """Sale periods configured for these brands, narrowed to one season
    when given (the Dashboard's Season > Sale Period cascade)."""
    periods = BrandSalePeriod.objects.filter(brand_id__in=brand_ids)
    if season_label:
        periods = periods.filter(season_label=season_label)
    return sorted(set(periods.values_list("sale_period", flat=True)))
