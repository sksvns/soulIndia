"""Orders vs dispatch: what was ordered for a season against what moved.

One order sheet serves both tiers (client, 9 Dec): the order on the brand
is the sum of the retailers' orders.

- Primary: per EAN, the season's orders summed over retailers, against
  purchases (fact_purchase).
- Secondary: per retailer per EAN, that retailer's order against what
  was sold to it (fact_secondary). Own-stock order lines -- Soul India's
  buffer, a third of Pepe's AW26 order -- are no retailer's order and are
  left out here; they stay in the primary tier. Retailers meet by name: the order
  sheet's VLOOKUP is the register's party name, and a brand's own
  DimParty rows are per brand, so the name is the identity across them.

Every comparison is made on a base line -- an EAN, or a (retailer, EAN)
pair -- and only then summed into a category, a brand or a retailer. So
an over-delivery on one EAN never hides a shortfall on another: each row
carries Short and Over units alongside the client's % Dispatch
(dispatched / ordered).

Scope -- measured on Pepe's AW26 sheet before it was decided:

- Dispatch and returns count within the date range. The default range,
  the financial year so far, starts on 1 April -- after the SS26 buying
  (Feb-Mar): 969 units of ordered EANs and 1,580 unordered FASHION BASICS
  units were bought then, for SS26, and would otherwise read as filling
  the AW26 order.
- "Dispatched but never ordered" counts only products of the order's
  season or of a perennial line (FASHION BASICS, which the order sheet
  itself orders). Without it, Pepe's 26,037 SS26 units in the same range
  would all read as unordered. A dispatched line of another season, never
  ordered, is outside the report altogether.
"""

from decimal import Decimal

from django.db import connection

from .register_queries import _BUSINESS_TYPE

PERENNIAL_SEASONS = ("FASHION BASICS",)

# What a base line is matched on, per tier. The table name and key are
# interpolated, so they come only from here.
TIERS = {
    "primary": {"table": "fact_purchase", "party_key": False},
    "secondary": {"table": "fact_secondary", "party_key": True},
}

OUTCOMES = ("complete", "short", "nothing", "not_ordered")

# Allowlisted groupings: the SQL expression over the `lines` CTE.
GROUPINGS = {
    "category": "l.category",
    "brand": "b.brand_name",
    "party": "l.party_name",
    "ean": "p.barcode",
}

_MEASURE_FIELDS = (
    "ordered",
    "dispatched",
    "short",
    "over",
    "not_ordered",
    "returned",
)


def _pct(part, whole) -> Decimal | None:
    if not whole:
        return None
    return round(Decimal(100) * Decimal(part) / Decimal(whole), 2)


def _lines_sql(tier: str, filters: dict) -> tuple[str, dict]:
    """One row per base line in scope, with its ordered, dispatched and
    returned units and its outcome."""
    spec = TIERS[tier]
    if spec["party_key"]:
        party_select, party_group = "pt.party_name", ", pt.party_name"
        join_on = "AND d.party_name = o.party_name"
    else:
        # No party on the primary tier: a NULL keeps one column list.
        party_select, party_group, join_on = "NULL::text", "", ""

    order_where, dispatch_where, params = "", "", {}
    if spec["party_key"]:
        # Soul India's own buffer stock is part of the order on the brand,
        # but not a retailer's order (masterdata seed pepe_order.json).
        order_where += " AND NOT COALESCE((f.extra->>'own_stock')::boolean, FALSE)"
    if filters.get("date_from"):
        dispatch_where += " AND f.bill_date >= %(date_from)s"
        params["date_from"] = filters["date_from"]
    if filters.get("date_to"):
        dispatch_where += " AND f.bill_date <= %(date_to)s"
        params["date_to"] = filters["date_to"]
    if spec["party_key"] and filters.get("party"):
        order_where += " AND pt.party_name = %(party)s"
        dispatch_where += " AND pt.party_name = %(party)s"
        params["party"] = filters["party"]
    if spec["party_key"] and filters.get("business_type"):
        # The dealer list's type for this retailer under this brand, as on
        # the Sales section; `f` is the order line or the sales line.
        order_where += f" AND {_BUSINESS_TYPE} = %(business_type)s"
        dispatch_where += f" AND {_BUSINESS_TYPE} = %(business_type)s"
        params["business_type"] = filters["business_type"]

    sql = f"""
        WITH product_season AS (
            SELECT product_id, MIN(season_id) AS season_id
            FROM fact_secondary
            WHERE brand_id = ANY(%(brand_ids)s) AND season_id IS NOT NULL
            GROUP BY product_id
        ),
        ord AS (
            SELECT f.brand_id, f.product_id, {party_select} AS party_name,
                   SUM(f.quantity) AS ordered,
                   MIN(f.extra->>'order_category') AS order_category
            FROM fact_order f
            JOIN dim_party pt ON pt.party_id = f.party_id
            JOIN dim_season os ON os.season_id = f.season_id
            WHERE f.brand_id = ANY(%(brand_ids)s) AND os.season_code = %(season)s
              {order_where}
            GROUP BY f.brand_id, f.product_id {party_group}
        ),
        disp AS (
            SELECT f.brand_id, f.product_id, {party_select} AS party_name,
                   COALESCE(SUM(f.quantity) FILTER (WHERE NOT f.is_return), 0) AS dispatched,
                   COALESCE(-SUM(f.quantity) FILTER (WHERE f.is_return), 0) AS returned,
                   COALESCE(BOOL_OR(
                       s.season_code = %(season)s OR s.season_code = ANY(%(perennial)s)
                   ), FALSE) AS in_season
            FROM {spec["table"]} f
            JOIN dim_party pt ON pt.party_id = f.party_id
            LEFT JOIN product_season ps ON ps.product_id = f.product_id
            LEFT JOIN dim_season s ON s.season_id = COALESCE(f.season_id, ps.season_id)
            WHERE f.brand_id = ANY(%(brand_ids)s) {dispatch_where}
            GROUP BY f.brand_id, f.product_id {party_group}
        ),
        lines AS (
            SELECT COALESCE(o.brand_id, d.brand_id) AS brand_id,
                   COALESCE(o.product_id, d.product_id) AS product_id,
                   COALESCE(o.party_name, d.party_name) AS party_name,
                   COALESCE(o.ordered, 0) AS ordered,
                   COALESCE(d.dispatched, 0) AS dispatched,
                   COALESCE(d.returned, 0) AS returned,
                   o.order_category
            FROM ord o
            FULL JOIN disp d
              ON d.brand_id = o.brand_id AND d.product_id = o.product_id {join_on}
            WHERE o.ordered IS NOT NULL OR d.in_season
        )
        SELECT l.brand_id, l.product_id, l.party_name, l.ordered, l.dispatched, l.returned,
               COALESCE(l.order_category, p.category, 'UNKNOWN') AS category,
               CASE WHEN l.ordered = 0 THEN 'not_ordered'
                    WHEN l.dispatched = 0 THEN 'nothing'
                    WHEN l.dispatched < l.ordered THEN 'short'
                    ELSE 'complete' END AS outcome
        FROM lines l
        JOIN dim_product p ON p.product_id = l.product_id
    """
    return sql, params


