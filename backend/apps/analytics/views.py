from datetime import date

from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.masterdata.models import AttributeRegistry, DimBrand
from apps.masterdata.sale_periods import configured_sale_periods, configured_seasons

from . import cache, order_variance, queries, register_queries
from .queries import METRIC_COLUMNS, TREND_DIMENSIONS

# Query param name -> whether comma-separated values mean a multi-select
# (IN-style) filter. Names match attribute_registry.canonical_name exactly,
# so a new filterable attribute is "add a registry row + an MV_COLUMNS
# entry" (apps.analytics.filters), never a change here.
FILTER_PARAM_NAMES = [
    "financial_year",
    "month",
    "season",
    "store",
    "store_search",
    "city",
    "zone",
    "category",
    "sub_category",
    "gender",
    "discount_range",
]
MULTI_VALUE_PARAMS = {"store", "discount_range"}

BRAND_CODE_PARAM = OpenApiParameter(
    "brand_code", str, required=True, description="e.g. KILLER, PEPE"
)
# Dashboard and Stores only: brand is optional there (client feedback --
# both default to every active brand combined), unlike Categories/Trends,
# which still require exactly one.
OPTIONAL_BRAND_CODE_PARAM = OpenApiParameter(
    "brand_code",
    str,
    required=False,
    description="e.g. KILLER, PEPE; omitted means every active brand combined",
)
FILTER_PARAMS = [
    BRAND_CODE_PARAM,
    OpenApiParameter("financial_year", str, description="e.g. 23-24"),
    OpenApiParameter("month", int, description="1-12 (calendar month)"),
    OpenApiParameter("season", str, description="e.g. SS23, AW23"),
    OpenApiParameter("store", str, description="store_code; comma-separated for multi-select"),
    OpenApiParameter(
        "store_search",
        str,
        description="free-text substring match against store name or code (Stores page only)",
    ),
    OpenApiParameter("city", str),
    OpenApiParameter("zone", str),
    OpenApiParameter("category", str),
    OpenApiParameter("sub_category", str),
    OpenApiParameter("gender", str),
    OpenApiParameter(
        "discount_range", str, description="bucket label; comma-separated for multi-select"
    ),
]
OPTIONAL_BRAND_FILTER_PARAMS = [OPTIONAL_BRAND_CODE_PARAM, *FILTER_PARAMS[1:]]
ORDER_BY_PARAM = OpenApiParameter(
    "order_by",
    str,
    enum=["net", "mrp", "quantity", "discount_pct"],
    description="default: net",
)
PAGE_SIZES = {"10": 10, "20": 20, "50": 50, "100": 100, "200": 200, "all": None}
PAGE_PARAM = OpenApiParameter("page", int, description="1-indexed page number; default 1")
PAGE_SIZE_PARAM = OpenApiParameter(
    "page_size", str, enum=sorted(PAGE_SIZES), description="default: 10"
)
DIMENSION_PARAM = OpenApiParameter(
    "dimension",
    str,
    enum=sorted(TREND_DIMENSIONS),
    description="default: month",
)
METRIC_PARAM = OpenApiParameter(
    "metric", str, enum=sorted(METRIC_COLUMNS), description="default: net"
)


def _resolve_brand(request) -> DimBrand:
    brand_code = request.query_params.get("brand_code", "")
    return get_object_or_404(DimBrand, brand_code=brand_code.upper(), active=True)


def _resolve_optional_brand_ids(request) -> tuple[list[int], str | None]:
    """Dashboard and Stores: brand_code is optional, defaulting to every
    active brand combined (client feedback). Returns (brand_ids,
    brand_code) -- brand_code is None when no specific brand was
    requested, so the response can honestly report "no single brand"
    rather than an arbitrary one."""
    brand_code = request.query_params.get("brand_code", "")
    if not brand_code:
        brand_ids = list(DimBrand.objects.filter(active=True).values_list("brand_id", flat=True))
        return brand_ids, None
    brand = get_object_or_404(DimBrand, brand_code=brand_code.upper(), active=True)
    return [brand.brand_id], brand.brand_code


