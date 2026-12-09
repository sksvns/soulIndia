"""Dashboard reads over the ERP registers -- fact_purchase for the
Purchase section, fact_secondary for the Sales section. The two tables
have the same columns, so one query serves both.

Kept out of queries.py: that module is the materialized-view read path
for sell-through, and none of its views covers the registers. These
tables are small (tens of thousands of lines a year, ADR-0007), so they
are queried directly and need no view of their own.

Season. The purchase register has no season column; the sales register
does (GROUP9.GRP1). A line's season is therefore its own when it has one,
otherwise the season its EAN carries in the sales register. Measured on
Killer's Oct files, that covers 21,443 of 22,005 purchased units, and no
EAN appears under two seasons. This is a product attribute, not a join
on retailers, so it does not cut across the decision to keep each tier's
parties separate. It is resolved here, at read time, rather than written
onto the purchase rows at load time, so it does not matter which register
was uploaded first.
"""

from datetime import date
from decimal import Decimal

from django.db import connection

from apps.masterdata.models import NON_SIS_TYPES, BusinessType

from .filters import range_period

# Allowlist: the table name is interpolated, so it must never come from
# the request.
REGISTER_TABLES = {"purchase": "fact_purchase", "secondary": "fact_secondary"}

_MEASURES = """
    COALESCE(SUM(f.quantity), 0) AS quantity,
    COALESCE(SUM(f.net_value), 0) AS net_value,
    COALESCE(SUM(f.mrp_value), 0) AS mrp_value,
    COALESCE(SUM(f.tax_amount), 0) AS tax_amount
"""

_EMPTY_TOTALS = {"quantity": 0, "net_value": 0, "mrp_value": 0, "tax_amount": 0}

# A line's business type group: SIS, NON-SIS, or UNLISTED, from the dealer
# list's type for this retailer and this line's brand (a shop can be SIS
# for Killer and MBO for Pepe). Matched by name, as masterdata.Dealer
# explains. MBO and TOI are both NON-SIS -- tagged apart on the dealer,
# same treatment everywhere else (client, 9 Dec). No dealer, or no type
# for this brand, reads UNLISTED, so the three always sum to the total.
SIS, NON_SIS, UNLISTED = "SIS", "NON-SIS", "UNLISTED"
_NON_SIS_LIST = ", ".join(f"'{t}'" for t in NON_SIS_TYPES)
_BUSINESS_TYPE = f"""COALESCE((
    SELECT CASE WHEN db.business_type = '{BusinessType.SIS}' THEN '{SIS}'
                WHEN db.business_type IN ({_NON_SIS_LIST}) THEN '{NON_SIS}' END
    FROM dim_dealer d
    JOIN dealer_brand db ON db.dealer_id = d.dealer_id
    WHERE d.match_name = pt.party_name AND db.brand_id = f.brand_id
), '{UNLISTED}')"""


def _from_sql(table: str) -> str:
    """The fact table with everything a filter or an option list can
    touch. The season fallback is described in the module docstring."""
    return f"""
        WITH product_season AS (
            SELECT product_id, MIN(season_id) AS season_id
            FROM fact_secondary
            WHERE brand_id = ANY(%(brand_ids)s) AND season_id IS NOT NULL
            GROUP BY product_id
        )
        SELECT {{select}}
        FROM {table} f
        JOIN dim_calendar c ON c.date_id = f.date_id
        JOIN dim_product p ON p.product_id = f.product_id
        JOIN dim_party pt ON pt.party_id = f.party_id
        JOIN dim_brand b ON b.brand_id = f.brand_id
        LEFT JOIN product_season ps ON ps.product_id = f.product_id
        LEFT JOIN dim_season s ON s.season_id = COALESCE(f.season_id, ps.season_id)
        WHERE f.brand_id = ANY(%(brand_ids)s) {{where}}
        {{tail}}
    """


