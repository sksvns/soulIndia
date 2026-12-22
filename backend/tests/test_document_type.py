"""The document-type axis on upload configs.

Phase 1 only ever ingested one kind of file, so a config was keyed by
(brand, product_line) and the kind was implicit. Phase 2 adds purchases,
secondary sales, orders and closing stock, which arrive as separate files
with entirely different columns.

The thing most worth protecting here is that none of it disturbs the
uploads already running in production: an omitted document_type has to keep
meaning exactly what it meant before.
"""

from io import StringIO
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.ingestion import storage
from apps.ingestion.models import UploadBatch
from apps.masterdata.models import BrandUploadConfig, DimBrand, DocumentType


@pytest.fixture
def seeded(db):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    return DimBrand.objects.get(brand_code="KILLER")


def _authed(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _file():
    return SimpleUploadedFile("april.csv", b"col\n1\n", content_type="text/csv")


def _purchase_config(brand):
    """Killer's purchase register is now a seeded config, so the second
    document type these tests need already exists."""
    return BrandUploadConfig.objects.get(
        brand=brand, product_line="menswear", document_type=DocumentType.PRIMARY_PURCHASE
    )


@pytest.mark.django_db
def test_phase_1_seed_files_land_as_tertiary_sales(seeded):
    """Every Phase 1 config file omits document_type, and must land as
    tertiary sales rather than blank. Phase 2 configs name theirs."""
    by_type = {}
    for config in BrandUploadConfig.objects.all():
        by_type.setdefault(config.document_type, []).append(config.brand.brand_code)

    assert sorted(by_type[DocumentType.TERTIARY_SALES]) == [
        "JUNIOR_KILLER",
        "KILLER",
        "KRAUS",
        "PEPE",
        "PEPE_KIDS",
    ]
    # Junior Killer and Pepe Kids share their siblings' register layouts
    # (also_for), so each brand of the two groups has its own entry point.
    registers = ["JUNIOR_KILLER", "KILLER", "PEPE", "PEPE_KIDS"]
    assert sorted(by_type[DocumentType.PRIMARY_PURCHASE]) == registers
    assert sorted(by_type[DocumentType.SECONDARY_SALES]) == registers
    assert sorted(by_type[DocumentType.ORDER]) == registers


@pytest.mark.django_db
def test_one_brand_can_hold_configs_for_several_document_types(seeded):
    """The whole point of the axis: a purchase register and a sell-through
    file for the same brand and product line are different documents."""
    types = set(
        BrandUploadConfig.objects.filter(brand=seeded, product_line="menswear").values_list(
            "document_type", flat=True
        )
    )

    assert types == {
        DocumentType.TERTIARY_SALES,
        DocumentType.PRIMARY_PURCHASE,
        DocumentType.SECONDARY_SALES,
        DocumentType.ORDER,
    }


@pytest.mark.django_db
def test_the_same_document_type_cannot_be_configured_twice(seeded):
    """The uniqueness rule moved to the three-part key, it did not go away."""
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            BrandUploadConfig.objects.create(
                brand=seeded,
                product_line="menswear",
                document_type=DocumentType.TERTIARY_SALES,
                name="duplicate",
                column_map={},
                date_source="NEW DATE",
            )


@pytest.mark.django_db
@patch("apps.ingestion.views.process_upload_batch.delay")
def test_upload_without_a_document_type_still_resolves_the_sales_config(
    _delay, seeded, data_inserter_user
):
    """The compatibility guarantee. A client that knows nothing about
    document types -- which is every caller in production today -- must keep
    working untouched, even once a second config exists for that brand."""
    _purchase_config(seeded)

    response = _authed(data_inserter_user).post(
        "/api/ingestion/uploads/",
        {"file": _file(), "brand_code": "KILLER", "product_line": "menswear"},
        format="multipart",
    )

    assert response.status_code == 201
    batch = UploadBatch.objects.get(batch_id=response.data["batch_id"])
    assert batch.config.document_type == DocumentType.TERTIARY_SALES


@pytest.mark.django_db
@patch("apps.ingestion.views.process_upload_batch.delay")
def test_upload_reaches_the_config_for_the_document_type_it_names(
    _delay, seeded, data_inserter_user
):
    purchase_config = _purchase_config(seeded)

    response = _authed(data_inserter_user).post(
        "/api/ingestion/uploads/",
        {
            "file": _file(),
            "brand_code": "KILLER",
            "product_line": "menswear",
            "document_type": DocumentType.PRIMARY_PURCHASE,
        },
        format="multipart",
    )

    assert response.status_code == 201
    batch = UploadBatch.objects.get(batch_id=response.data["batch_id"])
    assert batch.config_id == purchase_config.config_id
    assert batch.object_key.startswith("uploads/killer/menswear/primary_purchase/")


@pytest.mark.django_db
def test_upload_rejects_an_unknown_document_type(seeded, data_inserter_user):
    """A typo must be a clean 400, not a 404 that reads as 'no such brand'."""
    response = _authed(data_inserter_user).post(
        "/api/ingestion/uploads/",
        {
            "file": _file(),
            "brand_code": "KILLER",
            "product_line": "menswear",
            "document_type": "purchse",
        },
        format="multipart",
    )

    assert response.status_code == 400
    assert "document_type" in str(response.data["detail"])


@pytest.mark.django_db
def test_upload_404s_when_that_document_type_has_no_config(seeded, data_inserter_user):
    """A valid kind we simply have no mapping for yet."""
    response = _authed(data_inserter_user).post(
        "/api/ingestion/uploads/",
        {
            "file": _file(),
            "brand_code": "KRAUS",
            "product_line": "womenswear",
            "document_type": DocumentType.ORDER,
        },
        format="multipart",
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_delete_data_is_pinned_to_tertiary_sales(seeded, super_admin_user):
    """Delete Data only ever removes fact_sales rows. Without the pin this
    raises MultipleObjectsReturned -- a 500 -- the moment a brand has a
    second config, which is the whole point of this change."""
    _purchase_config(seeded)

    response = _authed(super_admin_user).get(
        "/api/ingestion/delete-months/",
        {"brand_code": "KILLER", "product_line": "menswear", "financial_year": "25-26"},
    )

    assert response.status_code == 200


def test_storage_key_separates_document_types():
    """Keys never collide (uuid), but a bucket mixing four kinds of file
    under one prefix is unreadable when someone goes looking."""
    sales = storage.build_upload_key("KILLER", "menswear", "f.xlsx")
    purchase = storage.build_upload_key(
        "KILLER", "menswear", "f.xlsx", DocumentType.PRIMARY_PURCHASE
    )

    assert sales.startswith("uploads/killer/menswear/")
    assert purchase.startswith("uploads/killer/menswear/primary_purchase/")


def test_storage_key_without_a_document_type_is_the_phase_1_path():
    """Historical keys are stored on UploadBatch and must keep resolving."""
    key = storage.build_upload_key("KILLER", "menswear", "f.xlsx")

    assert key.startswith("uploads/killer/menswear/")
    assert "/None/" not in key