def _parse_pagination(request) -> tuple[int | None, int, int, Response | None]:
    """Returns (limit, offset, page, error_response). page_size is a
    fixed 10/20/50/100/200/all choice (client feedback), not an arbitrary
    integer -- limit=None for "all" skips LIMIT/OFFSET entirely rather
    than passing some large sentinel number through to SQL."""
    page_size_param = request.query_params.get("page_size", "10")
    if page_size_param not in PAGE_SIZES:
        return (
            None,
            None,
            None,
            Response(
                {"detail": f"page_size must be one of {sorted(PAGE_SIZES)}"},
                status=status.HTTP_400_BAD_REQUEST,
            ),
        )
    limit = PAGE_SIZES[page_size_param]
    try:
        page = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        return (
            None,
            None,
            None,
            Response({"detail": "page must be an integer"}, status=status.HTTP_400_BAD_REQUEST),
        )
    offset = (page - 1) * limit if limit is not None else 0
    return limit, offset, page, None


# Dashboard-only, and deliberately NOT in FILTER_PARAM_NAMES above.
# _parse_filters is shared by all fifteen analytics views; putting these
# there would hand them to Stores/Categories/etc., which have no
# date-range query path and whose build_where call would then raise. A
# stray param on another page is ignored instead, the same way a stray
# singular financial_year is ignored on /l2l/.
SALE_PERIOD_PARAM_NAMES = ["sale_season", "sale_period"]


