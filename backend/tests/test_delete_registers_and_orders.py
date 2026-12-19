"""Delete Data for purchase and sales registers, and for order sheets.

Registers delete by brand + financial year + months of bill date; orders
by brand + season. Always per brand, gated and audited like sell-through
deletion, and undone by re-uploading the file.
"""

from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.ingestion.models import DataAlterationAudit, FactOrder, FactPurchase, FactSecondary
from tests import test_killer_purchase as purchase_file
from tests import test_order_variance as variance
from tests import test_purchase_dashboard as purchase_dashboard

# Killer's registers: purchases billed 30 Sep (Killer 14 units on two
# lines, Junior Killer 2), R-16 returned on 15 Oct; sales on 15 Oct.
killer = purchase_dashboard.killer
brands = purchase_dashboard.brands
loaded = purchase_dashboard.loaded

# Pepe's three sheets, with AW26 orders for Pepe and Pepe Kids.
pepe = variance.pepe
pepe_loaded = variance.loaded

MONTHS = "/api/ingestion/delete-months/"
PREVIEW = "/api/ingestion/delete-preview/"
DELETE = "/api/ingestion/delete/"


def _api(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.django_db
def test_months_with_data_for_a_register(loaded, super_admin_user):
    response = _api(super_admin_user).get(
        MONTHS,
        {"document_type": "primary_purchase", "brand_code": "KILLER", "financial_year": "26-27"},
    )

    assert response.status_code == 200, response.data
    assert [(m["month_name"], m["row_count"], m["quantity"]) for m in response.data["months"]] == [
        ("September", 2, 14),
        ("October", 1, -5),  # R-16, the return to the supplier
    ]


@pytest.mark.django_db
def test_preview_then_delete_a_register_month_for_one_brand_only(loaded, super_admin_user):
    killer_brand, junior = loaded
    api = _api(super_admin_user)
    target = {
        "document_type": "primary_purchase",
        "brand_code": "KILLER",
        "financial_year": "26-27",
        "months": "9",
    }

    preview = api.get(PREVIEW, target)
    deleted = api.post(DELETE, target, format="json")

    assert (preview.data["row_count"], preview.data["bill_count"]) == (2, 2)
    assert deleted.data["deleted_count"] == 2
    assert not FactPurchase.objects.filter(brand=killer_brand, bill_date__month=9).exists()
    assert FactPurchase.objects.filter(brand=junior).count() == 1  # same file, other brand
    assert FactPurchase.objects.filter(bill_no="R-16").exists()  # October, not selected
    audit = DataAlterationAudit.objects.get(action="delete_filtered")
    assert (audit.allowed, audit.details["table"]) == (True, "fact_purchase")


@pytest.mark.django_db
def test_a_data_inserter_cannot_delete_registers_and_the_attempt_is_audited(
    loaded, data_inserter_user
):
    response = _api(data_inserter_user).post(
        DELETE,
        {
            "document_type": "secondary_sales",
            "brand_code": "KILLER",
            "financial_year": "26-27",
            "months": "10",
        },
        format="json",
    )

    assert response.status_code == 403
    assert FactSecondary.objects.exists()
    assert DataAlterationAudit.objects.get(action="delete_filtered").allowed is False


@pytest.mark.django_db
@patch("apps.ingestion.backfill.storage")
def test_reuploading_after_a_delete_restores_without_duplicating(
    mock_storage, loaded, super_admin_user
):
    killer_brand, _ = loaded
    _api(super_admin_user).post(
        DELETE,
        {
            "document_type": "primary_purchase",
            "brand_code": "KILLER",
            "financial_year": "26-27",
            "months": "9",
        },
        format="json",
    )

    purchase_dashboard._upload(
        killer_brand,
        "primary_purchase",
        purchase_file._workbook(purchase_dashboard.PURCHASES),
        super_admin_user,
        "again.xlsx",
    )

    assert FactPurchase.objects.filter(brand=killer_brand, bill_date__month=9).count() == 2


@pytest.mark.django_db
def test_orders_list_preview_and_delete_by_season_per_brand(pepe_loaded, super_admin_user):
    api = _api(super_admin_user)

    seasons = api.get(MONTHS, {"document_type": "order", "brand_code": "PEPE"})
    preview = api.get(PREVIEW, {"document_type": "order", "brand_code": "PEPE", "season": "aw26"})
    deleted = api.post(
        DELETE, {"document_type": "order", "brand_code": "PEPE", "season": "AW26"}, format="json"
    )

    assert seasons.data["seasons"] == [{"season": "AW26", "row_count": 3, "quantity": 11}]
    assert (preview.data["row_count"], preview.data["quantity"]) == (3, 11)
    assert deleted.data["deleted_count"] == 3
    assert list(FactOrder.objects.values_list("brand__brand_code", flat=True)) == ["PEPE_KIDS"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params",
    [
        {"document_type": "closing_stock", "brand_code": "KILLER", "financial_year": "26-27"},
        {"document_type": "primary_purchase", "brand_code": "KILLER"},
        {"document_type": "order", "brand_code": "PEPE"},  # no season
    ],
)
def test_incomplete_or_unknown_requests_are_refused(loaded, super_admin_user, params):
    response = _api(super_admin_user).post(DELETE, {**params, "months": "9"}, format="json")

    assert response.status_code == 400
