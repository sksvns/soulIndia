"""Reads CSV/XLSX/XLS/XLSB into (headers, rows) with no implicit type
inference beyond what the file format itself carries -- Excel engines
return native int/float/str/datetime per cell; CSV is read as raw strings.
Explicit coercion happens in coercion.py per each field's declared `cast`,
never here.

Killer's and Pepe's real files are .xlsb (confirmed by inspecting the actual
sample files during Day 0), not .xlsx as the plan's "CSV/XLSX/XLS" wording
assumed -- pyxlsb support was added specifically so the pipeline can ingest
the real files, alongside keeping xlsx/xls/csv as originally specified.
"""

import csv
import io
import itertools
import logging
import math
from dataclasses import dataclass, field

import pandas as pd

from .column_resolver import normalize_header

logger = logging.getLogger(__name__)

# pyxlsb returns a cell holding an Excel error as its hex code, as text:
# "0x2a" is #N/A, "0x17" #REF!, and so on. Pepe's OVD workbook has them
# wherever a lookup failed (GENDER, CATEGORY, SEASON...). Read as text they
# would become a product's category "0x2a"; they are blanks.
XLSB_ERROR_CODES = {"0x00", "0x07", "0x0f", "0x17", "0x1d", "0x24", "0x2a", "0x2b"}

ENGINE_BY_EXTENSION = {
    ".xlsx": "openpyxl",
    ".xls": "xlrd",
    ".xlsb": "pyxlsb",
}


def blank_xlsb_errors(df: pd.DataFrame) -> pd.DataFrame:
    return df.map(lambda v: None if isinstance(v, str) and v in XLSB_ERROR_CODES else v)


def read_source_file(
    fileobj, filename: str, sheet_name: str | None = None, header_row: int = 0
) -> tuple[list[str], list[dict]]:
    """sheet_name picks a specific sheet out of a multi-sheet workbook (both
    real Killer and Pepe files are multi-sheet, with the transactional data
    on a non-first sheet -- 'SUMMARY'/'23-24 TO 25-26 SALE REPORT' for
    Killer, 5 sheets before 'PEPE DSR- 2026' for Pepe). Falls back to sheet
    index 0 both when no sheet_name is configured at all, and when one is
    configured but this particular file doesn't actually have a sheet by
    that name -- confirmed real-world case: a brand's export format can
    change (e.g. Pepe's original multi-sheet DSR workbook vs. a later
    single-sheet "Sheet1" extract) without every historical upload
    convention being renamed to match. Downstream required-column
    validation still catches a genuinely wrong sheet (missing required
    fields fails cleanly), so this fallback can't silently load garbage --
    it just stops a format's rename from being a hard blocker on its own.

    header_row is the 0-indexed row holding the column names. Phase 1's
    sell-through files all start with their header, so it defaults to 0.
    The ERP registers do not: Killer's purchase and sales registers open
    with a blank row and a title banner ("PURCHASE REGISTER CROSS TAB From
    15/10/2026 to 30/10/2026") before the real header on row 2, and the
    OVD order sheet puts its header on row 1. Read with the default, the
    banner becomes the column names and every required column is "missing".
    """
    extension = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if extension == ".csv":
        df = pd.read_csv(fileobj, dtype=object, header=header_row)
    elif extension in ENGINE_BY_EXTENSION:
        engine = ENGINE_BY_EXTENSION[extension]
        workbook = pd.ExcelFile(fileobj, engine=engine)
        if sheet_name and sheet_name not in workbook.sheet_names:
            logger.warning(
                "configured sheet %r not found in %r (has: %s) -- falling back to the first sheet",
                sheet_name,
                filename,
                workbook.sheet_names,
            )
            resolved_sheet = 0
        else:
            resolved_sheet = sheet_name if sheet_name else 0
        df = workbook.parse(sheet_name=resolved_sheet, dtype=object, header=header_row)
        if engine == "pyxlsb":
            df = blank_xlsb_errors(df)
    else:
        raise ValueError(f"unsupported file extension: {extension!r}")

    df.columns = [str(c) for c in df.columns]
    headers = list(df.columns)
    rows = df.to_dict(orient="records")
    return headers, rows


# How far down each sheet the header row is looked for: the client's
# exports put it on row 0 (the 26-27 registers) or row 2 (the October ones,
# under a title banner); the user asked for at least rows 0-5.
HEADER_SCAN_ROWS = 10


@dataclass
class LocatedTable:
    headers: list[str]
    rows: list[dict]
    sheet: str | None
    header_row: int
    # False when no sheet and row carried every required column: the
    # caller reports what was missing against the configured (or first)
    # sheet, and `headers` is what that row actually had.
    matched: bool
    sheets: list[str] = field(default_factory=list)


