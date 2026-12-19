"""Delete Data for the registers and order sheets -- what loader.py's
delete_by_filter is for sell-through.

- Purchase and sales registers: one brand, one financial year, one or
  more months, by bill date -- the same pick-a-year, tick-the-months shape
  as sell-through. Returns are rows of the same tables and go with their
  month (Killer's R-16, a return to the supplier, sits in fact_purchase).
- Orders: one brand and one season, the unit an order sheet is loaded and
  replaced in.

Per brand, never per brand group: deleting Killer's October leaves Junior
Killer's October alone, even though one file loaded both. Gated and
audited like every other deletion (ADR-0003), and a deletion is undone by
re-uploading the file -- registers replace by bill, orders by season, so
nothing duplicates.
"""

from django.db import connection, transaction
from django.db.models import Count, Sum

from apps.analytics import cache as analytics_cache

from .loader import _audit_and_require_permission
from .models import DataAlterationAudit, FactOrder

# Allowlist: interpolated into SQL.
REGISTER_TABLES = {"primary_purchase": "fact_purchase", "secondary_sales": "fact_secondary"}


def register_months_with_data(document_type: str, brand, financial_year: str) -> list[dict]:
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT c.month_no, c.month_name, COUNT(*), SUM(f.quantity)
            FROM {REGISTER_TABLES[document_type]} f
            JOIN dim_calendar c ON c.date_id = f.date_id
            WHERE f.brand_id = %s AND c.financial_year = %s
            GROUP BY c.month_no, c.month_name
            ORDER BY MIN(f.bill_date)
            """,
            [brand.brand_id, financial_year],
        )
        return [
            {"month_no": m, "month_name": name, "row_count": rows, "quantity": qty}
            for m, name, rows, qty in cursor.fetchall()
        ]


def _register_where(document_type: str) -> str:
    return f"""
        FROM {REGISTER_TABLES[document_type]} f
        JOIN dim_calendar c ON c.date_id = f.date_id
        WHERE f.brand_id = %s AND c.financial_year = %s AND c.month_no = ANY(%s)
    """


def preview_register_delete(document_type: str, brand, financial_year: str, months: list[int]):
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT COUNT(*), COUNT(DISTINCT f.bill_no), COUNT(DISTINCT f.party_id),
                   SUM(f.net_value), MIN(f.bill_date), MAX(f.bill_date)
            {_register_where(document_type)}
            """,
            [brand.brand_id, financial_year, months],
        )
        rows, bills, parties, net, first, last = cursor.fetchone()
    return {
        "row_count": rows,
        "bill_count": bills,
        "party_count": parties,
        "total_net_value": net,
        "min_date": first,
        "max_date": last,
    }


def delete_registers(document_type: str, brand, financial_year: str, months: list[int], user):
    preview = preview_register_delete(document_type, brand, financial_year, months)
    if preview["row_count"]:
        _audit_and_require_permission(
            user,
            brand,
            None,
            DataAlterationAudit.Action.DELETE_FILTERED,
            {
                "table": REGISTER_TABLES[document_type],
                "financial_year": financial_year,
                "months": months,
                "row_count": preview["row_count"],
                "bill_count": preview["bill_count"],
            },
            preview["row_count"],
        )
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            f"""
            DELETE FROM {REGISTER_TABLES[document_type]} f
            USING dim_calendar c
            WHERE c.date_id = f.date_id
              AND f.brand_id = %s AND c.financial_year = %s AND c.month_no = ANY(%s)
            """,
            [brand.brand_id, financial_year, months],
        )
        deleted = cursor.rowcount
    # The register sections read live -- no materialized view to refresh.
    if deleted:
        analytics_cache.bust(brand.brand_id)
    return deleted


def order_seasons_with_data(brand) -> list[dict]:
    return list(
        FactOrder.objects.filter(brand=brand)
        .values("season__season_code")
        .annotate(row_count=Count("order_line_id"), quantity=Sum("quantity"))
        .order_by("-season__season_code")
    )


def _orders(brand, season: str):
    return FactOrder.objects.filter(brand=brand, season__season_code=season)


def preview_order_delete(brand, season: str) -> dict:
    summary = _orders(brand, season).aggregate(
        row_count=Count("order_line_id"),
        party_count=Count("party_id", distinct=True),
        quantity=Sum("quantity"),
        total_mrp_value=Sum("mrp_value"),
    )
    return {**summary, "season": season}


def delete_orders(brand, season: str, user) -> int:
    count = _orders(brand, season).count()
    if count:
        _audit_and_require_permission(
            user,
            brand,
            None,
            DataAlterationAudit.Action.DELETE_FILTERED,
            {"table": "fact_order", "season": season, "row_count": count},
            count,
        )
    deleted, _ = _orders(brand, season).delete()
    if deleted:
        analytics_cache.bust(brand.brand_id)
    return deleted
