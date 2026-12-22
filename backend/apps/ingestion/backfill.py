"""Load-good-report-bad ingestion (originally built for one-time historical
backfill, plan.md Day 12: "load real historical files per brand" -- see
ADR-0005 for that history). Confirmed loading the actual production Killer
file: 11,760 of 748,161 rows (1.6%) had genuine data-quality issues, and
blocking the *entire* load on every row being perfect first would withhold
revenue history the client already has elsewhere for an indefinite
correction cycle. So this module parses+validates the whole file (the
same Phase A used everywhere else), loads every row that passes, and
reports every row that doesn't in one CSV -- nothing is silently dropped,
it's just reported instead of blocking the rest.

`process_upload_batch` (apps.ingestion.tasks) now uses this for every
upload, not just backfill -- ADR-0005 originally scoped this to a
Super-Admin-only /backfill/ endpoint, kept separate from the regular
/uploads/ endpoint's all-or-nothing behavior; that scoping decision was
later reversed (any bad row was rejecting entire real files with only a
handful of bad rows in them, which wasn't the intended day-to-day
experience). `run_pipeline` in pipeline.py -- the original all-or-nothing
gate -- still exists and is still tested/used directly by pipeline-level
tests, it's just no longer what the upload endpoints call.
"""

import io
import logging
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone

from apps.analytics import cache as analytics_cache
from apps.analytics.materialized_views import refresh_all
from apps.masterdata.models import DimBrand, DocumentType, PartyType

from . import dimension_resolver, storage
from .dimension_resolver import normalize_party_name
from .error_report import build_error_report_csv, summarize_errors
from .loader import DataAlterationNotPermitted, load_batch
from .models import UploadBatch
from .order_loader import load_order_batch
from .pipeline import parse_map_validate
from .register_loader import load_register_batch, spec_for
from .validation import IngestionError

logger = logging.getLogger(__name__)


@dataclass
class BackfillResult:
    valid_rows: list[dict]
    errors: list[IngestionError]
    total_rows: int
    skipped: int = 0
    sheet: str | None = None
    columns: dict = field(default_factory=dict)


def run_backfill_pipeline(brand, config, fileobj, filename: str) -> BackfillResult:
    parsed = parse_map_validate(brand, config, fileobj, filename)
    bad_row_nos = {error.row_no for error in parsed.errors}
    valid_rows = [row for row in parsed.canonical_rows if row["_row_no"] not in bad_row_nos]

    if valid_rows:
        spec = spec_for(config.document_type)
        if config.document_type == DocumentType.ORDER:
            # An order is placed by the retailer the sales register bills.
            _resolve_register_dimensions(brand, PartyType.RETAILER, valid_rows)
        elif spec is None:
            store_ids = dimension_resolver.resolve_stores(brand, valid_rows)
            product_ids = dimension_resolver.resolve_products(brand, valid_rows)
            for row in valid_rows:
                row["store_id"] = store_ids[row["store_code"]]
                row["product_id"] = product_ids[row["barcode"]]
        else:
            for document_type, rows in route_register_rows(config, valid_rows).items():
                _resolve_register_dimensions(brand, spec_for(document_type).party_type, rows)

    return BackfillResult(
        valid_rows=valid_rows,
        errors=parsed.errors,
        total_rows=len(parsed.canonical_rows),
        skipped=parsed.skipped,
        sheet=parsed.sheet,
        columns=parsed.columns,
    )


# Fields whose sign flips when a line is re-read from the other side of the
# trade. Per-unit prices (unit_mrp, item_rate) are prices, not movements, and
# stay positive.
_MOVEMENT_FIELDS = ("quantity", "net_value", "mrp_value", "tax_amount", "tax_1", "tax_2", "tax_3")


def route_register_rows(config, rows: list[dict]) -> dict[str, list[dict]]:
    """Which fact table each line of a register belongs in.

    Normally all of them go to the config's own table. The exception is a
    sales register that also records goods sent back to the brand: Killer's
    "SALE & PURCHASE RETURN" export carries bill R-16, 555 lines and 676
    units addressed to Kewal Kiran, alongside its sales to retailers. That
    is a purchase return -- primary-tier movement -- and counting it as a
    sale to a retailer called Kewal Kiran would inflate secondary sales.

    Such lines are routed to fact_purchase and negated. The sales register
    counts goods leaving Soul India as positive; the purchase table counts
    goods arriving as positive, and Pepe's purchase sheet already records
    its returns as negative. Flipping the sign puts both brands on one
    convention. Matching is on the party, which is what makes a line a
    purchase return; the client's own description ("negative means purchase
    return") does not fit his file -- the negative lines there are retailers
    returning goods, on GSR bills, and they stay in this table.

    Each row is tagged with _document_type so the loader knows its table.
    """
    rule = config.validation_rules.get("supplier_returns") or {}
    needles = [n.upper() for n in rule.get("party_contains", [])]
    routed: dict[str, list[dict]] = {}
    for row in rows:
        name = normalize_party_name(row.get("party_name")) or ""
        if needles and any(n in name for n in needles):
            for field in _MOVEMENT_FIELDS:
                if row.get(field) is not None:
                    row[field] = -row[field]
            row["is_return"] = True
            row["route"] = "purchase_return_from_sales_register"
            document_type = DocumentType.PRIMARY_PURCHASE
        else:
            document_type = config.document_type
        row["_document_type"] = document_type
        routed.setdefault(document_type, []).append(row)
    return routed


