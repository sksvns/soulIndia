"""The client's fit mapping (20 Dec).

On the real workbook: Killer's 112 fit spellings became 31 fits, Junior
Killer's 40 became 14 and Pepe's 58 became 19, with every spelling the
client marked NA, and every product without a fit, under OTHERS. The fit
views then sum to exactly the category views' totals -- products with no
fit no longer drop out of them. A second import changed only the products
whose mapping had changed.
"""

from io import BytesIO, StringIO

import pytest
from django.core.management import call_command
from openpyxl import Workbook

from apps.ingestion.dimension_resolver import resolve_products
from apps.masterdata.fit_mapping import apply_fit_mapping, import_fit_mapping
from apps.masterdata.models import OTHER_FIT, DimBrand, DimProduct, FitMapping


def _workbook(killer_rows, kraus=True):
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    summary.append(["Brand", "Fit"])
    killer = wb.create_sheet("Killer")
    killer.append(["Category", "Subcategory", "Fit", "FIT MAPPING", "Color"])
    for raw, mapped in killer_rows:
        killer.append(["JEANS", "DENIM", raw, mapped, "BLUE"])
    if kraus:
        sheet = wb.create_sheet("Kraus")  # no fit data, no mapping column
        sheet.append(["Category", "Subcategory", "Fit", "Color"])
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


MAPPING = [
    ("KS-071 F/S SLENDER FIT", "SLENDER"),
    ("BIG/B C/P SLIM FIT", "SLIM"),
    ("ROUND NECK  S/L", "POLOS"),  # double space, as in the real export
    ("H/S CREW NECK", "NA"),
    (".", None),
]


@pytest.fixture
def brands(db):
    call_command("seed_brands", stdout=StringIO())
    return DimBrand.objects.get(brand_code="KILLER"), DimBrand.objects.get(brand_code="KRAUS")


def _product(brand, barcode, fit):
    return DimProduct.objects.create(brand=brand, barcode=barcode, fit=fit)


def _fits(brand):
    return dict(DimProduct.objects.filter(brand=brand).values_list("barcode", "fit"))


@pytest.mark.django_db
def test_import_maps_fits_and_sends_na_and_no_fit_to_others(brands):
    killer, _ = brands
    _product(killer, "1", "KS-071 F/S SLENDER FIT")
    _product(killer, "2", "big/b c/p slim fit")
    _product(killer, "3", "ROUND NECK S/L")
    _product(killer, "4", "H/S CREW NECK")  # mapped NA by the client
    _product(killer, "5", "BRAND NEW FIT")  # not on his list at all
    _product(killer, "6", None)

    result = import_fit_mapping(_workbook(MAPPING))

    assert result.brands["KILLER"]["mapped"] == 3
    assert result.skipped_sheets == ["Summary", "Kraus"]
    assert _fits(killer) == {
        "1": "SLENDER",
        "2": "SLIM",
        "3": "POLOS",
        "4": OTHER_FIT,
        "5": OTHER_FIT,
        "6": OTHER_FIT,
    }


@pytest.mark.django_db
def test_the_brands_spelling_is_kept_beside_the_mapped_fit(brands):
    killer, _ = brands
    product = _product(killer, "1", "KS-071 F/S SLENDER FIT")

    import_fit_mapping(_workbook(MAPPING))

    product.refresh_from_db()
    assert product.fit == "SLENDER"
    assert product.extra["raw_fit"] == "KS-071 F/S SLENDER FIT"


@pytest.mark.django_db
def test_a_corrected_mapping_reapplies_from_the_original_spelling(brands):
    """Re-mapping must start from the brand's spelling, not from the fit
    the last mapping produced -- or a correction could never be undone."""
    killer, _ = brands
    _product(killer, "1", "KS-071 F/S SLENDER FIT")
    import_fit_mapping(_workbook(MAPPING))

    corrected = [("KS-071 F/S SLENDER FIT", "SLIM")] + MAPPING[1:]
    result = import_fit_mapping(_workbook(corrected))

    assert _fits(killer) == {"1": "SLIM"}
    assert result.brands["KILLER"]["products_changed"] == 1
    assert FitMapping.objects.get(brand=killer, raw_fit="KS-071 F/S SLENDER FIT").fit == "SLIM"


@pytest.mark.django_db
def test_applying_twice_changes_nothing(brands):
    killer, _ = brands
    _product(killer, "1", "KS-071 F/S SLENDER FIT")
    import_fit_mapping(_workbook(MAPPING))

    assert apply_fit_mapping(killer) == 0


@pytest.mark.django_db
def test_a_brand_without_a_mapping_is_left_alone(brands):
    _, kraus = brands
    _product(kraus, "9", "WIDE LEG")

    import_fit_mapping(_workbook(MAPPING))

    assert _fits(kraus) == {"9": "WIDE LEG"}


@pytest.mark.django_db
def test_new_products_are_mapped_as_they_load(brands):
    killer, kraus = brands
    import_fit_mapping(_workbook(MAPPING))

    resolve_products(killer, [{"barcode": "10", "fit": "BIG/B C/P SLIM FIT"}])
    resolve_products(killer, [{"barcode": "11", "fit": "SOMETHING ELSE"}])
    resolve_products(kraus, [{"barcode": "12", "fit": "WIDE LEG"}])

    assert DimProduct.objects.get(barcode="10").fit == "SLIM"
    assert DimProduct.objects.get(barcode="10").extra["raw_fit"] == "BIG/B C/P SLIM FIT"
    assert DimProduct.objects.get(barcode="11").fit == OTHER_FIT
    assert DimProduct.objects.get(barcode="12").fit == "WIDE LEG"


@pytest.mark.django_db
def test_management_command(brands, tmp_path):
    killer, _ = brands
    _product(killer, "1", "KS-071 F/S SLENDER FIT")
    path = tmp_path / "attributes.xlsx"
    path.write_bytes(_workbook(MAPPING).getvalue())
    out = StringIO()

    call_command("import_fit_mapping", str(path), stdout=out)

    assert "KILLER: 3 spellings onto 3 fits, 1 products changed" in out.getvalue()
    assert _fits(killer) == {"1": "SLENDER"}
