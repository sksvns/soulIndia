"""Idempotent load of ERP billing registers -- purchases and secondary
sales -- per ADR-0007.

The correction unit is the bill: for every (brand, party, bill_no) present
in a batch, delete the rows already loaded for that exact bill, then insert
the new ones, all in one transaction. Bills not present in the upload are
never touched.

Deliberately NOT the (store, month) slice that fact_sales uses (ADR-0002).
Sell-through exports arrive as whole store-months, so a store-month is what
a correction replaces. Registers do not: they are date-filtered reports, and
the date they are filtered on is not the date on the line. Killer's
"15-30 Oct" purchase register is filtered by goods-receipt date, yet 806 of
its 1,100 lines carry a September bill date. Replacing by bill-date month
would let a later September file delete goods that arrived in October. The
bill is what the ERP actually issues, every bill measured has exactly one
party and one date, and replacing by bill is safe whatever date range a
file happens to cover.

Kept separate from loader.py rather than generalising it. That loader is
production-critical, carries the Delete Data and rollback paths, and is
pinned by a large test suite; this one shares only what is genuinely the
same -- the ADR-0003 permission gate and the partition helper.
"""

import logging
from dataclasses import dataclass

from django.db import connection, transaction
from psycopg.types.json import Jsonb

from apps.masterdata.models import DocumentType, PartyType

from . import dimension_resolver
from .loader import _audit_and_require_permission
from .models import DataAlterationAudit
from .partitioning import ensure_financial_year_partition, fy_start_year

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RegisterSpec:
    """What differs between one register's fact table and another's. The
    columns are shared, which is what makes adding the secondary register a
    spec rather than a second loader."""

    document_type: str
    table: str
    party_type: str
    date_column: str = "bill_date"


REGISTER_SPECS = {
    DocumentType.PRIMARY_PURCHASE: RegisterSpec(
        document_type=DocumentType.PRIMARY_PURCHASE,
        table="fact_purchase",
        party_type=PartyType.SUPPLIER,
    ),
    DocumentType.SECONDARY_SALES: RegisterSpec(
        document_type=DocumentType.SECONDARY_SALES,
        table="fact_secondary",
        party_type=PartyType.RETAILER,
    ),
}

# Canonical fields with no column of their own that are still worth keeping
# on the line. Mapped fields are otherwise consumed -- only UNmapped source
# columns reach `extra` -- so without this the individual tax components
# would be summed into tax_amount and then lost.
EXTRA_CANONICAL_FIELDS = ("tax_1", "tax_2", "tax_3", "company_name", "voucher_type", "route")

COLUMNS = [
    "brand_id",
    "party_id",
    "product_id",
    "date_id",
    "bill_date",
    "season_id",
    "bill_no",
    "quantity",
    "unit_mrp",
    "mrp_value",
    "item_rate",
    "net_value",
    "tax_amount",
    "is_return",
    "extra",
    "upload_batch_id",
    "source_row_no",
]


def spec_for(document_type: str) -> RegisterSpec | None:
    return REGISTER_SPECS.get(document_type)


def _row_brand_id(row: dict, default_brand_id: int) -> int:
    # One upload can carry several brands -- Killer's registers mix Killer
    # and Junior Killer. The row's own brand wins; the upload's is only the
    # fallback for single-brand files.
    return row.get("brand_id") or default_brand_id