def _where(filters: dict) -> tuple[str, dict]:
    """Every filter the register sections accept. Unlike build_where,
    nothing is dropped silently: views.py only ever passes these keys."""
    conditions, params = [], {}
    if filters.get("financial_year"):
        conditions.append("c.financial_year = %(financial_year)s")
        params["financial_year"] = filters["financial_year"]
    if filters.get("month"):
        conditions.append("c.month_no = %(month_no)s")
        params["month_no"] = filters["month"]
    if filters.get("season"):
        conditions.append("s.season_code = %(season)s")
        params["season"] = filters["season"]
    if filters.get("category"):
        conditions.append("p.category = %(category)s")
        params["category"] = filters["category"]
    if filters.get("party"):
        # By name, not id: each brand holds its own row for the same
        # retailer, and "all brands" must combine them -- the same reason
        # the sell-through store filter matches store_name.
        conditions.append("pt.party_name = %(party)s")
        params["party"] = filters["party"]
    if filters.get("business_type"):
        conditions.append(f"{_BUSINESS_TYPE} = %(business_type)s")
        params["business_type"] = filters["business_type"]
    if filters.get("date_from"):
        conditions.append("f.bill_date >= %(date_from)s")
        params["date_from"] = filters["date_from"]
    if filters.get("date_to"):
        conditions.append("f.bill_date <= %(date_to)s")
        params["date_to"] = filters["date_to"]
    return "".join(f" AND {c}" for c in conditions), params


def register_summary(table_key: str, brand_ids: list[int], filters: dict) -> dict:
    """Card totals for one register section.

    Returns are reported apart from the movement they reverse, not netted
    into it. A purchase return arrives in a different file from the
    purchase (Killer's comes in the sales register), so netting would
    make QTY PURCHASED disagree with the purchase register the client
    compares it against. Return figures are signed as stored: negative.
    """
    sql = _from_sql(REGISTER_TABLES[table_key])
    where, params = _where(filters)
    with connection.cursor() as cursor:
        cursor.execute(
            sql.format(
                select=f"f.is_return, {_MEASURES}", where=where, tail="GROUP BY f.is_return"
            ),
            {"brand_ids": brand_ids, **params},
        )
        columns = [col[0] for col in cursor.description]
        by_kind = {row[0]: dict(zip(columns[1:], row[1:])) for row in cursor.fetchall()}
    return {
        "total": by_kind.get(False, dict(_EMPTY_TOTALS)),
        "returns": by_kind.get(True, dict(_EMPTY_TOTALS)),
    }


# Movement and its returns side by side, per row: the per-tier pages chart
# and rank both, and a return % needs the pair from the same row.
_SPLIT_MEASURES = """
    COALESCE(SUM(f.quantity) FILTER (WHERE NOT f.is_return), 0) AS quantity,
    COALESCE(SUM(f.net_value) FILTER (WHERE NOT f.is_return), 0) AS net_value,
    COALESCE(SUM(f.mrp_value) FILTER (WHERE NOT f.is_return), 0) AS mrp_value,
    COALESCE(SUM(f.tax_amount) FILTER (WHERE NOT f.is_return), 0) AS tax_amount,
    COALESCE(SUM(f.quantity) FILTER (WHERE f.is_return), 0) AS returned_quantity,
    COALESCE(SUM(f.net_value) FILTER (WHERE f.is_return), 0) AS returned_net_value
"""

_PERIOD_EXPRESSIONS = {
    "year": "c.financial_year",
    "month": "date_trunc('month', f.bill_date)::date",
    "week": "date_trunc('week', f.bill_date)::date",
}

# Allowlist, interpolated like REGISTER_TABLES.
RANKING_DIMENSIONS = {
    "category": "COALESCE(p.category, 'Unknown')",
    "party": "pt.party_name",
    "brand": "b.brand_name",
}


