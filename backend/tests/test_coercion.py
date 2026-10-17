from datetime import date, datetime
from decimal import Decimal

import pytest

from apps.ingestion import coercion


def test_is_blank():
    assert coercion.is_blank(None)
    assert coercion.is_blank("")
    assert coercion.is_blank("   ")
    assert coercion.is_blank(float("nan"))
    assert not coercion.is_blank(0)
    assert not coercion.is_blank("0")
    assert not coercion.is_blank("x")


def test_to_str_collapses_whole_number_floats_to_avoid_trailing_dot_zero():
    assert coercion.to_str(32.0) == "32"
    assert coercion.to_str("  M  ") == "M"
    assert coercion.to_str(6045) == "6045"


def test_to_barcode_handles_float_and_scientific_and_dotzero_text():
    assert coercion.to_barcode(8905646747185.0) == "8905646747185"
    assert coercion.to_barcode("8905646747185.0") == "8905646747185"
    assert coercion.to_barcode("8905646747185") == "8905646747185"


def test_to_excel_date_from_python_date_and_datetime():
    assert coercion.to_excel_date(date(2023, 4, 5)) == date(2023, 4, 5)
    assert coercion.to_excel_date(datetime(2023, 4, 5, 10, 30)) == date(2023, 4, 5)


def test_to_excel_date_from_raw_serial_number():
    # 45017 is 2023-04-01 -- confirmed against the real Killer file (Day 0).
    assert coercion.to_excel_date(45017) == date(2023, 4, 1)
    assert coercion.to_excel_date(45017.0) == date(2023, 4, 1)


def test_to_excel_date_from_numeric_string_serial():
    # CSV has no native date type -- a serial arrives as plain text.
    assert coercion.to_excel_date("45017") == date(2023, 4, 1)


def test_to_excel_date_from_calendar_date_string():
    assert coercion.to_excel_date("2023-04-05") == date(2023, 4, 5)


def test_to_excel_date_reads_dd_mm_yyyy_strings_day_first():
    """Kraus's real exports mix proper datetimes with DD-MM-YYYY strings in
    the same column. pandas defaults to month-first, which parses
    "01-09-2026" as 9 January -- silently wrong for the first twelve days
    of any month, and correct from the 13th onward, so the corruption
    hides inside data that otherwise looks healthy.

    Measured across the real files: 108 rows prove day-first (a first
    component above 12, unparseable any other way) and none prove
    month-first."""
    assert coercion.to_excel_date("01-09-2026") == date(2026, 9, 1)
    assert coercion.to_excel_date("12-09-2026") == date(2026, 9, 12)
    assert coercion.to_excel_date("05-09-2026") == date(2026, 9, 5)
    # Unambiguous either way -- pinned so the flag can't silently flip back.
    assert coercion.to_excel_date("15-09-2026") == date(2026, 9, 15)
    assert coercion.to_excel_date("31-12-2026") == date(2026, 12, 31)


def test_to_excel_date_leaves_iso_strings_alone():
    """dayfirst only disambiguates DD-MM vs MM-DD; an ISO date has no
    ambiguity to resolve and must be unaffected."""
    assert coercion.to_excel_date("2026-09-01") == date(2026, 9, 1)
    assert coercion.to_excel_date("2026-12-31") == date(2026, 12, 31)


def test_to_excel_date_rejects_garbage():
    with pytest.raises(coercion.CoercionError):
        coercion.to_excel_date("not-a-date")


def test_to_decimal_quantizes_to_two_places():
    assert coercion.to_decimal(1399) == Decimal("1399.00")
    assert coercion.to_decimal("2124.5") == Decimal("2124.50")
    assert coercion.to_decimal(2099.03) == Decimal("2099.03")


def test_to_decimal_rejects_garbage():
    with pytest.raises(coercion.CoercionError):
        coercion.to_decimal("not-a-number")


def test_to_int_accepts_whole_number_floats():
    assert coercion.to_int(1.0) == 1
    assert coercion.to_int("32") == 32


def test_to_int_rejects_fractional_values():
    with pytest.raises(coercion.CoercionError):
        coercion.to_int(1.5)


def test_fraction_to_percent():
    assert coercion.fraction_to_percent(0.4001057444984281) == Decimal("40.01")


def test_normalize_dimension_text():
    assert coercion.normalize_dimension_text("  shirts  ") == "SHIRTS"
    assert coercion.normalize_dimension_text("Light Blue") == "LIGHT BLUE"