def find_conflicting_bills(spec: RegisterSpec, documents: set[tuple]) -> list[dict]:
    """Bills in this batch that already have rows loaded -- replacing them
    is an alteration of existing data (ADR-0003), not a fresh load. One
    query for the whole batch."""
    if not documents:
        return []
    brand_ids, party_ids, bill_nos = (list(col) for col in zip(*documents))
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT t.brand_id, t.party_id, t.bill_no, COUNT(*)
            FROM {spec.table} t
            JOIN unnest(%s::bigint[], %s::bigint[], %s::text[]) AS d(brand_id, party_id, bill_no)
              ON t.brand_id = d.brand_id AND t.party_id = d.party_id AND t.bill_no = d.bill_no
            GROUP BY t.brand_id, t.party_id, t.bill_no
            """,
            [brand_ids, party_ids, bill_nos],
        )
        return [
            {"brand_id": b, "party_id": p, "bill_no": n, "existing_row_count": c}
            for b, p, n, c in cursor.fetchall()
        ]


def _staging_row(row: dict, default_brand_id: int, batch_id: int, date_ids, season_ids) -> list:
    return [
        _row_brand_id(row, default_brand_id),
        row["party_id"],
        row["product_id"],
        date_ids[row["bill_date"]],
        row["bill_date"],
        season_ids.get(row.get("season")),
        row["bill_no"],
        row["quantity"],
        row.get("unit_mrp"),
        row.get("mrp_value"),
        row.get("item_rate"),
        row["net_value"],
        row.get("tax_amount"),
        bool(row.get("is_return")),
        Jsonb(_extra(row)),
        batch_id,
        row.get("_row_no"),
    ]


def _extra(row: dict) -> dict:
    extra = dict(row.get("extra") or {})
    for field in EXTRA_CANONICAL_FIELDS:
        value = row.get(field)
        if value not in (None, ""):
            extra[field] = str(value)
    return extra


def _create_staging_sql(name: str) -> str:
    return f"""
        CREATE UNLOGGED TABLE {name} (
            brand_id BIGINT NOT NULL,
            party_id BIGINT NOT NULL,
            product_id BIGINT NOT NULL,
            date_id BIGINT NOT NULL,
            bill_date DATE NOT NULL,
            season_id BIGINT NULL,
            bill_no VARCHAR(64) NOT NULL,
            quantity INTEGER NOT NULL,
            unit_mrp NUMERIC(12, 2) NULL,
            mrp_value NUMERIC(14, 2) NULL,
            item_rate NUMERIC(12, 2) NULL,
            net_value NUMERIC(14, 2) NOT NULL,
            tax_amount NUMERIC(14, 2) NULL,
            is_return BOOLEAN NOT NULL,
            extra JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            upload_batch_id BIGINT NOT NULL,
            source_row_no INTEGER NULL
        )
    """


def load_register_batch(batch, rows: list[dict], spec: RegisterSpec) -> list[dict]:
    """Loads validated rows -- each already carrying party_id and
    product_id -- into spec.table, replacing whole bills. Returns one summary
    per bill, stored on upload_batch.slices.

    A bill already loaded makes this an alteration of existing data, gated
    by ingestion.alter_existing_data and audited whether allowed or not,
    exactly as fact_sales replacements are (ADR-0003). Everything --
    partitions, staging, delete and insert -- is one transaction.
    """
    if not rows:
        return []

    default_brand_id = batch.brand_id
    documents = {(_row_brand_id(r, default_brand_id), r["party_id"], r["bill_no"]) for r in rows}

    conflicts = find_conflicting_bills(spec, documents)
    if conflicts:
        _audit_and_require_permission(
            batch.uploaded_by,
            batch.brand,
            batch,
            DataAlterationAudit.Action.REPLACE,
            {"table": spec.table, "bills": conflicts},
            len(conflicts),
        )

    date_ids = dimension_resolver.resolve_calendar_dates(rows, date_field=spec.date_column)
    season_ids = dimension_resolver.resolve_seasons(rows)

    partitions = {(_row_brand_id(r, default_brand_id), fy_start_year(r["bill_date"])) for r in rows}
    for brand_id, start_year in partitions:
        ensure_financial_year_partition(
            brand_id, start_year, table=spec.table, range_column=spec.date_column
        )

    staging = f"staging_{spec.table}_batch_{batch.batch_id}"
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(_create_staging_sql(staging))
            with cursor.copy(f"COPY {staging} ({', '.join(COLUMNS)}) FROM STDIN") as copy:
                for row in rows:
                    copy.write_row(
                        _staging_row(row, default_brand_id, batch.batch_id, date_ids, season_ids)
                    )
            cursor.execute(
                f"""
                DELETE FROM {spec.table} t
                USING (SELECT DISTINCT brand_id, party_id, bill_no FROM {staging}) d
                WHERE t.brand_id = d.brand_id AND t.party_id = d.party_id
                  AND t.bill_no = d.bill_no
                """
            )
            cursor.execute(
                f"INSERT INTO {spec.table} ({', '.join(COLUMNS)}) "
                f"SELECT {', '.join(COLUMNS)} FROM {staging}"
            )
            cursor.execute(f"DROP TABLE {staging}")

    counts: dict[tuple, int] = {}
    for row in rows:
        key = (_row_brand_id(row, default_brand_id), row["party_id"], row["bill_no"])
        counts[key] = counts.get(key, 0) + 1
    return [
        {"table": spec.table, "brand_id": b, "party_id": p, "bill_no": n, "row_count": c}
        for (b, p, n), c in sorted(counts.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2]))
    ]
