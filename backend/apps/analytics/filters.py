"""Composable filter engine driven by attribute_registry (plan.md Day 8): a
new filterable attribute becomes a registry row + an entry here, never a
rewrite of the query functions in queries.py.

MV_COLUMNS declares which canonical attributes each materialized view can
actually filter on -- not every attribute applies to every MV by design.
A filter for an attribute the target MV doesn't support is silently
dropped rather than erroring, since asking "top categories" to also
filter by store is a perfectly normal, supported combination, while
asking a coarser-grained view to filter by something outside its grain
is simply outside what that view can answer -- the caller already chose
which MV/endpoint to query, so this isn't a request to reject, it's a
no-op for that one filter.

`brand` is deliberately not listed here: it's always required and resolved
to brand_id before reaching the filter engine (apps.analytics.views), never
optional like the rest of these.

color/size are now supported too (mv_color_perf/mv_size_perf, migration
0005), and fit as of migration 0006 -- article_code remains deliberately
unsupported for the same cardinality reasons migration 0002 originally
gave for all four. gender was added to mv_color_perf/mv_size_perf/
mv_fit_perf in migration 0007 (client feedback); mv_category_perf and
dashboard_category_perf already had it from the start.
"""

from datetime import date

MV_COLUMNS = {
    "mv_store_perf": {
        "store": "store_code",
        "city": "city",
        "zone": "zone",
        "financial_year": "financial_year",
        "month": "month_no",
        "season": "season_code",
        "discount_range": "discount_bucket",
    },
    "mv_category_perf": {
        "store": "store_code",
        "category": "category",
        "sub_category": "sub_category",
        "gender": "gender",
        "financial_year": "financial_year",
        "month": "month_no",
        "season": "season_code",
        "discount_range": "discount_bucket",
    },
    # Same table as mv_category_perf, but for the Dashboard's own queries
    # only (queries._dashboard_yearly_breakdown/_dashboard_monthly_
    # breakdown) -- store filters by store_name here, not store_code.
    # store_code is only unique *within* a brand (each brand assigns its
    # own), while the Dashboard can show every active brand combined
    # (client feedback), so the same physical store shows up once per
    # brand under a different code; store_name is what the client
    # actually confirmed is stable/unique per store within a brand and
    # shared across brands for the same real-world location. Every other
    # page (Stores/Categories/Trends) is always scoped to one brand, where
    # store_name and store_code are already 1:1 -- this split only matters
    # for the one view that can span brands.
    "dashboard_category_perf": {
        "store": "store_name",
        "category": "category",
        "sub_category": "sub_category",
        "gender": "gender",
        "financial_year": "financial_year",
        "month": "month_no",
        "season": "season_code",
        "discount_range": "discount_bucket",
    },
    # Purpose-built for the Color/Size pages (migration 0005) -- brand-
    # optional/all-combined from day one, so store filters by name here
    # too, same reasoning as dashboard_category_perf. category is a
    # regular filter (not the view's own grouping dimension), letting the
    # Color/Size pages narrow to one category the same way brand narrows
    # from "all brands" (client feedback).
    # gender added in migration 0007 (client feedback) -- genuinely sparse
    # in real data (only Pepe supplies it), same situation Kraus is
    # already in for sub_category/fit.
    "mv_color_perf": {
        "store": "store_name",
        "category": "category",
        "color": "color",
        "gender": "gender",
        "financial_year": "financial_year",
        "month": "month_no",
    },
    "mv_size_perf": {
        "store": "store_name",
        "category": "category",
        "size": "size",
        "gender": "gender",
        "financial_year": "financial_year",
        "month": "month_no",
    },
    # Purpose-built for the Fit page (migration 0006) -- same reasoning as
    # mv_color_perf/mv_size_perf above.
    "mv_fit_perf": {
        "store": "store_name",
        "category": "category",
        "fit": "fit",
        "gender": "gender",
        "financial_year": "financial_year",
        "month": "month_no",
    },
    # Not a materialized view -- the one deliberate exception (see
    # queries._dashboard_weekly_breakdown's docstring). financial_year/month
    # aren't listed here because that query pins those via dim_calendar
    # directly rather than through this generic filter engine; this entry
    # only covers the filters that can still narrow a single brand-month
    # further (category/sub_category/color/size/fit/store), joined in from
    # dim_product/dim_store. store filters by name for the same reason as
    # dashboard_category_perf above.
    "fact_sales": {
        "store": "st.store_name",
        "category": "p.category",
        "sub_category": "p.sub_category",
        "gender": "p.gender",
        "color": "p.color",
        "size": "p.size",
        "fit": "p.fit",
    },
}


