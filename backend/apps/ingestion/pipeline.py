"""Orchestrates parse -> map -> validate -> (Day 6: load) for one upload
batch. run_pipeline's all-or-nothing gate (Phase A must fully pass for the
*entire* file before Phase B runs at all, per plan.md Day 5) is no longer
what the upload API actually uses in production -- see
apps.ingestion.tasks.process_upload_batch and apps.ingestion.backfill for
the load-good-report-bad behavior every upload gets today. run_pipeline
itself stays here, correct and tested, since it's still a reasonable
building block (e.g. the pipeline-level test suite exercises Phase A/B
mechanics through it directly) -- it just isn't wired to an HTTP endpoint
by itself anymore.

Row-level work is chunked at 100k rows per plan.md Day 5, even though the
whole file is necessarily read into memory in one shot first -- pandas has
no true streaming reader for Excel formats (only CSV supports chunksize).
"""

from dataclasses import dataclass, field

from apps.masterdata.models import DimBrand

from . import dimension_resolver, parsing, row_mapper
from .column_resolver import resolve_columns
from .derivations import apply_derived_fields, apply_store_identity_overrides
from .validation import IngestionError, validate_rows

CHUNK_SIZE = 100_000


@dataclass
class PipelineResult:
    ok: bool
    errors: list[IngestionError] = field(default_factory=list)
    rows: list[dict] | None = None  # only set when ok


@dataclass
class ParsedRows:
    canonical_rows: list[dict]
    errors: list[IngestionError]
    # Report-furniture rows dropped before validation (see
    # skip_row_when_blank in parse_map_validate). Counted, not discarded
    # silently, so a reconciliation can account for every source row.
    skipped: int = 0
    # Where the table was found and which of the file's own headers each
    # field was read from -- so an error can be reported the way the person
    # who must fix the file sees it: sheet, Excel row, column heading.
    sheet: str | None = None
    columns: dict[str, list[str]] = field(default_factory=dict)


def _brand_lookup(validation_rules: dict) -> list[tuple[str, str | None, dict]] | None:
    """Which brand each row belongs to, for files that carry several.

    Killer's ERP registers mix Killer (921 purchase lines) and Junior Killer
    (179) in one export, so the brand picked at upload cannot be the brand of
    every row. `brand_from` names the column to read and the exact values it
    may hold; a value outside that list is an error on the row, never
    quietly filed under the upload's brand. Resolved once per file, not per
    row.

    `brand_from` may also be a list of such rules, tried in order -- the
    first that recognises the row's value decides. A rule with "split"
    reads only the first part of the value before that separator: Pepe's
    sales invoice series, "SIPKS" out of "SIPKS/25-26/14".

    The client's rules (9 Dec): purchases by gender (Boys or Men); sales by
    invoice series (SIPS / SIPSR men, SIPKS / SIPKSR boys) -- which is not
    always the gender, since boys' goods are billed on men's invoices too.
    Each sheet's config lists its rule first, then gender and voucher type
    as fallbacks for a row the first does not recognise. Returns a list of
    (field, separator or None, {value: brand_id}).
    """
    brand_from = validation_rules.get("brand_from")
    if not brand_from:
        return None
    rules = brand_from if isinstance(brand_from, list) else [brand_from]
    codes = {code for rule in rules for code in rule["values"].values()}
    ids = dict(DimBrand.objects.filter(brand_code__in=codes).values_list("brand_code", "brand_id"))
    lookups = [
        (
            rule["field"],
            rule.get("split"),
            {_brand_key(raw): ids[code] for raw, code in rule["values"].items() if code in ids},
        )
        for rule in rules
    ]
    return lookups


def _brand_key(raw) -> str | None:
    return " ".join(str(raw).split()).upper() if raw not in (None, "") else None


def _assign_row_brand(canonical, coercion_errors, brand_from) -> None:
    for field_name, separator, ids_by_value in brand_from:
        value = canonical.get(field_name)
        if separator and value is not None:
            value = str(value).split(separator, 1)[0]
        brand_id = ids_by_value.get(_brand_key(value))
        if brand_id:
            canonical["brand_id"] = brand_id
            return

    # Worded for the person fixing the file: what the row says, and what it
    # may say instead.
    def label(name):
        return name.replace("_", " ").upper()

    seen = ", ".join(
        f"{label(name)} {canonical.get(name)!r}"
        if canonical.get(name) not in (None, "")
        else f"{label(name)} blank"
        for name, _, _ in brand_from
    )
    allowed = " or ".join(
        f"{label(name)} one of {', '.join(sorted(k for k in ids if k))}"
        for name, _, ids in brand_from
    )
    coercion_errors[brand_from[0][0]] = (
        f"not a brand this file can carry ({seen}) -- expected {allowed}"
    )


def _skip_by_value(canonical: dict, rules: list[dict]) -> bool:
    """skip_row_when: [{"field": ..., "contains" | "equals": ...}] -- rows
    that are real lines but carry nothing to load. Killer's freight lines
    carry COMPANY NAME "." exactly -- "equals", since "contains '.'" would
    match nearly every name. Pepe's cancelled vouchers
    ("Sales - Cancelled") keep their lines at quantity zero; loading them
    would add nothing but noise and a bill no one can find."""
    for rule in rules:
        value = canonical.get(rule["field"])
        if value is None:
            continue
        text = " ".join(str(value).split()).upper()
        if "equals" in rule and text == rule["equals"].upper():
            return True
        if "contains" in rule and rule["contains"].upper() in text:
            return True
    return False


def _header_names(config, field_name: str) -> str:
    return " / ".join(config.column_map.get(field_name, {}).get("source", [field_name]))


