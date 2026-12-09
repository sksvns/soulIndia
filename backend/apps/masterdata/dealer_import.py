"""Import of the client's dealer list (DEALER LIST SIS & MBO.xlsx, sheet
LIST) into Dealer / DealerBrand.

The list is a pivot-table export, and two things about it drive the code:

- Two columns are both headed "KILLER". One holds dealer codes (ESIS170,
  JKESIS008, or "MBO" where there is no code); the other holds Killer's
  business type. So a brand-headed column is read by its content, not its
  position: a column whose every value is a business type is that brand's
  type; any other brand-headed column carries dealer codes.
- "Row Labels" is the pivot's row key -- the name as the ERP writes it on
  bills, padding and all. It is what links a dealer to the sales
  register, so it is kept as erp_name.

Re-importing updates, never duplicates: a dealer is identified by its
match name. A value in the file overwrites; a blank never erases, so a
city someone filled in on the Setup screen survives an older list being
imported again. Brand types work the same way: a brand the file leaves
blank keeps whatever it had.
"""

from dataclasses import dataclass, field

from django.db import transaction
from openpyxl import load_workbook

from .models import BusinessType, Dealer, DealerBrand, DimBrand

NAME_HEADERS = ("PARTY NAME", "DEALER NAME", "NAME")
FIELD_HEADERS = {
    "erp_name": ("ROW LABELS", "ERP NAME"),
    "city": ("CITY NAME", "CITY", "CITY/TOWN", "TOWN"),
    "mobile": ("MOBILE NO.", "MOBILE NO", "MOBILE"),
    "gst_no": ("GST NO.", "GST NO", "GST", "GSTIN"),
    "address": ("ADDRESS",),
    "dealer_code": ("DEALER CODE", "STORE CODE"),
}
# Values the list may carry, mapped to what is stored. NEW SIS is SIS
# (client, 9 Dec); older lists still say NEW SIS.
TYPE_ALIASES = {**{choice.value: choice.value for choice in BusinessType}, "NEW SIS": "SIS"}
BUSINESS_TYPES = set(TYPE_ALIASES)
# The list writes "NA" where a dealer does not carry a brand; read as blank,
# or it would be neither a business type nor a code.
BLANK_TOKENS = {"NA", "N/A", "-", "--"}
HEADER_SEARCH_ROWS = 10


@dataclass
class DealerImportResult:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "created": self.created,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "rejected": self.rejected,
        }


def _clean(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # mobile numbers arrive as 9430008001.0
    text = " ".join(str(value).split())
    return None if not text or text.upper() in BLANK_TOKENS else text


def _header_key(value) -> str:
    return " ".join(str(value or "").split()).upper()


def _find_table(workbook):
    """The first sheet with a name column in its first few rows -- the
    list's SUMMARY sheet is a pivot with no such header."""
    for sheet in workbook.worksheets:
        rows = list(sheet.iter_rows(values_only=True))
        for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
            headers = [_header_key(v) for v in row]
            if any(h in NAME_HEADERS for h in headers):
                return headers, rows[index + 1 :], index + 2
    raise ValueError("No sheet has a PARTY NAME column.")


def _column_roles(headers: list[str], rows: list[tuple]) -> tuple[dict, dict, list[int]]:
    """(field -> column index, brand_code -> type column index, code
    column indexes)."""
    fields = {}
    for name, aliases in {"name": NAME_HEADERS, **FIELD_HEADERS}.items():
        for index, header in enumerate(headers):
            if header in aliases and name not in fields:
                fields[name] = index

    brands_by_header = {
        _header_key(b.brand_code.replace("_", " ")): b.brand_code for b in DimBrand.objects.all()
    }
    type_columns, code_columns = {}, []
    for index, header in enumerate(headers):
        brand_code = brands_by_header.get(header)
        if not brand_code:
            continue
        values = {_header_key(_cell(row, index)) for row in rows} - {""}
        if values <= BUSINESS_TYPES and brand_code not in type_columns:
            type_columns[brand_code] = index
        else:
            code_columns.append(index)
    return fields, type_columns, code_columns


def _cell(row: tuple, index: int | None):
    return _clean(row[index]) if index is not None and index < len(row) else None


def import_dealers(file) -> DealerImportResult:
    workbook = load_workbook(file, read_only=True, data_only=True)
    headers, rows, first_row_no = _find_table(workbook)
    fields, type_columns, code_columns = _column_roles(headers, rows)
    brands = {b.brand_code: b for b in DimBrand.objects.filter(brand_code__in=type_columns)}
    result = DealerImportResult()

    with transaction.atomic():
        seen: dict[str, int] = {}
        for row_no, row in enumerate(rows, start=first_row_no):
            if not any(_clean(v) for v in row):
                continue
            values = {name: _cell(row, index) for name, index in fields.items()}
            if not values.get("dealer_code"):
                codes = [_cell(row, i) for i in code_columns]
                # "MBO" in the code column means the dealer has no code.
                values["dealer_code"] = next(
                    (c for c in codes if c and c.upper() not in BUSINESS_TYPES), None
                )
            if not values.get("name"):
                result.rejected.append({"row": row_no, "reason": "No dealer name."})
                continue

            match_name = Dealer.match_name_for(values["name"], values.get("erp_name"))
            if match_name in seen:
                result.rejected.append(
                    {
                        "row": row_no,
                        "reason": f"Same dealer as row {seen[match_name]} ({match_name}).",
                    }
                )
                continue
            seen[match_name] = row_no

            dealer = Dealer.objects.filter(match_name=match_name).first()
            changed = dealer is None
            if dealer is None:
                dealer = Dealer()
            for name, value in values.items():
                if value is not None and getattr(dealer, name) != value:
                    setattr(dealer, name, value)
                    changed = True
            is_new = dealer.pk is None
            if changed:
                dealer.save()

            for brand_code, index in type_columns.items():
                business_type = TYPE_ALIASES.get(_header_key(_cell(row, index)))
                if not business_type:
                    continue
                link, created = DealerBrand.objects.get_or_create(
                    dealer=dealer,
                    brand=brands[brand_code],
                    defaults={"business_type": business_type},
                )
                if not created and link.business_type != business_type:
                    link.business_type = business_type
                    link.save(update_fields=["business_type"])
                    changed = True
                changed = changed or created

            if is_new:
                result.created += 1
            elif changed:
                result.updated += 1
            else:
                result.unchanged += 1
    return result