def register_breakdown(table_key: str, brand_ids: list[int], filters: dict) -> dict:
    """Totals per period, at the granularity the sell-through Dashboard
    uses: by week within one month, by month within one financial year,
    by year otherwise. An explicit Year/Month decides; failing that, the
    date range does (see filters.range_period)."""
    fy, month = filters.get("financial_year"), filters.get("month")
    if not fy and not month:
        fy, month = range_period(filters.get("date_from"), filters.get("date_to"))
    granularity = "week" if fy and month else "month" if fy else "year"
    period = _PERIOD_EXPRESSIONS[granularity]

    sql = _from_sql(REGISTER_TABLES[table_key])
    where, params = _where(filters)
    with connection.cursor() as cursor:
        cursor.execute(
            sql.format(
                select=f"{period} AS period, {_SPLIT_MEASURES}",
                where=where,
                tail="GROUP BY 1 ORDER BY 1",
            ),
            {"brand_ids": brand_ids, **params},
        )
        columns = [col[0] for col in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    for i, row in enumerate(rows):
        period_value = row.pop("period")
        if granularity == "year":
            row["label"] = period_value or "Unknown"
        elif granularity == "month":
            row["label"] = period_value.strftime("%B %Y")
        else:
            # Positional, as on the sell-through breakdown: ISO weeks
            # straddle month ends and their numbers mean nothing to a
            # reader.
            row["label"] = f"Week {i + 1}"
    return {"granularity": granularity, "breakdown": rows}


def register_ranking(table_key: str, brand_ids: list[int], filters: dict, by: str) -> list:
    """Every category, or every retailer, ordered by value. Small enough
    to return whole -- a register has a few hundred parties at most."""
    sql = _from_sql(REGISTER_TABLES[table_key])
    where, params = _where(filters)
    city = ", MIN(pt.city) AS city" if by == "party" else ""
    with connection.cursor() as cursor:
        cursor.execute(
            sql.format(
                select=f"{RANKING_DIMENSIONS[by]} AS label{city}, {_SPLIT_MEASURES}",
                where=where,
                tail="GROUP BY 1 ORDER BY net_value DESC, label",
            ),
            {"brand_ids": brand_ids, **params},
        )
        columns = [col[0] for col in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def register_filter_options(table_key: str, brand_ids: list[int]) -> dict:
    """Values actually present, so no dropdown offers an option with
    nothing behind it -- the same rule as the sell-through dashboard."""
    sql = _from_sql(REGISTER_TABLES[table_key])
    params = {"brand_ids": brand_ids}

    def distinct(column: str) -> list:
        with connection.cursor() as cursor:
            cursor.execute(
                sql.format(
                    select=f"DISTINCT {column}",
                    where=f"AND {column} IS NOT NULL",
                    tail="ORDER BY 1",
                ),
                params,
            )
            return [row[0] for row in cursor.fetchall()]

    with connection.cursor() as cursor:
        cursor.execute(
            sql.format(select="MIN(f.bill_date), MAX(f.bill_date)", where="", tail=""), params
        )
        first, last = cursor.fetchone()
    return {
        "financial_years": distinct("c.financial_year"),
        "seasons": distinct("s.season_code"),
        "categories": distinct("p.category"),
        "parties": distinct("pt.party_name"),
        "business_types": distinct(_BUSINESS_TYPE) if table_key == "secondary" else [],
        "date_min": first.isoformat() if isinstance(first, date) else None,
        "date_max": last.isoformat() if isinstance(last, date) else None,
    }


def return_pct(returned_quantity, quantity) -> Decimal | None:
    """Returned as a share of what was dispatched, by units. Returns are
    stored negative; the share is not. None when nothing was dispatched
    -- a return with no dispatch in the period has no meaningful %.

    Of dispatched *in the same period*: a return in October may be of
    goods sent in September. Over a short range that can push a row past
    100%; over a season it settles. The % of ordered arrives with the
    orders data."""
    if not quantity:
        return None
    return round(Decimal(100) * abs(Decimal(returned_quantity)) / Decimal(quantity), 2)


def returns_report(table_key: str, brand_ids: list[int], filters: dict, by: str) -> dict:
    """Dispatched vs returned for one tier, by brand, retailer or
    category, with the total over the same rows."""
    rows = register_ranking(table_key, brand_ids, filters, by)
    for row in rows:
        row["return_pct"] = return_pct(row["returned_quantity"], row["quantity"])
    total = {
        field: sum((row[field] for row in rows), Decimal(0))
        for field in ("quantity", "net_value", "returned_quantity", "returned_net_value")
    }
    total["return_pct"] = return_pct(total["returned_quantity"], total["quantity"])
    return {"rows": rows, "total": total}