def _parse_sale_period(request) -> tuple[dict, Response | None]:
    """The Dashboard's Season > Sale Period selection.

    A sale_period with no sale_season is rejected: "EOSS" names a
    different window every season, so a period with nothing to anchor it
    is a UI bug rather than a user intent, and silently ignoring it would
    show unfiltered totals under an EOSS label. A sale_season on its own
    IS allowed and means the whole season -- the union of every period
    configured for it, which is the cascade's natural intermediate state.
    """
    selection = {}
    for name in SALE_PERIOD_PARAM_NAMES:
        raw = request.query_params.get(name)
        if raw:
            selection[name] = raw.strip().upper()
    if selection.get("sale_period") and not selection.get("sale_season"):
        return {}, Response(
            {"detail": "sale_season is required when sale_period is given"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return selection, None


def _parse_filters(request) -> dict:
    filters = {}
    for name in FILTER_PARAM_NAMES:
        raw = request.query_params.get(name)
        if not raw:
            continue
        filters[name] = raw.split(",") if name in MULTI_VALUE_PARAMS and "," in raw else raw
    if "month" in filters:
        filters["month"] = int(filters["month"])
    return filters


def _force_refresh(request) -> bool:
    return request.query_params.get("refresh", "").lower() == "true"


DATE_RANGE_PARAMS = [
    OpenApiParameter("date_from", str, description="sale date, YYYY-MM-DD, inclusive"),
    OpenApiParameter("date_to", str, description="sale date, YYYY-MM-DD, inclusive"),
]

REFRESH_PARAM = OpenApiParameter(
    "refresh",
    bool,
    description="true bypasses the cache and recomputes from the database",
)


class FilterOptionsView(APIView):
    """Metadata for the frontend filter bar, read live from
    attribute_registry -- a new filterable attribute shows up here as soon
    as it's a registry row, no frontend/backend code change required for
    the frontend to *discover* it (whether it's wired into a given MV yet
    is a separate, independent question the filter engine handles
    gracefully either way)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[])
    def get(self, request):
        attributes = list(
            AttributeRegistry.objects.filter(active=True, is_filterable=True)
            .order_by("canonical_name")
            .values("canonical_name", "source", "is_dimension", "data_type")
        )
        return Response({"filters": attributes})


class DashboardSummaryView(APIView):
    """Total/MRP/Net sales + total discount, broken down at a granularity
    that adapts to the filter selection -- year by default, month once a
    single year is picked, week once that year is narrowed to a single
    month too (client feedback). brand_code is optional -- omitted means
    every active brand combined (client feedback: that's the dashboard's
    default view, with brand as a filter to narrow down from there, not a
    precondition)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, *DATE_RANGE_PARAMS, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        sale_period, error = _parse_sale_period(request)
        if error:
            return error
        date_range, error = _parse_date_range(request)
        if error:
            return error
        # Merged into the same dict rather than passed alongside, so the
        # selection reaches cache._cache_key -- two different sale periods
        # or date ranges must not share one cache entry.
        # queries.dashboard_summary pops them back out before anything
        # touches build_where.
        filters = {**filters, **sale_period, **date_range}
        if brand_code:
            # One specific brand -- the regular cache-aside path.
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "dashboard_summary",
                filters,
                lambda: queries.dashboard_summary(brand_ids, filters),
                force_refresh=_force_refresh(request),
            )
        else:
            # All brands combined: cheap enough (a handful of brands, the
            # same indexed view every other dashboard query already
            # hits) to always compute fresh, rather than adding a second
            # cache-invalidation path that no single brand's upload
            # would know on its own to bust.
            data = queries.dashboard_summary(brand_ids, filters)
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


class DashboardFilterOptionsView(APIView):
    """Distinct financial years/categories/sub_categories/stores actually
    present in the relevant data (one brand, or every active brand
    combined when brand_code is omitted), for populating the Dashboard's
    own filter dropdowns (a simplified 6-field set -- brand/year/month/
    category/sub_category/store -- per client feedback, separate from the
    full filter bar the other analytics pages still use).

    sale_seasons/sale_periods are the exception to "only values with data
    behind them": they come from the brand_sale_period config table, not
    from the sales data, and that is deliberate. An admin who configures
    a window for a season still to come should see it offered and get
    zeros, rather than find the option missing and conclude the setting
    did not save. Passing sale_season narrows sale_periods to that
    season (the Dashboard's Season > Sale Period cascade)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OPTIONAL_BRAND_CODE_PARAM])
    def get(self, request):
        brand_ids, _ = _resolve_optional_brand_ids(request)
        season = request.query_params.get("sale_season") or None
        return Response(
            {
                **queries.dashboard_filter_options(brand_ids),
                # Narrowed by category when one is passed: L2L's Fit
                # dropdown cascades from its Category dropdown.
                "fits": queries.fit_names(brand_ids, request.query_params.get("category") or None),
                "sale_seasons": configured_seasons(brand_ids),
                "sale_periods": configured_sale_periods(
                    brand_ids, season.strip().upper() if season else None
                ),
            }
        )


class StorePerfView(APIView):
    """Every store matching the filters, ranked by net/mrp/quantity/
    discount_pct, paged server-side (client feedback: page size is a
    10/20/50/100/200/all choice, default 10 -- sorting always applies to
    the complete result before paging, never just whichever page is
    currently loaded). brand_code is optional -- omitted means every
    active brand combined, same convention as the Dashboard."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            *OPTIONAL_BRAND_FILTER_PARAMS,
            ORDER_BY_PARAM,
            PAGE_PARAM,
            PAGE_SIZE_PARAM,
            REFRESH_PARAM,
        ]
    )
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        order_by = request.query_params.get("order_by", "net")
        limit, offset, page, error = _parse_pagination(request)
        if error:
            return error
        page_size_param = request.query_params.get("page_size", "10")

        cache_filters = {
            **filters,
            "order_by": order_by,
            "page": page,
            "page_size": page_size_param,
        }

        def compute():
            return queries.store_perf(brand_ids, filters, order_by, limit, offset)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "store_perf",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        rows, total_count = data

        return Response(
            {
                "results": rows,
                "total_count": total_count,
                "page": page,
                "page_size": page_size_param,
                "brand_code": brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


class StoreFilterOptionsView(APIView):
    """Distinct financial years actually present (one brand, or every
    active brand combined when brand_code is omitted), for the Stores
    page's own simplified filter bar (client feedback)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OPTIONAL_BRAND_CODE_PARAM])
    def get(self, request):
        brand_ids, _ = _resolve_optional_brand_ids(request)
        return Response(queries.store_filter_options(brand_ids))


class CategoryPerfView(APIView):
    """Every category matching the filters, ranked by net/mrp/quantity/
    discount_pct (client feedback: no longer capped at a top-10 -- every
    category must be choosable on the Categories page's multi-select).
    brand_code is optional -- omitted means every active brand combined,
    same convention as the Dashboard/Stores."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, ORDER_BY_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        order_by = request.query_params.get("order_by", "net")
        cache_filters = {**filters, "order_by": order_by}

        def compute():
            return queries.category_ranking(brand_ids, filters, order_by)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "category_ranking",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {
                "results": data,
                "brand_code": brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


class CategoryFilterOptionsView(APIView):
    """Distinct financial years/store names actually present (one brand,
    or every active brand combined when brand_code is omitted), for the
    Categories page's own filter bar (client feedback: brand/year/month/
    store, same convention as the Dashboard's)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OPTIONAL_BRAND_CODE_PARAM])
    def get(self, request):
        brand_ids, _ = _resolve_optional_brand_ids(request)
        return Response(queries.category_filter_options(brand_ids))


CATEGORIES_PARAM = OpenApiParameter(
    "categories", str, description="comma-separated category names to chart", required=True
)

FINANCIAL_YEARS_PARAM = OpenApiParameter(
    "financial_years",
    str,
    description="comma-separated financial years to compare, e.g. 23-24,24-25",
    required=True,
)


class L2LComparisonView(APIView):
    """Like-for-like: the same fiscal month compared across several
    financial years at once (client request) -- one series per selected
    year over a fixed April..March x-axis. brand_code and store are
    optional (omitted means every active brand / every retailer), same
    convention as the Dashboard.

    financial_years selects the series rather than filtering, so it's a
    separate param from the generic singular financial_year filter --
    which is dropped here, since narrowing to one year would contradict
    a multi-year comparison."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            *OPTIONAL_BRAND_FILTER_PARAMS,
            FINANCIAL_YEARS_PARAM,
            OpenApiParameter("fit", str),
            REFRESH_PARAM,
        ]
    )
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        filters.pop("financial_year", None)
        # Parsed here, not in FILTER_PARAM_NAMES: only L2L can serve a fit
        # filter, and the shared list's other views would silently ignore
        # it under a fit label.
        fit = request.query_params.get("fit")
        if fit:
            filters["fit"] = fit
        years_param = request.query_params.get("financial_years", "")
        financial_years = sorted({y for y in years_param.split(",") if y})
        cache_filters = {**filters, "financial_years": financial_years}

        def compute():
            return queries.l2l_comparison(brand_ids, financial_years, filters)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "l2l_comparison",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


class CategoryLineChartView(APIView):
    """Each requested category's own MRP/Net/Discount/Quantity broken
    down at a granularity that adapts to the filter selection -- year by
    default, month once a single year is picked, week once that year is
    narrowed to a single month too (client feedback, same as the
    Dashboard). brand_code is optional -- omitted means every active
    brand combined."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, CATEGORIES_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        categories_param = request.query_params.get("categories", "")
        categories = [c for c in categories_param.split(",") if c]
        cache_filters = {**filters, "categories": categories}

        def compute():
            return queries.category_line_chart(brand_ids, filters, categories)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "category_line_chart",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


class SubcategoryPerfView(APIView):
    """Every sub_category matching the filters, ranked by net/mrp/
    quantity/discount_pct -- same conventions as CategoryPerfView, one
    level finer (client feedback: a dedicated Subcategory page, exactly
    the same brand/year/month/store filter set, no extra Category
    filter)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, ORDER_BY_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        order_by = request.query_params.get("order_by", "net")
        cache_filters = {**filters, "order_by": order_by}

        def compute():
            return queries.subcategory_ranking(brand_ids, filters, order_by)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "subcategory_ranking",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {
                "results": data,
                "brand_code": brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


class SubcategoryFilterOptionsView(APIView):
    """Distinct financial years/store names for the Subcategory page's
    filter bar -- same convention as CategoryFilterOptionsView."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OPTIONAL_BRAND_CODE_PARAM])
    def get(self, request):
        brand_ids, _ = _resolve_optional_brand_ids(request)
        return Response(queries.subcategory_filter_options(brand_ids))


SUBCATEGORIES_PARAM = OpenApiParameter(
    "sub_categories", str, description="comma-separated sub_category names to chart", required=True
)


class SubcategoryLineChartView(APIView):
    """Each requested sub_category's own MRP/Net/Discount/Quantity broken
    down at a granularity that adapts to the filter selection -- same as
    CategoryLineChartView."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, SUBCATEGORIES_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        subcategories_param = request.query_params.get("sub_categories", "")
        subcategories = [c for c in subcategories_param.split(",") if c]
        cache_filters = {**filters, "sub_categories": subcategories}

        def compute():
            return queries.subcategory_line_chart(brand_ids, filters, subcategories)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "subcategory_line_chart",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


class ColorPerfView(APIView):
    """Every color matching the filters, ranked by net/mrp/quantity/
    discount_pct -- same conventions as CategoryPerfView. filters may
    include "category" to narrow from every category combined to just
    one (client feedback: same "all, or narrow to one" pattern as
    brand)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, ORDER_BY_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        order_by = request.query_params.get("order_by", "net")
        cache_filters = {**filters, "order_by": order_by}

        def compute():
            return queries.color_ranking(brand_ids, filters, order_by)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "color_ranking",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {
                "results": data,
                "brand_code": brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


class ColorFilterOptionsView(APIView):
    """Distinct financial years/store names/categories for the Colors
    page's filter bar (brand/year/month/store + Category) -- same
    convention as CategoryFilterOptionsView, plus the category list."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OPTIONAL_BRAND_CODE_PARAM])
    def get(self, request):
        brand_ids, _ = _resolve_optional_brand_ids(request)
        return Response(queries.color_filter_options(brand_ids))


COLORS_PARAM = OpenApiParameter(
    "colors", str, description="comma-separated color names to chart", required=True
)


class ColorLineChartView(APIView):
    """Each requested color's own MRP/Net/Discount/Quantity broken down
    at a granularity that adapts to the filter selection -- same as
    CategoryLineChartView. filters may include "category" to narrow the
    whole chart to one category."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, COLORS_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        colors_param = request.query_params.get("colors", "")
        colors = [c for c in colors_param.split(",") if c]
        cache_filters = {**filters, "colors": colors}

        def compute():
            return queries.color_line_chart(brand_ids, filters, colors)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "color_line_chart",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


class SizePerfView(APIView):
    """Every size matching the filters, ranked by net/mrp/quantity/
    discount_pct -- same conventions as ColorPerfView."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, ORDER_BY_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        order_by = request.query_params.get("order_by", "net")
        cache_filters = {**filters, "order_by": order_by}

        def compute():
            return queries.size_ranking(brand_ids, filters, order_by)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "size_ranking",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {
                "results": data,
                "brand_code": brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


class SizeFilterOptionsView(APIView):
    """Distinct financial years/store names/categories for the Sizes
    page's filter bar -- same convention as ColorFilterOptionsView."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OPTIONAL_BRAND_CODE_PARAM])
    def get(self, request):
        brand_ids, _ = _resolve_optional_brand_ids(request)
        return Response(queries.size_filter_options(brand_ids))


SIZES_PARAM = OpenApiParameter(
    "sizes", str, description="comma-separated size names to chart", required=True
)


class SizeLineChartView(APIView):
    """Each requested size's own MRP/Net/Discount/Quantity broken down at
    a granularity that adapts to the filter selection -- same as
    ColorLineChartView."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, SIZES_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        sizes_param = request.query_params.get("sizes", "")
        sizes = [c for c in sizes_param.split(",") if c]
        cache_filters = {**filters, "sizes": sizes}

        def compute():
            return queries.size_line_chart(brand_ids, filters, sizes)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "size_line_chart",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


class FitPerfView(APIView):
    """Every fit matching the filters, ranked by net/mrp/quantity/
    discount_pct -- same conventions as ColorPerfView. Kraus never
    contributes any rows here (no FIT column in its real export), same as
    it already doesn't for Subcategory -- not an error, just an empty
    contribution."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, ORDER_BY_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        order_by = request.query_params.get("order_by", "net")
        cache_filters = {**filters, "order_by": order_by}

        def compute():
            return queries.fit_ranking(brand_ids, filters, order_by)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "fit_ranking",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {
                "results": data,
                "brand_code": brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


class FitFilterOptionsView(APIView):
    """Distinct financial years/store names/categories for the Fit
    page's filter bar -- same convention as ColorFilterOptionsView."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OPTIONAL_BRAND_CODE_PARAM])
    def get(self, request):
        brand_ids, _ = _resolve_optional_brand_ids(request)
        return Response(queries.fit_filter_options(brand_ids))


FITS_PARAM = OpenApiParameter(
    "fits", str, description="comma-separated fit names to chart", required=True
)


class FitLineChartView(APIView):
    """Each requested fit's own MRP/Net/Discount/Quantity broken down at
    a granularity that adapts to the filter selection -- same as
    ColorLineChartView."""

    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[*OPTIONAL_BRAND_FILTER_PARAMS, FITS_PARAM, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters = _parse_filters(request)
        fits_param = request.query_params.get("fits", "")
        fits = [c for c in fits_param.split(",") if c]
        cache_filters = {**filters, "fits": fits}

        def compute():
            return queries.fit_line_chart(brand_ids, filters, fits)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "fit_line_chart",
                cache_filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data = compute()
            cache_hit = False
            cached_at = timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


def _validate_trend_params(request):
    dimension = request.query_params.get("dimension", "month")
    metric = request.query_params.get("metric", "net")
    if dimension not in TREND_DIMENSIONS:
        return (
            None,
            None,
            Response(
                {"detail": f"dimension must be one of {sorted(TREND_DIMENSIONS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            ),
        )
    if metric not in METRIC_COLUMNS:
        return (
            None,
            None,
            Response(
                {"detail": f"metric must be one of {sorted(METRIC_COLUMNS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            ),
        )
    return dimension, metric, None


class StoreTrendView(APIView):
    """A store's (or the whole brand's) performance over time: YoY
    (dimension=financial_year), MoM (dimension=month), or Season-by-Season
    (dimension=season), on net/mrp/quantity."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            BRAND_CODE_PARAM,
            DIMENSION_PARAM,
            METRIC_PARAM,
            OpenApiParameter("store", str, description="store_code; brand-wide if omitted"),
            REFRESH_PARAM,
        ]
    )
    def get(self, request):
        brand = _resolve_brand(request)
        dimension, metric, error = _validate_trend_params(request)
        if error:
            return error
        store_code = request.query_params.get("store")

        cache_filters = {"dimension": dimension, "metric": metric, "store": store_code}
        data, cache_hit, cached_at = cache.get_or_compute(
            brand.brand_id,
            "store_trend",
            cache_filters,
            lambda: queries.store_trend(brand.brand_id, dimension, metric, store_code),
            force_refresh=_force_refresh(request),
        )
        return Response(
            {
                "results": data,
                "brand_code": brand.brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


class CategoryTrendView(APIView):
    """A category's (optionally sub_category's) performance over time,
    optionally scoped to one or more stores."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            BRAND_CODE_PARAM,
            DIMENSION_PARAM,
            METRIC_PARAM,
            OpenApiParameter("category", str),
            OpenApiParameter("sub_category", str),
            OpenApiParameter(
                "store", str, description="store_code(s), comma-separated; brand-wide if omitted"
            ),
            REFRESH_PARAM,
        ]
    )
    def get(self, request):
        brand = _resolve_brand(request)
        dimension, metric, error = _validate_trend_params(request)
        if error:
            return error
        category = request.query_params.get("category")
        sub_category = request.query_params.get("sub_category")
        store_param = request.query_params.get("store")
        store_codes = store_param.split(",") if store_param else None

        cache_filters = {
            "dimension": dimension,
            "metric": metric,
            "category": category,
            "sub_category": sub_category,
            "store_codes": store_codes,
        }
        data, cache_hit, cached_at = cache.get_or_compute(
            brand.brand_id,
            "category_trend",
            cache_filters,
            lambda: queries.category_trend(
                brand.brand_id, dimension, metric, category, sub_category, store_codes
            ),
            force_refresh=_force_refresh(request),
        )
        return Response(
            {
                "results": data,
                "brand_code": brand.brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


# The Purchase and Sales sections' own filters (client doc: "Filter by
# brand, Month, Season, Category, Bill Date"). Separate from
# FILTER_PARAM_NAMES because these sections read the registers, not the
# sell-through views, and each section's filters stand alone.
REGISTER_FILTER_PARAMS = [
    OPTIONAL_BRAND_CODE_PARAM,
    OpenApiParameter("financial_year", str, description="e.g. 26-27, by bill date"),
    OpenApiParameter("month", int, description="1-12, month of the bill date"),
    OpenApiParameter("season", str, description="e.g. AW26, CORE"),
    OpenApiParameter("category", str),
    OpenApiParameter("party", str, description="retailer name (Sales section only)"),
    OpenApiParameter(
        "business_type",
        str,
        description="SIS, NON-SIS (MBO and TOI), or UNLISTED (Sales section only)",
    ),
    OpenApiParameter("date_from", str, description="bill date, YYYY-MM-DD, inclusive"),
    OpenApiParameter("date_to", str, description="bill date, YYYY-MM-DD, inclusive"),
]


def _parse_register_filters(request) -> tuple[dict, Response | None]:
    filters = {}
    for name in ("financial_year", "season", "category", "party"):
        raw = request.query_params.get(name)
        if raw:
            filters[name] = raw.strip()
    raw_type = request.query_params.get("business_type")
    if raw_type:
        filters["business_type"] = " ".join(raw_type.split()).upper()
    raw_month = request.query_params.get("month")
    if raw_month:
        try:
            filters["month"] = int(raw_month)
        except ValueError:
            return {}, Response(
                {"detail": "month must be 1-12"}, status=status.HTTP_400_BAD_REQUEST
            )
    date_range, error = _parse_date_range(request)
    if error:
        return {}, error
    return {**filters, **date_range}, None


def _parse_date_range(request) -> tuple[dict, Response | None]:
    """date_from / date_to, inclusive, YYYY-MM-DD. Refused rather than
    ignored when malformed: an ignored range would show every date under
    a label naming one."""
    date_range = {}
    for name in ("date_from", "date_to"):
        raw = request.query_params.get(name)
        if raw:
            try:
                date_range[name] = date.fromisoformat(raw)
            except ValueError:
                return {}, Response(
                    {"detail": f"{name} must be a date, YYYY-MM-DD"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
    if (
        date_range.get("date_from")
        and date_range.get("date_to")
        and date_range["date_from"] > date_range["date_to"]
    ):
        return {}, Response(
            {"detail": "date_from is after date_to"}, status=status.HTTP_400_BAD_REQUEST
        )
    return date_range, None


class RegisterSummaryView(APIView):
    """Card totals for one register section of the Dashboard, with
    returns reported beside them rather than netted in. brand_code is
    optional, as on the rest of the Dashboard. Subclasses name the
    register."""

    permission_classes = [IsAuthenticated]
    table_key: str

    @extend_schema(parameters=[*REGISTER_FILTER_PARAMS, REFRESH_PARAM])
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters, error = _parse_register_filters(request)
        if error:
            return error
        compute = lambda: register_queries.register_summary(  # noqa: E731
            self.table_key, brand_ids, filters
        )
        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                f"{self.table_key}_summary",
                filters,
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            # All brands combined is computed fresh, for the same reason
            # as DashboardSummaryView: no single brand's upload knows to
            # bust a combined entry.
            data, cache_hit, cached_at = compute(), False, timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


class RegisterFilterOptionsView(APIView):
    permission_classes = [IsAuthenticated]
    table_key: str

    @extend_schema(parameters=[OPTIONAL_BRAND_CODE_PARAM])
    def get(self, request):
        brand_ids, _ = _resolve_optional_brand_ids(request)
        return Response(register_queries.register_filter_options(self.table_key, brand_ids))


class RegisterDetailView(APIView):
    """A per-tier Dashboard page's charts and table: totals per period,
    and a ranking by category or by retailer, each with its returns.
    Same filters, caching and all-brands rule as the summary."""

    permission_classes = [IsAuthenticated]
    table_key: str
    default_ranking: str

    @extend_schema(
        parameters=[
            *REGISTER_FILTER_PARAMS,
            OpenApiParameter("by", str, enum=sorted(register_queries.RANKING_DIMENSIONS)),
            REFRESH_PARAM,
        ]
    )
    def get(self, request):
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters, error = _parse_register_filters(request)
        if error:
            return error
        by = request.query_params.get("by", self.default_ranking)
        if by not in register_queries.RANKING_DIMENSIONS:
            return Response(
                {"detail": f"by must be one of {sorted(register_queries.RANKING_DIMENSIONS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        def compute():
            return {
                **register_queries.register_breakdown(self.table_key, brand_ids, filters),
                "ranking": register_queries.register_ranking(
                    self.table_key, brand_ids, filters, by
                ),
                "ranking_by": by,
            }

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                f"{self.table_key}_detail",
                {**filters, "by": by},
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data, cache_hit, cached_at = compute(), False, timezone.now().isoformat()
        return Response(
            {**data, "brand_code": brand_code, "cache_hit": cache_hit, "cached_at": cached_at}
        )


class PurchaseDetailView(RegisterDetailView):
    table_key = "purchase"
    default_ranking = "category"


class SalesDetailView(RegisterDetailView):
    table_key = "secondary"
    default_ranking = "party"


# Which register holds each tier, and what a tier's rows can be grouped
# by. A purchase's party is the supplier -- one per brand -- so the
# primary tier has no "by retailer".
RETURNS_TIERS = {
    "primary": ("purchase", ("brand", "category")),
    "secondary": ("secondary", ("brand", "party", "category")),
}


class ReturnsReportView(APIView):
    """Dispatched vs returned, with Return %, for either tier: purchases
    against returns to the supplier, or sales against retailers'
    returns. By brand, by retailer (secondary only), or by category
    (client request, 5 Dec: "return % by brand and retailer")."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            *REGISTER_FILTER_PARAMS,
            OpenApiParameter("tier", str, enum=sorted(RETURNS_TIERS)),
            OpenApiParameter("by", str, enum=sorted(register_queries.RANKING_DIMENSIONS)),
            REFRESH_PARAM,
        ]
    )
    def get(self, request):
        tier = request.query_params.get("tier", "secondary")
        if tier not in RETURNS_TIERS:
            return Response(
                {"detail": f"tier must be one of {sorted(RETURNS_TIERS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        table_key, groupings = RETURNS_TIERS[tier]
        by = request.query_params.get("by", "brand")
        if by not in groupings:
            return Response(
                {"detail": f"the {tier} tier can be grouped by {', '.join(groupings)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters, error = _parse_register_filters(request)
        if error:
            return error

        def compute():
            return register_queries.returns_report(table_key, brand_ids, filters, by)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "returns_report",
                {**filters, "tier": tier, "by": by},
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data, cache_hit, cached_at = compute(), False, timezone.now().isoformat()
        return Response(
            {
                **data,
                "tier": tier,
                "by": by,
                "brand_code": brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


# What each tier's rows can be grouped by. The primary tier has no
# retailer: the order on the brand is the retailers' orders summed.
VARIANCE_GROUPINGS = {
    "primary": ("category", "brand", "ean"),
    "secondary": ("category", "brand", "party", "ean"),
}


class OrdersVsDispatchView(APIView):
    """Orders vs dispatch for a season (client requirements: "what % of
    dispatch is complete compared to orders given for a particular
    season", dispatched-but-never-ordered, mismatched EANs identifiable).
    Primary: the season's orders against purchases; secondary: each
    retailer's order against what it was sold. See
    apps.analytics.order_variance for the scope rules."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            *REGISTER_FILTER_PARAMS,
            OpenApiParameter("tier", str, enum=sorted(VARIANCE_GROUPINGS)),
            OpenApiParameter("by", str, enum=sorted(order_variance.GROUPINGS)),
            OpenApiParameter("outcome", str, enum=list(order_variance.OUTCOMES)),
            REFRESH_PARAM,
        ]
    )
    def get(self, request):
        tier = request.query_params.get("tier", "primary")
        if tier not in VARIANCE_GROUPINGS:
            return Response(
                {"detail": f"tier must be one of {sorted(VARIANCE_GROUPINGS)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        by = request.query_params.get("by", "category")
        groupings = VARIANCE_GROUPINGS[tier]
        if by not in groupings:
            return Response(
                {"detail": f"the {tier} tier can be grouped by {', '.join(groupings)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        outcome = request.query_params.get("outcome") or None
        if outcome and outcome not in order_variance.OUTCOMES:
            return Response(
                {"detail": f"outcome must be one of {list(order_variance.OUTCOMES)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        brand_ids, brand_code = _resolve_optional_brand_ids(request)
        filters, error = _parse_register_filters(request)
        if error:
            return error
        if outcome:
            filters["outcome"] = outcome
        seasons = order_variance.order_seasons(brand_ids)
        season = (request.query_params.get("season") or "").strip().upper() or (
            seasons[0] if seasons else None
        )
        if season is None:
            return Response(
                {"rows": [], "total": None, "season": None, "seasons": [], "tier": tier, "by": by}
            )

        def compute():
            return order_variance.order_variance(tier, brand_ids, season, filters, by)

        if brand_code:
            data, cache_hit, cached_at = cache.get_or_compute(
                brand_ids[0],
                "order_variance",
                {**filters, "tier": tier, "by": by, "season": season},
                compute,
                force_refresh=_force_refresh(request),
            )
        else:
            data, cache_hit, cached_at = compute(), False, timezone.now().isoformat()
        return Response(
            {
                **data,
                "tier": tier,
                "by": by,
                "season": season,
                "seasons": seasons,
                "brand_code": brand_code,
                "cache_hit": cache_hit,
                "cached_at": cached_at,
            }
        )


class PurchaseSummaryView(RegisterSummaryView):
    """Purchase section: QTY PURCHASED, BILLED AMOUNT, MRP AMOUNT, TAX
    AMOUNT, with returns to the supplier beside them."""

    table_key = "purchase"


class PurchaseFilterOptionsView(RegisterFilterOptionsView):
    table_key = "purchase"


class SalesSummaryView(RegisterSummaryView):
    """Sales section: QTY SOLD, NET VALUE, SALES VALUE, TAX AMOUNT, with
    retailers' returns (GSR bills) beside them."""

    table_key = "secondary"


class SalesFilterOptionsView(RegisterFilterOptionsView):
    table_key = "secondary"
