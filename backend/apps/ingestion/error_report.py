"""What went wrong with an upload, told the way the person fixing the file
sees it: the sheet, the Excel row number and the column heading as it
appears in their file (client, 23 Dec: "kuch error aaye to actual error do
so that he can fix and reupload").

Two forms:
- the full CSV report, one line per problem;
- a short summary stored on the batch and shown on the Upload page: the
  problems grouped by column and reason, with how many rows and the first
  few row numbers, so the common case (one column wrong throughout) reads at
  a glance without downloading anything.
"""

import csv
import io

from .validation import IngestionError

SUMMARY_GROUPS = 10
SUMMARY_ROWS = 5
SUMMARY_VALUES = 3


def _column(field: str, columns: dict[str, list[str]]) -> str:
    """The file's own heading for a field, else the field name."""
    return " / ".join(columns.get(field) or [field])


def build_error_report_csv(
    errors: list[IngestionError],
    sheet: str | None = None,
    columns: dict[str, list[str]] | None = None,
) -> bytes:
    columns = columns or {}
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Sheet", "Excel Row", "Column", "Value", "Problem"])
    for error in errors:
        writer.writerow(
            [
                sheet or "",
                error.row_no or "",  # 0: the file as a whole, e.g. a missing column
                _column(error.field, columns),
                "" if error.value is None else error.value,
                error.reason,
            ]
        )
    return buffer.getvalue().encode("utf-8")


def summarize_errors(
    errors: list[IngestionError],
    sheet: str | None = None,
    columns: dict[str, list[str]] | None = None,
) -> list[dict]:
    """The problems grouped by (column, reason), largest first, capped at
    SUMMARY_GROUPS -- the CSV has everything."""
    columns = columns or {}
    groups: dict[tuple[str, str], dict] = {}
    for error in errors:
        key = (error.field, error.reason)
        group = groups.get(key)
        if group is None:
            group = groups[key] = {
                "sheet": sheet,
                "column": _column(error.field, columns),
                "problem": error.reason,
                "count": 0,
                "rows": [],
                "values": [],
            }
        group["count"] += 1
        if error.row_no and len(group["rows"]) < SUMMARY_ROWS:
            group["rows"].append(error.row_no)
        value = None if error.value is None else str(error.value)
        if value and value not in group["values"] and len(group["values"]) < SUMMARY_VALUES:
            group["values"].append(value)
    return sorted(groups.values(), key=lambda g: -g["count"])[:SUMMARY_GROUPS]
