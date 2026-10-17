import pytest

from apps.ingestion.derivations import (
    DerivationError,
    apply_derived_fields,
    apply_store_identity_overrides,
    financial_year_from_month_text,
)

KRAUS_OVERRIDES = {
    "KRA-1": "PANKH",
    "KRA-2": "DAFTARI TEXTILES PVT LTD",
    "KRA-3": "THE BOMBAY FASHION",
}


def test_financial_year_from_month_text_jan_to_mar_belongs_to_prior_calendar_year():
    assert financial_year_from_month_text("JANUARY- 2026") == "25-26"
    assert financial_year_from_month_text("FEBRUARY- 2026") == "25-26"
    assert financial_year_from_month_text("MARCH- 2026") == "25-26"


def test_financial_year_from_month_text_apr_to_dec_starts_that_calendar_year():
    assert financial_year_from_month_text("APRIL- 2026") == "26-27"
    assert financial_year_from_month_text("DECEMBER- 2026") == "26-27"


def test_financial_year_from_month_text_rejects_garbage():
    with pytest.raises(DerivationError):
        financial_year_from_month_text("not a month at all")


def test_apply_derived_fields_fills_missing_financial_year_for_pepe():
    validation_rules = {
        "derived_fields": {"financial_year": {"derived_from": "MONTH"}},
    }
    row = {"month": "JANUARY- 2026"}

    result = apply_derived_fields(row, validation_rules)

    assert result["financial_year"] == "25-26"


def test_apply_derived_fields_never_overrides_a_directly_supplied_value():
    validation_rules = {
        "derived_fields": {"financial_year": {"derived_from": "MONTH"}},
    }
    row = {"month": "JANUARY- 2026", "financial_year": "23-24"}

    result = apply_derived_fields(row, validation_rules)

    assert result["financial_year"] == "23-24"


def test_apply_derived_fields_is_a_noop_without_a_derived_fields_section():
    row = {"month": "JANUARY- 2026"}

    result = apply_derived_fields(row, validation_rules={})

    assert "financial_year" not in result


def test_store_identity_overrides_leaves_a_correctly_shaped_row_untouched():
    """The original Kraus file shape: STORE CODE already holds the real
    KRA-x code, STORE NAME already holds the real name."""
    row = {"store_code": "KRA-1", "store_name": "PANKH"}

    result = apply_store_identity_overrides(row, {"store_identity_overrides": KRAUS_OVERRIDES})

    assert result == {"store_code": "KRA-1", "store_name": "PANKH"}


def test_store_identity_overrides_corrects_a_swapped_row():
    """A later Kraus export shape: STORE NAME holds the KRA-x code, STORE
    CODE holds an unrelated per-row reference number -- must be corrected
    to the real (code, name) pair, discarding the reference number."""
    row = {"store_code": "0202-0016039", "store_name": "KRA-3"}

    result = apply_store_identity_overrides(row, {"store_identity_overrides": KRAUS_OVERRIDES})

    assert result["store_code"] == "KRA-3"
    assert result["store_name"] == "THE BOMBAY FASHION"


def test_store_identity_overrides_is_a_noop_for_a_row_matching_neither_side():
    row = {"store_code": "SOME-OTHER-CODE", "store_name": "SOME OTHER STORE"}

    result = apply_store_identity_overrides(row, {"store_identity_overrides": KRAUS_OVERRIDES})

    assert result == {"store_code": "SOME-OTHER-CODE", "store_name": "SOME OTHER STORE"}


def test_store_identity_overrides_is_a_noop_without_the_config_key():
    row = {"store_code": "0202-0016039", "store_name": "KRA-3"}

    result = apply_store_identity_overrides(row, validation_rules={})

    assert result == {"store_code": "0202-0016039", "store_name": "KRA-3"}


KRAUS_PATTERN_RULES = {
    "store_identity_overrides": KRAUS_OVERRIDES,
    "store_identity_code_pattern": r"^KRA-\d+$",
}


def test_store_identity_an_unknown_tier_code_becomes_one_store_not_hundreds():
    """store_identity_overrides is an allowlist, so a tier code it has not
    seen used to fall straight through -- which is how KRA-4/PAHNAWA
    fractured into a fake store per invoice. The pattern catches it: the
    code is used as store_code even with no name configured, so the rows
    collapse onto one correctly-keyed store."""
    rows = [
        {"store_code": "26-27/2(/239", "store_name": "KRA-9"},
        {"store_code": "0202-0030465", "store_name": "KRA-9"},
        {"store_code": "6265", "store_name": "KRA-9"},
    ]
    resolved = [apply_store_identity_overrides(r, KRAUS_PATTERN_RULES) for r in rows]

    assert {r["store_code"] for r in resolved} == {"KRA-9"}
    # No real name is anywhere in a swapped row, so the code stands in.
    assert {r["store_name"] for r in resolved} == {"KRA-9"}


def test_store_identity_a_known_code_still_wins_over_the_pattern():
    """The pattern is a fallback, never a replacement -- a configured name
    must still be applied."""
    row = {"store_code": "0202-0016039", "store_name": "KRA-3"}

    result = apply_store_identity_overrides(row, KRAUS_PATTERN_RULES)

    assert result == {"store_code": "KRA-3", "store_name": "THE BOMBAY FASHION"}


def test_store_identity_keeps_store_code_stable_when_a_name_is_added_later():
    """Why the fallback uses the code as store_code rather than leaving the
    invoice reference: store_code is what resolve_stores keys on, so adding
    the real name later updates the same store instead of moving the rows
    to a new one -- which is what duplicates on re-upload (see
    tests/test_kraus_reupload_duplication.py)."""
    swapped = {"store_code": "26-27/2(/239", "store_name": "KRA-9"}
    before = apply_store_identity_overrides(dict(swapped), KRAUS_PATTERN_RULES)

    later = apply_store_identity_overrides(
        dict(swapped),
        {
            "store_identity_overrides": {**KRAUS_OVERRIDES, "KRA-9": "SOME NEW SHOP"},
            "store_identity_code_pattern": r"^KRA-\d+$",
        },
    )

    assert before["store_code"] == later["store_code"] == "KRA-9"
    assert later["store_name"] == "SOME NEW SHOP"


def test_store_identity_pattern_does_not_touch_a_correctly_shaped_row():
    row = {"store_code": "KRA-9", "store_name": "SOME NEW SHOP"}

    result = apply_store_identity_overrides(row, KRAUS_PATTERN_RULES)

    assert result == {"store_code": "KRA-9", "store_name": "SOME NEW SHOP"}


def test_store_identity_without_a_pattern_configured_behaves_as_before():
    """Every other brand has no pattern, so nothing changes for them."""
    row = {"store_code": "0202-0016039", "store_name": "KRA-9"}

    result = apply_store_identity_overrides(row, {"store_identity_overrides": KRAUS_OVERRIDES})

    assert result == {"store_code": "0202-0016039", "store_name": "KRA-9"}
