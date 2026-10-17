"""Per-field type coercion, dispatched by each canonical field's `cast`
(docs/schema.md, apps/masterdata/seed_data/*.json). Deliberately explicit
and per-field rather than relying on pandas' automatic dtype inference,
which would silently mangle real data we've already seen: barcodes read as
floats (8905646747185.0), jeans sizes mixed between "S"/"M"/"L" strings and
32.0/34.0 floats, mixed-type invoice numbers, and Excel dates stored as raw
serial numbers by some engines (pyxlsb) but as datetimes by others
(openpyxl).
"""

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import pandas as pd

EXCEL_EPOCH = date(1899, 12, 30)


class CoercionError(Exception):
    pass


def is_blank(value) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(value, str) and not value.strip()


def to_str(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def to_barcode(value) -> str:
    if isinstance(value, float):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


# Ordered deliberately: unambiguous ISO shapes first, then the
# day-first shapes every brand in this project actually supplies. A
# string matching none of these falls through to pandas (see
# to_excel_date).
_STRING_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d-%m-%y",
    "%d/%m/%y",
)


def to_excel_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        return EXCEL_EPOCH + timedelta(days=float(value))
    if isinstance(value, str):
        stripped = value.strip()
        try:
            # CSV has no native date type -- a serial number arrives as
            # plain text (e.g. "45017"), unlike Excel engines which return
            # int/float directly. Try that reading before falling back to
            # a real calendar-date string.
            return EXCEL_EPOCH + timedelta(days=float(stripped))
        except ValueError:
            pass
        # Explicit formats, tried in order, before any heuristic parsing.
        #
        # Every column actually mapped to sale_date writes day-first,
        # but pandas guesses month-first: "01-09-2026" became 9 January
        # instead of 1 September. That misreads only the first twelve days of a month
        # and handles the 13th onward correctly, so the corruption hides
        # inside data that still looks healthy -- a September upload
        # scattered 21 of its rows across eight other months before this
        # was caught. Measured across the real exports, 108 rows prove
        # day-first (a leading component above 12, unparseable any other
        # way) and none prove month-first.
        #
        # Worth knowing before widening this: Killer's and Junior Killer's
        # INVOICE DATE columns DO hold month-first strings (151 and 8 rows
        # proven). They are harmless only because neither is date-cast --
        # both brands take sale_date from NEW DATE, an Excel serial
        # integer, and INVOICE DATE is captured to extra as raw text. Point
        # a date cast at one of those columns and this function would
        # misread it; that needs a per-config format, not a global default.
        #
        # pandas' own dayfirst=True is NOT the fix: it applies to ISO
        # strings too, turning "2023-04-05" into 4 May. ISO therefore has
        # to be matched first and parsed on its own terms.
        for date_format in _STRING_DATE_FORMATS:
            try:
                return datetime.strptime(stripped, date_format).date()
            except ValueError:
                continue
        # Anything else (e.g. "1 September 2026") still goes through
        # pandas, where dayfirst only breaks the DD/MM tie and cannot
        # reach the ISO case already handled above.
        parsed = pd.to_datetime(stripped, errors="coerce", dayfirst=True)
        if pd.isna(parsed):
            raise CoercionError(f"unparseable date: {value!r}")
        return parsed.date()
    raise CoercionError(f"unparseable date: {value!r}")


def to_decimal(value) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as exc:
        raise CoercionError(f"not a decimal number: {value!r}") from exc


def to_int(value) -> int:
    try:
        as_float = float(value)
    except (TypeError, ValueError) as exc:
        raise CoercionError(f"not a number: {value!r}") from exc
    if not as_float.is_integer():
        raise CoercionError(f"expected a whole number, got {value!r}")
    return int(as_float)


def fraction_to_percent(value) -> Decimal:
    # Deliberately not to_decimal(value) * 100 -- that would quantize to 2
    # decimal places of the raw 0-1 fraction *before* scaling, throwing away
    # exactly the precision needed once expressed as a percentage.
    try:
        raw = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise CoercionError(f"not a decimal number: {value!r}") from exc
    return (raw * 100).quantize(Decimal("0.01"))


CASTERS = {
    "str": to_str,
    "barcode": to_barcode,
    "excel_serial_date": to_excel_date,
    "decimal": to_decimal,
    "int": to_int,
    "fraction_to_percent": fraction_to_percent,
}


def normalize_dimension_text(value: str) -> str:
    """Light normalization for filter/grouping consistency (category, color,
    size, etc). Never applied to month/season/financial_year, which the
    frozen rule requires to be trusted exactly as supplied.
    """
    return value.strip().upper()