# Filter keys the generic engine deliberately cannot serve: they map to
# no column on any view, because they select a *date range* out of
# masterdata.BrandSalePeriod rather than matching a value.
#
# build_where raises on them instead of dropping them. The asymmetry with
# every other unsupported key is the whole point: dropping `category` on
# mv_store_perf means "this view can't answer that, and the caller
# already knew" -- a no-op. Dropping `sale_period` would mean "the number
# you are about to render is the unfiltered total under a sale-period
# label", which is a wrong answer presented as a right one.
SALE_PERIOD_FILTER_KEYS = ("sale_season", "sale_period")


def pop_sale_period(filters: dict) -> tuple[dict, dict]:
    """Splits a filters dict into (column filters, sale-period selection).

    Never mutates the caller's dict: the original is what
    cache._cache_key hashed, and it has to keep both keys or every
    sale-period selection would collide on one cache entry and serve
    another selection's numbers.
    """
    source = filters or {}
    remaining = {k: v for k, v in source.items() if k not in SALE_PERIOD_FILTER_KEYS}
    selection = {k: source[k] for k in SALE_PERIOD_FILTER_KEYS if source.get(k)}
    return remaining, selection


# The Dashboard's universal date range (client feedback, 5 Dec): a
# date_from..date_to on the sale date, always set, defaulting to the
# financial year so far. Like a sale period it is a date window, which no
# materialized view can express (they stop at month grain), so it travels
# the same road: popped here, turned into per-brand windows, and applied
# to fact_sales through build_sale_period_where.
DATE_RANGE_FILTER_KEYS = ("date_from", "date_to")


def pop_date_range(filters: dict) -> tuple[dict, tuple]:
    """Splits off (date_from, date_to), either of which may be None.
    Never mutates the caller's dict, for the same cache-key reason as
    pop_sale_period."""
    source = filters or {}
    remaining = {k: v for k, v in source.items() if k not in DATE_RANGE_FILTER_KEYS}
    return remaining, (source.get("date_from"), source.get("date_to"))


def clip_to_date_range(
    brand_ids: list[int], ranges: list | None, date_from: date | None, date_to: date | None
) -> list | None:
    """Intersects the sale-period windows (None when no sale period is
    selected) with the date range, keeping the per-brand shape
    build_sale_period_where expects.

    No date range: ranges unchanged. A date range alone: one window per
    brand. Both: each sale-period window clipped to the range, and any
    window left empty dropped -- so EOSS picked over a range it does not
    touch reads as zeros, through the same [] -> FALSE contract.
    """
    if date_from is None and date_to is None:
        return ranges
    low, high = date_from or date.min, date_to or date.max
    if ranges is None:
        return [(brand_id, low, high) for brand_id in brand_ids]
    clipped = [(b, max(start, low), min(end, high)) for b, start, end in ranges]
    return [window for window in clipped if window[1] <= window[2]]


