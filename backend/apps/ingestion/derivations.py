"""Derived-field exceptions to "never derive, always trust as supplied" --
Pepe's financial_year (docs/schema.md, confirmed 2026-07-05) and Kraus's
unit_mrp (confirmed 2026-07-18: Kraus's source file has no per-unit MRP
column at all, only a line-total MRP and quantity). A new derived field
is a deliberate, reviewed code addition here, not a config-only change:
unlike ordinary column routing, a derivation is a business rule about how
to compute a value, not just where to find it. Dispatch is by canonical
field name -- each derivable field has exactly one derivation rule, never
several competing ones a config would need to pick between.
"""

import re
from decimal import Decimal

MONTH_NAME_TO_NUMBER = {
    "JANUARY": 1,
    "FEBRUARY": 2,
    "MARCH": 3,
    "APRIL": 4,
    "MAY": 5,
    "JUNE": 6,
    "JULY": 7,
    "AUGUST": 8,
    "SEPTEMBER": 9,
    "OCTOBER": 10,
    "NOVEMBER": 11,
    "DECEMBER": 12,
}

MONTH_YEAR_RE = re.compile(r"([A-Za-z]+)\s*-?\s*(\d{4})")


class DerivationError(Exception):
    pass


def financial_year_from_month_text(month_text: str) -> str:
    """'JANUARY- 2026' -> '25-26' (Apr-Mar FY, matching Killer's supplied
    string format so both brands' financial_year values are directly
    comparable in filters/trends)."""
    match = MONTH_YEAR_RE.search(month_text.upper())
    if not match:
        raise DerivationError(f"cannot parse month/year from {month_text!r}")
    month_name, year_str = match.group(1), match.group(2)
    month_no = MONTH_NAME_TO_NUMBER.get(month_name)
    if month_no is None:
        raise DerivationError(f"unrecognized month name in {month_text!r}")
    year = int(year_str)
    start_year = year if month_no >= 4 else year - 1
    return f"{start_year % 100:02d}-{(start_year + 1) % 100:02d}"


def unit_mrp_from_mrp_and_quantity(row: dict) -> Decimal | None:
    """Kraus has no per-unit MRP column in its source file, only a line-
    total MRP and quantity (confirmed 2026-07-18) -- unit_mrp = mrp_value
    / quantity, the field's literal meaning, with no other source to
    trust instead. abs() handles return rows (quantity and mrp_value both
    negative; the per-unit price itself is still positive)."""
    mrp_value = row.get("mrp_value")
    quantity = row.get("quantity")
    if mrp_value is None or not quantity:
        return None
    return abs(mrp_value / quantity)


def mrp_value_from_unit_mrp_and_quantity(row: dict) -> Decimal | None:
    """The inverse of the Kraus case. ERP billing registers give MRP per
    unit and a quantity, but no line-total MRP, and the client's Purchase
    card asks for an MRP Amount. Verified on Killer's purchase register
    before deriving it: MRP is constant for every one of its 1,084 EANs, and
    quantity x RATE reproduces GROSS AMOUNT on all 1,100 lines, so MRP and
    RATE are both per-unit figures. The sign follows quantity, so a return
    line gets a negative MRP value like the rest of its money."""
    unit_mrp = row.get("unit_mrp")
    quantity = row.get("quantity")
    if unit_mrp is None or quantity is None:
        return None
    return (unit_mrp * quantity).quantize(Decimal("0.01"))


def tax_amount_from_components(row: dict, components: list[str]) -> Decimal | None:
    """Total tax on a line whose register splits it across columns.

    Killer's sales register carries TAX-1 on retailer lines, TAX-3 on every
    line, and TAX-2 on none -- an intra-state line pays two halves, an inter-
    state one pays one. The mapper takes the first non-blank source for a
    field, so mapping all three to tax_amount would silently keep only one
    half on most lines. Summing whatever is present is right for both.
    Verified on the real file: GROSS + the three taxes equals NET on every
    line except one per bill, where the ERP rounds the bill to the rupee.
    """
    values = [row.get(c) for c in components]
    present = [v for v in values if v is not None]
    if not present:
        return None
    return sum(present, Decimal("0"))


def apply_store_identity_overrides(canonical_row: dict, validation_rules: dict) -> dict:
    """Corrects store_code/store_name for brands whose export swaps which
    raw column holds the true, durable per-store code between files.

    Kraus is the case this exists for: some of its exports put the KRA-x
    tier code under STORE NAME and an unrelated per-row reference number
    under STORE CODE. Taking STORE CODE at face value there turns one
    physical shop into hundreds of fake per-invoice ones.

    Whichever of the two mapped values matches a known code in
    store_identity_overrides becomes store_code, and the config's name
    for it becomes store_name -- regardless of which raw column either
    value came from.

    store_identity_code_pattern then catches the codes the table does NOT
    know yet. The table is an allowlist, so without this an unseen tier
    code falls straight through and fractures exactly as before -- which
    is what happened when KRA-4/PAHNAWA first appeared. A value matching
    the pattern is a tier code wherever it sits, so it is used as
    store_code even when no name is configured for it, and stands in as
    store_name until someone supplies the real one. That degrades to one
    correctly-keyed store with an ugly name, instead of hundreds of fake
    ones, and keeps store_code stable so adding the real name later never
    moves the store (which is what would otherwise duplicate rows on a
    re-upload -- see tests/test_kraus_reupload_duplication.py).

    Mutates and returns canonical_row.
    """
    overrides = validation_rules.get("store_identity_overrides")
    if not overrides:
        return canonical_row

    code, name = canonical_row.get("store_code"), canonical_row.get("store_name")
    if code in overrides:
        canonical_row["store_name"] = overrides[code]
        return canonical_row
    if name in overrides:
        canonical_row["store_code"] = name
        canonical_row["store_name"] = overrides[name]
        return canonical_row

    pattern = validation_rules.get("store_identity_code_pattern")
    if pattern and name and re.fullmatch(pattern, str(name).strip()):
        # Swapped columns, tier code not in the table yet.
        canonical_row["store_code"] = str(name).strip()
        canonical_row["store_name"] = str(name).strip()
    return canonical_row


def apply_derived_fields(canonical_row: dict, validation_rules: dict) -> dict:
    """Fills in any field declared under validation_rules.derived_fields that
    the brand didn't supply directly. Mutates and returns canonical_row."""
    for field_name, spec in validation_rules.get("derived_fields", {}).items():
        if canonical_row.get(field_name):
            continue  # brand actually supplied it; never override

        if field_name == "unit_mrp":
            canonical_row[field_name] = unit_mrp_from_mrp_and_quantity(canonical_row)
            continue
        if field_name == "mrp_value":
            canonical_row[field_name] = mrp_value_from_unit_mrp_and_quantity(canonical_row)
            continue
        if field_name == "tax_amount":
            canonical_row[field_name] = tax_amount_from_components(
                canonical_row, spec.get("components", [])
            )
            continue

        source_field = spec.get("derived_from", "").lower()
        source_value = canonical_row.get(source_field)
        if not source_value:
            continue  # surfaces as a missing-required-field error downstream
        try:
            canonical_row[field_name] = financial_year_from_month_text(source_value)
        except DerivationError:
            canonical_row[field_name] = None
    return canonical_row
