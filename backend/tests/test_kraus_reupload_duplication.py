"""Pins the ordering constraint in ops/runbooks/kraus-data-repair.md.

Deploying the store-identity fix without first repairing the already-
fractured production rows makes the next Kraus upload double-count. This
reproduces that end to end so the constraint is a failing test if anyone
changes the replace semantics, not just a line in a runbook.

It documents a hazard rather than endorsing it: once the repair has run
there are no fake stores left for a re-upload to miss, and the same file
replaces its own slice normally.
"""

from io import StringIO

import pytest
from django.core.management import call_command

from apps.ingestion.loader import load_batch
from apps.ingestion.models import FactSales, UploadBatch
from apps.ingestion.pipeline import run_pipeline
from apps.masterdata.models import BrandUploadConfig, DimBrand, DimStore
from tests.ingestion_fixtures import KRAUS_GOOD_ROWS, kraus_workbook


@pytest.fixture
def kraus(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    brand = DimBrand.objects.get(brand_code="KRAUS")
    return brand, BrandUploadConfig.objects.get(document_type="tertiary_sales", brand=brand)


def _upload(brand, config, user, rows, name):
    result = run_pipeline(brand, config, kraus_workbook(rows), name)
    assert result.ok, result.errors
    batch = UploadBatch.objects.create(
        brand=brand,
        config=config,
        uploaded_by=user,
        file_name=name,
        object_key=f"uploads/kraus/womenswear/{name}",
    )
    load_batch(batch, result.rows)


@pytest.mark.django_db
def test_reupload_after_the_fix_duplicates_unrepaired_rows(kraus, super_admin_user):
    """fact_sales replace is scoped by (store_id, year, month). A row
    corrected by the override resolves to the REAL store, so it writes a
    different slice from the fake-store row already loaded -- and the old
    row is never replaced. Same sale, counted twice."""
    brand, config = kraus
    swapped = [{**KRAUS_GOOD_ROWS[0], "STORE NAME": "KRA-3", "STORE CODE": "0202-0016039"}]

    # 1. Upload as production did: override inert (never re-seeded).
    overrides = config.validation_rules.pop("store_identity_overrides")
    config.save(update_fields=["validation_rules"])
    _upload(brand, config, super_admin_user, swapped, "before_fix.xlsx")

    before = FactSales.objects.filter(brand=brand).count()
    fake = DimStore.objects.get(brand=brand, store_code="0202-0016039")
    assert before == 1 and fake.store_name == "KRA-3"

    # 2. Deploy + re-seed: the override now works.
    config.validation_rules["store_identity_overrides"] = overrides
    config.save(update_fields=["validation_rules"])

    # 3. Client re-uploads the SAME file.
    _upload(brand, config, super_admin_user, swapped, "after_fix.xlsx")

    after = FactSales.objects.filter(brand=brand).count()
    real = DimStore.objects.get(brand=brand, store_code="KRA-3")
    assert after == 2, "same sale counted twice -- old slice never replaced"
    assert FactSales.objects.filter(store=fake).count() == 1
    assert FactSales.objects.filter(store=real).count() == 1
