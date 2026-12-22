from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command

from apps.ingestion import storage
from apps.ingestion.models import UploadBatch
from apps.ingestion.tasks import process_upload_batch
from apps.masterdata.models import BrandUploadConfig, DimBrand, DimProduct, DimStore
from tests.ingestion_fixtures import KILLER_BAD_ROWS, KILLER_GOOD_ROWS, killer_workbook


@pytest.fixture
def killer_brand_and_config(seed_calendar):
    call_command("seed_brands", stdout=StringIO())
    call_command("seed_upload_configs", stdout=StringIO())
    brand = DimBrand.objects.get(brand_code="KILLER")
    config = BrandUploadConfig.objects.get(document_type="tertiary_sales", brand=brand)
    return brand, config


def _upload_and_create_batch(brand, config, user, workbook, filename):
    object_key = storage.build_upload_key(brand.brand_code, config.product_line, filename)
    storage.put(object_key, workbook, content_type="application/octet-stream")
    return UploadBatch.objects.create(
        brand=brand, config=config, uploaded_by=user, file_name=filename, object_key=object_key
    )


@pytest.mark.django_db
def test_process_upload_batch_on_a_clean_file_loads_into_fact_sales(
    killer_brand_and_config, data_inserter_user
):
    from apps.ingestion.models import FactSales

    brand, config = killer_brand_and_config
    batch = _upload_and_create_batch(
        brand, config, data_inserter_user, killer_workbook(KILLER_GOOD_ROWS), "april.xlsx"
    )

    process_upload_batch(batch.batch_id)

    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.LOADED
    assert batch.row_count == 3
    assert batch.error_count == 0
    assert batch.started_at is not None
    assert batch.finished_at is not None
    assert len(batch.slices) > 0
    assert DimStore.objects.filter(brand=brand, store_code="ESIS170").exists()
    assert DimProduct.objects.filter(brand=brand).exists()
    assert FactSales.objects.filter(batch=batch).count() == 3


@pytest.mark.django_db
def test_process_upload_batch_on_a_bad_file_fails_with_downloadable_error_report(
    killer_brand_and_config, data_inserter_user
):
    brand, config = killer_brand_and_config
    batch = _upload_and_create_batch(
        brand, config, data_inserter_user, killer_workbook(KILLER_BAD_ROWS), "bad.xlsx"
    )

    process_upload_batch(batch.batch_id)

    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.FAILED
    assert batch.error_count > 0
    assert batch.error_report_key == f"error-reports/{batch.batch_id}.csv"
    assert batch.finished_at is not None

    report_bytes = storage.get(batch.error_report_key).read().decode()
    assert "Sheet,Excel Row,Column,Value,Problem" in report_bytes
    assert "zero quantity" in report_bytes


@pytest.mark.django_db
def test_process_upload_batch_on_a_bad_file_creates_no_dimension_rows(
    killer_brand_and_config, data_inserter_user
):
    brand, config = killer_brand_and_config
    batch = _upload_and_create_batch(
        brand, config, data_inserter_user, killer_workbook(KILLER_BAD_ROWS), "bad.xlsx"
    )

    process_upload_batch(batch.batch_id)

    assert not DimStore.objects.filter(brand=brand).exists()
    assert not DimProduct.objects.filter(brand=brand).exists()


@pytest.mark.django_db
def test_process_upload_batch_on_a_mixed_file_loads_good_rows_and_reports_bad_ones(
    killer_brand_and_config, data_inserter_user
):
    """The regular upload path used to be all-or-nothing (any bad row
    failed the whole file); it now loads whatever rows pass and reports
    the rest, same as the one-time backfill path -- available to a plain
    Data Inserter, no Super Admin permission required."""
    from apps.ingestion.models import FactSales

    brand, config = killer_brand_and_config
    mixed_rows = KILLER_GOOD_ROWS + KILLER_BAD_ROWS
    batch = _upload_and_create_batch(
        brand, config, data_inserter_user, killer_workbook(mixed_rows), "mixed.xlsx"
    )

    process_upload_batch(batch.batch_id)

    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.LOADED
    assert batch.row_count == len(KILLER_GOOD_ROWS)
    assert batch.error_count >= len(KILLER_BAD_ROWS)
    assert batch.error_report_key is not None
    assert FactSales.objects.filter(batch=batch).count() == len(KILLER_GOOD_ROWS)

    report_bytes = storage.get(batch.error_report_key).read().decode()
    assert "Sheet,Excel Row,Column,Value,Problem" in report_bytes


@pytest.mark.django_db
def test_process_upload_batch_never_gets_silently_stuck_on_an_unexpected_error(
    killer_brand_and_config, data_inserter_user
):
    """A storage outage, a DB error, a bug -- anything unexpected must still
    leave the batch visibly "failed" with a reason, not stuck mid-pipeline
    forever with no explanation."""
    brand, config = killer_brand_and_config
    batch = _upload_and_create_batch(
        brand, config, data_inserter_user, killer_workbook(KILLER_GOOD_ROWS), "april.xlsx"
    )

    with patch(
        "apps.ingestion.tasks.execute_backfill", side_effect=RuntimeError("boom: disk on fire")
    ):
        with pytest.raises(RuntimeError):
            process_upload_batch(batch.batch_id)

    batch.refresh_from_db()
    assert batch.status == UploadBatch.Status.FAILED
    assert "boom: disk on fire" in batch.failure_reason
    assert batch.finished_at is not None


@pytest.mark.django_db
def test_process_upload_batch_cleanly_fails_when_a_data_inserter_tries_to_alter_existing_data(
    killer_brand_and_config, data_inserter_user
):
    """A blocked alteration (ADR-0003) is an expected, clean rejection -- the
    batch ends up failed with a specific, actionable reason, and (unlike a
    real system error) process_upload_batch does *not* re-raise, since this
    isn't a bug for Celery's error tracking to flag."""
    brand, config = killer_brand_and_config
    first_batch = _upload_and_create_batch(
        brand, config, data_inserter_user, killer_workbook(KILLER_GOOD_ROWS), "april.xlsx"
    )
    process_upload_batch(first_batch.batch_id)
    assert UploadBatch.objects.get(pk=first_batch.batch_id).status == UploadBatch.Status.LOADED

    second_batch = _upload_and_create_batch(
        brand, config, data_inserter_user, killer_workbook(KILLER_GOOD_ROWS), "april_again.xlsx"
    )

    process_upload_batch(second_batch.batch_id)  # does not raise

    second_batch.refresh_from_db()
    assert second_batch.status == UploadBatch.Status.FAILED
    assert "requires Super Admin access" in second_batch.failure_reason
    assert second_batch.finished_at is not None
