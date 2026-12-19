"""Applying the client's fit mapping (masterdata.FitMapping) to products,
and importing it from his workbook.

The workbook is the attribute export we sent him, back with a "FIT
MAPPING" column filled in beside "Fit" on each brand's sheet. Importing
replaces a brand's whole mapping -- the sheet is the complete list -- and
re-applies it to every product of that brand.
"""

from dataclasses import dataclass, field

from django.db import transaction
from openpyxl import load_workbook

from .models import OTHER_FIT, DimBrand, DimProduct, FitMapping

# Mapping cells that mean "no mapping" -- the client wrote NA in them.
NOT_MAPPED = {"NA", "N/A", "-", "--"}


def fit_key(value) -> str | None:
    if value is None:
        return None
    key = " ".join(str(value).split()).upper()
    return key or None


def mapping_for(brand) -> dict[str, str] | None:
    """{raw fit: fit}, or None when the brand has no mapping at all."""
    rows = dict(FitMapping.objects.filter(brand=brand).values_list("raw_fit", "fit"))
    return rows or None


def mapped_fit(mapping: dict[str, str], raw) -> str:
    return mapping.get(fit_key(raw)) or OTHER_FIT


def apply_fit_mapping(brand) -> int:
    """Re-maps every product of the brand from its raw fit. Idempotent:
    the raw fit is read from extra["raw_fit"] once it has been saved there,
    so applying twice, or after a corrected import, maps from the original
    spelling, never from an already-mapped fit. Returns how many products
    changed."""
    mapping = mapping_for(brand)
    if mapping is None:
        return 0
    changed = []
    for product in DimProduct.objects.filter(brand=brand).only("product_id", "fit", "extra"):
        extra = product.extra or {}
        raw = extra["raw_fit"] if "raw_fit" in extra else product.fit
        fit = mapped_fit(mapping, raw)
        if product.fit != fit or "raw_fit" not in extra:
            product.fit = fit
            product.extra = {**extra, "raw_fit": raw}
            changed.append(product)
    DimProduct.objects.bulk_update(changed, ["fit", "extra"], batch_size=2000)
    return len(changed)


@dataclass
class FitMappingImport:
    brands: dict[str, dict] = field(default_factory=dict)
    skipped_sheets: list[str] = field(default_factory=list)


def _column(headers: list, name: str) -> int | None:
    for index, header in enumerate(headers):
        if fit_key(header) == name:
            return index
    return None


def import_fit_mapping(file) -> FitMappingImport:
    """One sheet per brand, named as the brand is (Killer, Junior Killer,
    Pepe...), with "Fit" and "FIT MAPPING" columns. A sheet without a FIT
    MAPPING column (Kraus, which has no fits) is skipped and reported."""
    workbook = load_workbook(file, read_only=True, data_only=True)
    brands = {fit_key(b.brand_name): b for b in DimBrand.objects.all()}
    result = FitMappingImport()
    with transaction.atomic():
        for sheet in workbook.worksheets:
            brand = brands.get(fit_key(sheet.title))
            rows = list(sheet.iter_rows(values_only=True))
            if brand is None or not rows:
                result.skipped_sheets.append(sheet.title)
                continue
            headers = list(rows[0])
            raw_col, fit_col = _column(headers, "FIT"), _column(headers, "FIT MAPPING")
            if raw_col is None or fit_col is None:
                result.skipped_sheets.append(sheet.title)
                continue
            mapping = {}
            for row in rows[1:]:
                raw = fit_key(row[raw_col]) if raw_col < len(row) else None
                fit = fit_key(row[fit_col]) if fit_col < len(row) else None
                # "NA" is how the client marks a fit with no mapping; it goes
                # to OTHERS by default, like a blank, rather than becoming a
                # fit called "NA".
                if raw and fit and fit not in NOT_MAPPED:
                    mapping[raw] = fit
            FitMapping.objects.filter(brand=brand).delete()
            FitMapping.objects.bulk_create(
                FitMapping(brand=brand, raw_fit=raw, fit=fit) for raw, fit in mapping.items()
            )
            result.brands[brand.brand_code] = {
                "mapped": len(mapping),
                "fits": len(set(mapping.values())),
                "products_changed": apply_fit_mapping(brand),
            }
    return result