def _load_registers(batch, rows: list[dict]) -> list[dict]:
    """Load each routed group into its own table, as one unit: a file whose
    purchase returns loaded but whose sales did not would be worse than a
    file that did not load at all."""
    by_type: dict[str, list[dict]] = {}
    for row in rows:
        by_type.setdefault(row["_document_type"], []).append(row)
    slices: list[dict] = []
    with transaction.atomic():
        for document_type, group in by_type.items():
            slices.extend(load_register_batch(batch, group, spec_for(document_type)))
    return slices


def _resolve_register_dimensions(brand, party_type, rows: list[dict]) -> None:
    """Parties and products for a register or an order sheet, resolved
    per brand.

    Parties and products are both brand-scoped, and a register can carry
    several brands at once. A row's own brand_id wins; rows without one
    belong to the upload's brand.
    """
    by_brand: dict[int, list[dict]] = {}
    for row in rows:
        by_brand.setdefault(row.get("brand_id") or brand.brand_id, []).append(row)

    brands = {b.brand_id: b for b in DimBrand.objects.filter(brand_id__in=by_brand)}
    for brand_id, brand_rows in by_brand.items():
        row_brand = brands[brand_id]
        party_ids = dimension_resolver.resolve_parties(row_brand, party_type, brand_rows)
        product_ids = dimension_resolver.resolve_products(row_brand, brand_rows)
        for row in brand_rows:
            row["brand_id"] = brand_id
            row["party_id"] = party_ids[normalize_party_name(row["party_name"])]
            row["product_id"] = product_ids[row["barcode"]]


def execute_backfill(batch: UploadBatch) -> BackfillResult:
    """Shared orchestration for the backfill_historical management command
    and both the regular /uploads/ and Super-Admin-only /backfill/ API
    endpoints (via apps.ingestion.tasks.process_upload_batch): parse+
    validate the raw file already sitting at batch.object_key, load
    whatever rows pass, and leave the batch's status/row_count/error_count/
    error_report_key/slices fully reflecting the outcome either way.
    Callers only need to create the batch (with the raw file already
    stored) and interpret the result.

    A permission rejection (ADR-0003 -- this batch would replace/touch a
    slice that already has data, and the uploader lacks
    ingestion.alter_existing_data) is handled here, not re-raised: it's an
    expected, clean outcome, not a system error.
    """
    raw_bytes = storage.get(batch.object_key).read()

    with transaction.atomic():
        result = run_backfill_pipeline(
            batch.brand, batch.config, io.BytesIO(raw_bytes), batch.file_name
        )

    report_key = None
    if result.errors:
        report_key = f"error-reports/{batch.batch_id}.csv"
        storage.put(
            report_key,
            io.BytesIO(build_error_report_csv(result.errors, result.sheet, result.columns)),
            content_type="text/csv",
        )
    # Saved with whichever outcome below; shown on the Upload page.
    batch.error_summary = summarize_errors(result.errors, result.sheet, result.columns)

    if not result.valid_rows:
        batch.status = UploadBatch.Status.FAILED
        batch.error_count = len(result.errors)
        batch.error_report_key = report_key
        batch.finished_at = timezone.now()
        batch.save(
            update_fields=[
                "status",
                "error_count",
                "error_report_key",
                "error_summary",
                "finished_at",
            ]
        )
        return result

    document_type = batch.config.document_type
    spec = spec_for(document_type)
    is_order = document_type == DocumentType.ORDER
    try:
        if is_order:
            slices = load_order_batch(batch, result.valid_rows)
        elif spec is None:
            slices = load_batch(batch, result.valid_rows)
        else:
            slices = _load_registers(batch, result.valid_rows)
    except DataAlterationNotPermitted as exc:
        batch.status = UploadBatch.Status.FAILED
        batch.failure_reason = str(exc)
        batch.error_count = len(result.errors)
        batch.error_report_key = report_key
        batch.finished_at = timezone.now()
        batch.save(
            update_fields=[
                "status",
                "failure_reason",
                "error_count",
                "error_report_key",
                "error_summary",
                "finished_at",
            ]
        )
        return result

    # The materialized views are all built over fact_sales; a register load
    # changes none of them, and refreshing all five concurrently is the
    # slowest step of a load. The cache is still busted, since the Dashboard
    # sections for these tiers read live and are cached per brand.
    if spec is None and not is_order:
        refresh_all()
    # Every brand the file actually touched, not just the one picked at
    # upload -- a Killer register also changes Junior Killer's numbers, and
    # busting only Killer would leave Junior Killer's dashboard stale.
    for brand_id in {r.get("brand_id") or batch.brand_id for r in result.valid_rows}:
        analytics_cache.bust(brand_id)

    # LOADED (not a new status) -- row_count/error_count together tell the
    # whole story: this is the same "batch" the regular API's serializer
    # already exposes, just with error_count > 0 meaning "N rows skipped,
    # reported" instead of the regular path's implicit "0, because any
    # error would have failed the whole batch."
    batch.status = UploadBatch.Status.LOADED
    batch.row_count = len(result.valid_rows)
    batch.error_count = len(result.errors)
    batch.error_report_key = report_key
    batch.slices = slices
    batch.finished_at = timezone.now()
    batch.save(
        update_fields=[
            "status",
            "row_count",
            "error_count",
            "error_report_key",
            "error_summary",
            "slices",
            "finished_at",
        ]
    )
    logger.info(
        "batch #%s: backfill loaded %d/%d row(s) across %d slice(s), %d rejected",
        batch.batch_id,
        len(result.valid_rows),
        result.total_rows,
        len(slices),
        len(result.errors),
    )
    return result