def range_period(date_from: date | None, date_to: date | None) -> tuple[str | None, int | None]:
    """The financial year, and the month, that a date range lies wholly
    inside -- (None, None) when it spans financial years, (fy, None) when
    it spans months of one year.

    Drives a breakdown's granularity when no Year or Month was picked
    explicitly: the Dashboard's range defaults to the financial year so
    far, which should chart by month, not as one bar for the whole year.
    """
    from apps.ingestion.partitioning import fy_label, fy_start_year

    if date_from is None or date_to is None:
        return None, None
    if fy_start_year(date_from) != fy_start_year(date_to):
        return None, None
    fy = fy_label(fy_start_year(date_from))
    if (date_from.year, date_from.month) == (date_to.year, date_to.month):
        return fy, date_from.month
    return fy, None


def build_sale_period_where(ranges: list | None, alias: str = "f") -> tuple[str, dict]:
    """ranges: [(brand_id, start_date, end_date), ...] from
    masterdata.sale_periods.sale_period_ranges, or None when no
    sale-period filter is active.

    A semi-join (EXISTS), never a JOIN: a sale inside two overlapping
    configured windows must be counted exactly once, and EXISTS
    guarantees that structurally rather than by convention -- no DISTINCT
    can undo a double-count inside a SUM.

    None  -> "" (no filter active).
    []    -> "FALSE" (filter active, nothing configured): a selection the
             settings screen has no row for shows zeros, never the
             unfiltered total. That one distinction is the whole safety
             contract.
    """
    if ranges is None:
        return "", {}
    if not ranges:
        return "FALSE", {}
    starts = [r[1] for r in ranges]
    ends = [r[2] for r in ranges]
    sql = f"""EXISTS (
            SELECT 1
            FROM unnest(
                %(sp_brand_ids)s::bigint[],
                %(sp_starts)s::date[],
                %(sp_ends)s::date[]
            ) AS sp(brand_id, start_date, end_date)
            WHERE sp.brand_id = {alias}.brand_id
              AND {alias}.sale_date >= sp.start_date
              AND {alias}.sale_date <= sp.end_date
        )
        AND {alias}.sale_date BETWEEN %(sp_min_start)s AND %(sp_max_end)s"""
    # That last line is redundant by construction -- it's the min/max of
    # the same windows -- and exists only so the planner sees a plain
    # range predicate on the partition key. fact_sales is LIST-partitioned
    # by brand_id then RANGE-partitioned by sale_date, with primary key
    # (brand_id, sale_date, sale_id), so it prunes to one or two leaf
    # partitions per brand and becomes an index range scan inside them.
    # It cannot change the result set.
    return sql, {
        "sp_brand_ids": [r[0] for r in ranges],
        "sp_starts": starts,
        "sp_ends": ends,
        "sp_min_start": min(starts),
        "sp_max_end": max(ends),
    }


def build_where(mv_name: str, filters: dict) -> tuple[str, dict]:
    """filters: canonical_name -> scalar value, or a list for an IN-style
    match (e.g. store multi-select). Returns (sql_fragment, params); the
    fragment is "" (safe to concatenate) if no filters applied."""
    columns = MV_COLUMNS.get(mv_name, {})
    clauses = []
    params = {}
    for canonical_name, value in (filters or {}).items():
        if value in (None, "", []):
            continue
        if canonical_name in SALE_PERIOD_FILTER_KEYS:
            raise ValueError(
                f"{canonical_name!r} is not a column filter -- it selects a date range from "
                f"brand_sale_period and must be removed with filters.pop_sale_period() before "
                f"build_where(). Dropping it silently would return the unfiltered total under "
                f"a sale-period label."
            )
        if canonical_name in DATE_RANGE_FILTER_KEYS:
            raise ValueError(
                f"{canonical_name!r} is not a column filter -- it is a date window and must be "
                f"removed with filters.pop_date_range() before build_where(). Dropping it "
                f"silently would show every date under a label naming one range."
            )
        column = columns.get(canonical_name)
        if not column:
            continue
        param_name = f"filter_{canonical_name}"
        if isinstance(value, (list, tuple, set)):
            clauses.append(f"{column} = ANY(%({param_name})s)")
            params[param_name] = list(value)
        else:
            clauses.append(f"{column} = %({param_name})s")
            params[param_name] = value
    return " AND ".join(clauses), params