def _cell_keys(values) -> set[str]:
    keys = set()
    for value in values:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            continue
        key = normalize_header(str(value))
        if key:
            keys.add(key)
    return keys


def locate_table(
    fileobj,
    filename: str,
    required: list[list[str]],
    sheet_name: str | None = None,
    header_row: int = 0,
) -> LocatedTable:
    """Finds the sheet and header row from the headers themselves (client,
    22 Dec: "don't rely on sheet name ... as long as the headers are
    right it should upload").

    required: for each required field, the header names it may go by. The
    first (sheet, row) whose cells carry at least one name for every
    required field is the table. The configured sheet and header row are
    tried first, so every file that loaded before loads the same way; then
    every sheet in workbook order, rows 0 to HEADER_SCAN_ROWS - 1. Pepe's
    five-sheet OVD workbook still routes each config to its own sheet,
    because their required headers differ (Supplier Name, Party Name,
    VLOOKUP).

    When no row carries everything, the row carrying the most required
    headers is still read, so the report names only what is genuinely
    missing (the 26-27 purchase register: just its EAN) against the file's
    real headers -- not seven "missing" columns against a data row. With
    nothing required, or no header recognised at all, it reads the
    configured sheet (else the first) at the configured row, as
    read_source_file always did.
    """
    extension = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if extension == ".csv":
        # Scanned with the csv module: a short title line above the header
        # would make pandas infer one column and fail on the header itself.
        text = io.TextIOWrapper(fileobj, encoding="utf-8-sig", newline="")
        top = pd.DataFrame(list(itertools.islice(csv.reader(text), HEADER_SCAN_ROWS)))
        text.detach()
        row, score = _best_header_row(top, required, header_row) if required else (None, 0)
        matched = row is not None and score == len(required)
        row = row if row is not None and score else header_row
        fileobj.seek(0)
        df = pd.read_csv(fileobj, dtype=object, skiprows=row, header=0)
        return _table(df, None, row, matched, [])

    if extension not in ENGINE_BY_EXTENSION:
        raise ValueError(f"unsupported file extension: {extension!r}")
    engine = ENGINE_BY_EXTENSION[extension]
    workbook = pd.ExcelFile(fileobj, engine=engine)
    names = list(workbook.sheet_names)

    best = (None, None, 0)  # sheet, row, required fields found
    if required:
        order = ([sheet_name] if sheet_name in names else []) + [
            n for n in names if n != sheet_name
        ]
        for sheet in order:
            top = workbook.parse(
                sheet_name=sheet, header=None, nrows=HEADER_SCAN_ROWS, dtype=object
            )
            if engine == "pyxlsb":
                top = blank_xlsb_errors(top)
            row, score = _best_header_row(top, required, header_row)
            if score == len(required):
                return _table(_parse(workbook, sheet, row, engine), sheet, row, True, names)
            if score > best[2]:
                best = (sheet, row, score)
        if best[2]:
            sheet, row, _ = best
            return _table(_parse(workbook, sheet, row, engine), sheet, row, False, names)

    fallback = sheet_name if sheet_name in names else names[0]
    return _table(
        _parse(workbook, fallback, header_row, engine), fallback, header_row, False, names
    )


def _best_header_row(
    top: pd.DataFrame, required: list[list[str]], preferred: int
) -> tuple[int | None, int]:
    """(row, how many required fields it carries) for the best row in the
    first rows of a sheet -- the preferred row wins a tie, then the
    earliest."""
    rows = list(range(len(top)))
    best_row, best_score = None, 0
    for row in ([preferred] if preferred in rows else []) + [r for r in rows if r != preferred]:
        keys = _cell_keys(top.iloc[row].tolist())
        score = sum(
            any(normalize_header(alias) in keys for alias in aliases) for aliases in required
        )
        if score > best_score:
            best_row, best_score = row, score
            if score == len(required):
                break
    return best_row, best_score


def _parse(workbook, sheet, header_row: int, engine: str) -> pd.DataFrame:
    df = workbook.parse(sheet_name=sheet, dtype=object, header=header_row)
    return blank_xlsb_errors(df) if engine == "pyxlsb" else df


def _table(df: pd.DataFrame, sheet, header_row: int, matched: bool, sheets: list[str]):
    df.columns = [str(c) for c in df.columns]
    return LocatedTable(
        headers=list(df.columns),
        rows=df.to_dict(orient="records"),
        sheet=sheet,
        header_row=header_row,
        matched=matched,
        sheets=sheets,
    )
