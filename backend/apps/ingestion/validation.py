"""Phase A: pure validation over already-coerced canonical rows -- no DB
writes. If this fails, nothing downstream runs (dimension resolution is
Phase B and only starts once every row here passes; see ADR-0002 for why
"nothing loaded" must include not creating orphan dim_store/dim_product
rows from a batch that ultimately fails).

Zero-quantity and zero-MRP rows are rejected here as Phase 1 data-quality
issues (the open "zero-value/GWP rows" item from the brief) rather than
silently accepted -- revisit once the client shares real GWP examples.

Deliberately NOT checked: mrp_value == unit_mrp * quantity. Verified against
a genuine 1000-row slice of the real Killer file (not just hand-built
fixtures) and it fails on ~7% of real, legitimate rows -- MRP SALE VALUE
sometimes reflects a different reference basis than the current MRP column
(most likely EOSS/scheme pricing). This was never a frozen requirement, just
an inference from the plan's "compute mrp_value" wording; real data overrode
it. mrp_value/net_value/discount_value are trusted as directly supplied.
"""

from dataclasses import dataclass
from typing import Any

from apps.masterdata.models import DocumentType

# ERP billing registers -- what moved, line by line, against a bill.
REGISTER_TYPES = {DocumentType.PRIMARY_PURCHASE, DocumentType.SECONDARY_SALES}


@dataclass
class IngestionError:
    row_no: int
    field: str
    value: Any
    reason: str


def validate_rows(
    canonical_rows: list[dict],
    column_map: dict,
    validation_rules: dict,
    document_type: str = DocumentType.TERTIARY_SALES,
) -> list[IngestionError]:
    """Checks every document shares -- coercion failures and required
    fields -- then the rules for that kind of document.

    The rules differ because the documents mean different things. Sell-
    through rejects zero quantity as a data-quality smell; on a purchase
    register a zero is a legitimate line, and on the variance report it is
    the very case being measured. Applying the sales rules to a register
    would throw away exactly the rows Phase 2 exists to show. document_type
    defaults to tertiary sales, so every Phase 1 caller is unaffected.
    """
    errors: list[IngestionError] = []
    required_fields = validation_rules.get("required_canonical_fields", list(column_map.keys()))
    tolerance_pct = float(validation_rules.get("discount_pct_tolerance_pct", 2.0))

    for row in canonical_rows:
        row_no = row["_row_no"]

        for field, message in row.get("_coercion_errors", {}).items():
            errors.append(IngestionError(row_no, field, None, message))

        for field in required_fields:
            if row.get(field) in (None, ""):
                errors.append(IngestionError(row_no, field, None, "required field is missing"))

        if document_type == DocumentType.TERTIARY_SALES:
            errors.extend(_tertiary_sales_errors(row, row_no, tolerance_pct))
        elif document_type in REGISTER_TYPES:
            errors.extend(_register_errors(row, row_no))
        elif document_type == DocumentType.ORDER:
            errors.extend(_order_errors(row, row_no))
        # Closing stock gets its own rules when it is built; until then it
        # carries the shared checks.

    return errors


def _order_errors(row: dict, row_no: int) -> list[IngestionError]:
    """An order line asks for something. A zero or negative quantity asks
    for nothing -- unlike a register, where zero is a real line -- so it is
    reported rather than loaded as an order that cannot be short."""
    quantity = row.get("quantity")
    if quantity is not None and quantity <= 0:
        return [IngestionError(row_no, "quantity", quantity, "an order quantity must be positive")]
    return []


def _register_errors(row: dict, row_no: int) -> list[IngestionError]:
    """Rules for an ERP billing register, set from the real files rather
    than borrowed from sales.

    Measured on Killer's 15-30 Oct registers (1,100 purchase lines, 16,805
    sales lines): no zero quantities and no zero MRP occur, but neither is
    rejected -- a zero is a meaningful line here, not noise. All 322 return
    lines carry a negative quantity AND a negative net amount together, and
    no line pairs a negative quantity with a positive net. That one pairing
    is therefore the only sign rule: it has no legitimate example, the same
    reasoning ADR-0004 used for sales.
    """
    quantity = row.get("quantity")
    net_value = row.get("net_value")
    if quantity is not None and net_value is not None and quantity < 0 and net_value > 0:
        return [
            IngestionError(
                row_no,
                "net_value",
                net_value,
                "positive net amount on a return line (quantity < 0); expected negative",
            )
        ]
    return []


def _tertiary_sales_errors(row: dict, row_no: int, tolerance_pct: float) -> list[IngestionError]:
    """The Phase 1 sell-through rules, unchanged."""
    errors: list[IngestionError] = []
    quantity = row.get("quantity")
    unit_mrp = row.get("unit_mrp")
    mrp_value = row.get("mrp_value")
    net_value = row.get("net_value")

    if quantity == 0:
        errors.append(
            IngestionError(
                row_no,
                "quantity",
                quantity,
                "zero quantity is not supported in Phase 1 (possible GWP/data-quality row)",
            )
        )
    if unit_mrp == 0:
        errors.append(
            IngestionError(
                row_no,
                "unit_mrp",
                unit_mrp,
                "zero MRP is not supported in Phase 1 (possible GWP/data-quality row)",
            )
        )

    # discount_value and net_value are both deliberately excluded from
    # this check now. Verified against the complete real Killer file
    # (not just the ~10k-row Day 0 sample), production data has THREE
    # legitimate sign patterns, not one: (1) the original convention --
    # quantity/mrp_value/net_value all negative for a return; (2) a
    # second real return convention -- quantity stays positive but
    # mrp_value (and net_value) go negative; (3) a normal sale where a
    # flat scheme/coupon discount exceeds the item's mrp_value, making
    # net_value negative while mrp_value stays positive (net_value =
    # mrp_value - discount_value, and discount_value can exceed
    # mrp_value). So only quantity and mrp_value together decide
    # is_return; net_value's sign is never checked against it. The one
    # sign combination with no legitimate real-data match: a negative
    # quantity with a positive mrp_value.
    if quantity is not None and mrp_value is not None:
        if quantity < 0 and mrp_value > 0:
            errors.append(
                IngestionError(
                    row_no,
                    "mrp_value",
                    mrp_value,
                    "positive value on a return row (quantity < 0); expected non-positive",
                )
            )

    if mrp_value and net_value is not None:
        computed_discount_pct = (1 - (net_value / mrp_value)) * 100
        supplied_pct = row.get("supplied_discount_pct")
        if supplied_pct is not None and abs(computed_discount_pct - supplied_pct) > tolerance_pct:
            errors.append(
                IngestionError(
                    row_no,
                    "supplied_discount_pct",
                    supplied_pct,
                    f"supplied discount% differs from computed ({computed_discount_pct:.2f}%) "
                    f"by more than {tolerance_pct}%",
                )
            )

    return errors