def order_variance(tier: str, brand_ids: list[int], season: str, filters: dict, by: str) -> dict:
    """Rows grouped `by` category, brand, retailer (secondary) or EAN,
    each with ordered, dispatched, short, over, never-ordered and returned
    units, % Dispatch and Return % on both bases; plus the total, and how
    many base lines fell into each outcome.

    filters: date_from/date_to (dispatch and returns), category, outcome,
    and on the secondary tier party and business_type.
    """
    lines_sql, params = _lines_sql(tier, filters)
    outer_where, outer_params = [], {}
    if filters.get("category"):
        outer_where.append("v.category = %(category)s")
        outer_params["category"] = filters["category"]
    if filters.get("outcome"):
        outer_where.append("v.outcome = %(outcome)s")
        outer_params["outcome"] = filters["outcome"]
    where = ("WHERE " + " AND ".join(outer_where)) if outer_where else ""
    group = GROUPINGS[by].replace("l.", "v.")
    detail = (
        ", MIN(p.article_code) AS article_code, MIN(p.size) AS size, MIN(p.color) AS color,"
        " MIN(v.category) AS category, MIN(v.outcome) AS outcome"
        if by == "ean"
        else ""
    )
    sql = f"""
        WITH v AS ({lines_sql})
        SELECT {group} AS label {detail},
               SUM(v.ordered) AS ordered,
               SUM(v.dispatched) FILTER (WHERE v.ordered > 0) AS dispatched,
               SUM(GREATEST(v.ordered - v.dispatched, 0)) AS short,
               SUM(GREATEST(v.dispatched - v.ordered, 0)) FILTER (WHERE v.ordered > 0) AS over,
               SUM(v.dispatched) FILTER (WHERE v.ordered = 0) AS not_ordered,
               SUM(v.returned) AS returned,
               COUNT(*) FILTER (WHERE v.outcome = 'complete') AS complete_lines,
               COUNT(*) FILTER (WHERE v.outcome = 'short') AS short_lines,
               COUNT(*) FILTER (WHERE v.outcome = 'nothing') AS nothing_lines,
               COUNT(*) FILTER (WHERE v.outcome = 'not_ordered') AS not_ordered_lines
        FROM v
        JOIN dim_product p ON p.product_id = v.product_id
        JOIN dim_brand b ON b.brand_id = v.brand_id
        {where}
        GROUP BY 1
        ORDER BY SUM(v.ordered) DESC, 1
    """
    with connection.cursor() as cursor:
        cursor.execute(
            sql,
            {
                "brand_ids": brand_ids,
                "season": season,
                "perennial": list(PERENNIAL_SEASONS),
                **params,
                **outer_params,
            },
        )
        columns = [col[0] for col in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]

    count_fields = ("complete_lines", "short_lines", "nothing_lines", "not_ordered_lines")
    total = {f: sum((r[f] or 0) for r in rows) for f in (*_MEASURE_FIELDS, *count_fields)}
    for row in [*rows, total]:
        for field in _MEASURE_FIELDS:
            row[field] = row.get(field) or 0
        row["dispatch_pct"] = _pct(row["dispatched"], row["ordered"])
        row["return_pct_of_ordered"] = _pct(row["returned"], row["ordered"])
        row["return_pct_of_dispatched"] = _pct(
            row["returned"], row["dispatched"] + row["not_ordered"]
        )
    return {"rows": rows, "total": total}


def order_seasons(brand_ids: list[int]) -> list[str]:
    """Seasons with orders loaded, latest upload first -- the report's
    default is the most recent season someone uploaded an order for."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT s.season_code
            FROM fact_order o JOIN dim_season s ON s.season_id = o.season_id
            WHERE o.brand_id = ANY(%s)
            GROUP BY s.season_code
            ORDER BY MAX(o.order_line_id) DESC
            """,
            [brand_ids],
        )
        return [row[0] for row in cursor.fetchall()]