def parse_map_validate(brand, config, fileobj, filename: str) -> ParsedRows:
    """Phase A only: parse -> map -> coerce -> validate, with no DB writes
    and no all-or-nothing gate. Shared by run_pipeline (which gates Phase B
    on zero errors) and apps.ingestion.backfill (which instead loads
    whatever subset of rows has zero errors -- the latter is what every
    upload actually uses today, see this module's docstring).
    """
    rules = config.validation_rules
    derived_fields = rules.get("derived_fields", {})
    required_fields = rules.get("required_canonical_fields", [])
    # The headers each required field may go by -- what the sheet and
    # header row are found from. Derived fields are filled in later, so a
    # file need not carry them.
    required_aliases = [
        config.column_map[f]["source"]
        for f in required_fields
        if f not in derived_fields and f in config.column_map
    ]
    table = parsing.locate_table(
        fileobj,
        filename,
        required_aliases,
        sheet_name=rules.get("sheet_name"),
        header_row=int(rules.get("header_row", 0)),
    )
    headers, raw_rows = table.headers, table.rows
    # Report furniture: subtotal and grand-total rows the ERP export
    # interleaves with the real lines. Measured on Killer's registers: 420
    # "BILL NO. WISE TOTALS" rows plus a branch total and a grand total in
    # the sales register, and a grand total in the purchase register. They
    # carry quantities, so loading them double-counts -- the purchase file
    # sums to 44,010 units with its grand total and 22,005 without, the
    # sales file 99,432 against a true 24,858. A row is furniture when
    # EVERY listed field is blank, so a genuine line that is missing only
    # its EAN still reaches validation and the error report rather than
    # vanishing silently.
    skip_when_blank = config.validation_rules.get("skip_row_when_blank", [])
    skip_when_value = config.validation_rules.get("skip_row_when", [])
    brand_from = _brand_lookup(config.validation_rules)
    mapped, unmapped = resolve_columns(headers, config.column_map)

    missing_required = [f for f in required_fields if f not in mapped and f not in derived_fields]
    if missing_required:
        found = ", ".join(h for h in headers if not h.startswith("Unnamed"))[:400]
        where = (
            f"sheet {table.sheet!r} row {table.header_row + 1}"
            if table.sheet
            else (f"row {table.header_row + 1}")
        )
        return ParsedRows(
            canonical_rows=[],
            sheet=table.sheet,
            # Not in the file, so named by the headings it may go by.
            columns={f: config.column_map.get(f, {}).get("source", [f]) for f in missing_required},
            errors=[
                IngestionError(
                    0,
                    field_name,
                    None,
                    f"required column not found in file -- looked for "
                    f"{_header_names(config, field_name)} in the first "
                    f"{parsing.HEADER_SCAN_ROWS} rows of every sheet; {where} has: {found}",
                )
                for field_name in missing_required
            ],
        )

    canonical_rows: list[dict] = []
    all_errors: list[IngestionError] = []
    skipped = 0

    for chunk_start in range(0, len(raw_rows), CHUNK_SIZE):
        chunk_canonical = []
        for offset, raw_row in enumerate(raw_rows[chunk_start : chunk_start + CHUNK_SIZE]):
            canonical, extra, coercion_errors = row_mapper.build_canonical_row(
                raw_row, mapped, unmapped, config.column_map
            )
            if skip_when_blank and all(canonical.get(f) in (None, "") for f in skip_when_blank):
                skipped += 1
                continue
            if skip_when_value and _skip_by_value(canonical, skip_when_value):
                skipped += 1
                continue
            # The row number as Excel shows it, so an error can be found in
            # the file: header_row is 0-based and the first data row sits
            # just below it. Excel keeps blank rows, so nothing shifts.
            canonical["_row_no"] = table.header_row + 2 + chunk_start + offset
            if brand_from:
                _assign_row_brand(canonical, coercion_errors, brand_from)
            canonical["_coercion_errors"] = coercion_errors
            canonical["extra"] = extra
            canonical = apply_derived_fields(canonical, config.validation_rules)
            canonical = apply_store_identity_overrides(canonical, config.validation_rules)
            if canonical.get("quantity") is not None:
                mrp_value = canonical.get("mrp_value")
                # A return can also show up as a positive quantity with a
                # negative mrp_value (see validation.py) -- money sign is
                # what actually signals a return in that convention.
                canonical["is_return"] = canonical["quantity"] < 0 or (
                    mrp_value is not None and mrp_value < 0
                )
            chunk_canonical.append(canonical)

        all_errors.extend(
            validate_rows(
                chunk_canonical,
                config.column_map,
                config.validation_rules,
                document_type=config.document_type,
            )
        )
        canonical_rows.extend(chunk_canonical)

    return ParsedRows(
        canonical_rows=canonical_rows,
        errors=all_errors,
        skipped=skipped,
        sheet=table.sheet,
        columns=mapped,
    )


def run_pipeline(brand, config, fileobj, filename: str) -> PipelineResult:
    parsed = parse_map_validate(brand, config, fileobj, filename)
    if parsed.errors:
        return PipelineResult(ok=False, errors=parsed.errors)

    canonical_rows = parsed.canonical_rows
    store_ids = dimension_resolver.resolve_stores(brand, canonical_rows)
    product_ids = dimension_resolver.resolve_products(brand, canonical_rows)
    for row in canonical_rows:
        row["store_id"] = store_ids[row["store_code"]]
        row["product_id"] = product_ids[row["barcode"]]

    return PipelineResult(ok=True, rows=canonical_rows)
