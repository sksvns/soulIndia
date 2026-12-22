from io import StringIO

import pytest
from django.core.management import call_command

from apps.masterdata.models import AttributeRegistry, BrandUploadConfig, DimBrand


@pytest.mark.django_db
def test_seed_upload_configs_loads_killer_and_pepe():
    call_command("seed_brands", stdout=StringIO())

    call_command("seed_upload_configs", stdout=StringIO())

    # Five Phase 1 sell-through configs; registers for Killer, Pepe and their
    # also_for siblings Junior Killer and Pepe Kids; orders for all four.
    assert BrandUploadConfig.objects.filter(document_type="tertiary_sales").count() == 5
    assert BrandUploadConfig.objects.filter(document_type="primary_purchase").count() == 4
    assert BrandUploadConfig.objects.filter(document_type="secondary_sales").count() == 4
    assert BrandUploadConfig.objects.filter(document_type="order").count() == 4

    killer_config = BrandUploadConfig.objects.get(
        brand__brand_code="KILLER", document_type="tertiary_sales"
    )
    assert killer_config.product_line == "menswear"
    assert killer_config.date_source == "NEW DATE"
    assert killer_config.column_map["sale_date"]["source"] == ["NEW DATE"]
    assert killer_config.column_map["barcode"]["source"] == ["NEW EAN CODE", "EAN CODE"]

    pepe_config = BrandUploadConfig.objects.get(
        brand__brand_code="PEPE", document_type="tertiary_sales"
    )
    assert pepe_config.date_source == "DATE"
    # The financial_year derived-exception spec has no dedicated column on
    # brand_upload_config -- it folds into validation_rules instead.
    assert (
        pepe_config.validation_rules["derived_fields"]["financial_year"]["derived_from"] == "MONTH"
    )
    assert "WEARHOUSE" in pepe_config.validation_rules["extra_source_columns"]

    junior_killer_config = BrandUploadConfig.objects.get(
        brand__brand_code="JUNIOR_KILLER", document_type="tertiary_sales"
    )
    assert junior_killer_config.product_line == "kids"
    assert junior_killer_config.column_map["barcode"]["source"] == ["NEW EAN CODE", "EAN CODE"]
    assert junior_killer_config.validation_rules["sheet_name"] == "Sheet1"


@pytest.mark.django_db
def test_seed_upload_configs_is_idempotent():
    call_command("seed_brands", stdout=StringIO())

    call_command("seed_upload_configs", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())

    assert BrandUploadConfig.objects.count() == 17


@pytest.mark.django_db
def test_seed_upload_configs_requires_brand_to_exist_first():
    from django.core.management.base import CommandError

    with pytest.raises(CommandError):
        call_command("seed_upload_configs", stdout=StringIO())

    assert DimBrand.objects.count() == 0


@pytest.mark.django_db
def test_seed_attribute_registry_covers_phase1_filterable_attributes():
    call_command("seed_attribute_registry", stdout=StringIO())

    names = set(AttributeRegistry.objects.values_list("canonical_name", flat=True))
    expected = {
        "brand",
        "store",
        "city",
        "zone",
        "category",
        "sub_category",
        "gender",
        "color",
        "fit",
        "size",
        "season",
        "financial_year",
        "month",
        "discount_range",
    }
    assert expected <= names
    assert (
        AttributeRegistry.objects.filter(canonical_name="discount_range").get().is_dimension
        is False
    )


@pytest.mark.django_db
def test_seed_attribute_registry_is_idempotent():
    call_command("seed_attribute_registry", stdout=StringIO())
    count_first = AttributeRegistry.objects.count()

    call_command("seed_attribute_registry", stdout=StringIO())

    assert AttributeRegistry.objects.count() == count_first


@pytest.mark.django_db
def test_also_for_gives_a_sibling_brand_an_identical_config(seed_calendar):
    """Junior Killer's registers are Killer's ERP exports: one mapping,
    two entry points (client, 22 Dec: "I dont see option to load data in
    Junior Killer")."""
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())

    killer = BrandUploadConfig.objects.get(
        brand__brand_code="KILLER", document_type="secondary_sales"
    )
    junior = BrandUploadConfig.objects.get(
        brand__brand_code="JUNIOR_KILLER", document_type="secondary_sales"
    )

    assert junior.product_line == "kids"
    assert junior.column_map == killer.column_map
    assert junior.validation_rules == killer.validation_rules
