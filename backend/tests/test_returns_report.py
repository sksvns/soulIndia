"""Dispatched vs returned, by brand, retailer and category (client
request, 5 Dec: "return % by brand and retailer").

Against the real Oct registers: sales 24,574 against retailer returns of
392 is 1.60% -- Killer 1.01%, Junior Killer 8.35%. Purchases 22,005
against 676 returned to the supplier is 3.07%. Per retailer the report
matched the file exactly: LALLUBHAI -AURANGABAD. 239 / 77 = 32.22%,
SAGARMAL AND SONS LLP-JNR -NAWADA 112 / 49 = 43.75%, PUJA SHOPPEE
-MUZAFFARPUR 36 / 36 = 100%.
"""

from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.analytics.register_queries import return_pct, returns_report
from tests import test_purchase_dashboard as purchase_dashboard

# Fixtures: the Killer registers loaded through the real pipeline.
# Sales: Killer 5 sold and 1 returned (GSR-540), Junior Killer 4 sold.
# Purchases: Killer 14 and Junior Killer 2 bought, Killer 5 returned (R-16).
killer = purchase_dashboard.killer
brands = purchase_dashboard.brands
loaded = purchase_dashboard.loaded


def test_return_pct():
    assert return_pct(-392, 24574) == Decimal("1.60")
    assert return_pct(0, 576) == Decimal("0.00")
    assert return_pct(-3, 0) is None


def _ids(loaded):
    return [b.brand_id for b in loaded]


def _rows(report):
    return [(r["label"], r["quantity"], r["returned_quantity"], r["return_pct"]) for r in report]


@pytest.mark.django_db
def test_secondary_by_brand(loaded):
    report = returns_report("secondary", _ids(loaded), {}, "brand")

    assert _rows(report["rows"]) == [
        ("Killer", 5, -1, Decimal("20.00")),
        ("Junior Killer", 4, 0, Decimal("0.00")),
    ]
    assert report["total"]["quantity"] == 9
    assert report["total"]["return_pct"] == Decimal("11.11")


@pytest.mark.django_db
def test_primary_by_brand(loaded):
    report = returns_report("purchase", _ids(loaded), {}, "brand")

    assert _rows(report["rows"]) == [
        ("Killer", 14, -5, Decimal("35.71")),
        ("Junior Killer", 2, 0, Decimal("0.00")),
    ]


@pytest.mark.django_db
def test_a_category_with_returns_and_no_dispatch_has_no_pct(loaded):
    """R-16 returned jeans; none were bought in the period. A % of nothing
    is not 0% or infinity -- it is not shown."""
    report = returns_report("purchase", _ids(loaded), {}, "category")

    assert ("JEANS", 0, -5, None) in _rows(report["rows"])


@pytest.fixture
def api(data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)
    return client


@pytest.mark.django_db
def test_endpoint(loaded, api):
    response = api.get(
        "/api/analytics/returns/", {"tier": "secondary", "by": "party", "brand_code": "KILLER"}
    )

    assert response.status_code == 200
    assert response.data["tier"] == "secondary"
    assert [r["label"] for r in response.data["rows"]] == ["SHANKER REDYMADE STORE -SIT"]
    assert response.data["total"]["return_pct"] == Decimal("20.00")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params",
    [
        {"tier": "tertiary"},
        {"tier": "primary", "by": "party"},  # a purchase's party is the supplier
        {"tier": "secondary", "by": "store"},
    ],
)
def test_endpoint_rejects_what_it_cannot_group(loaded, api, params):
    assert api.get("/api/analytics/returns/", params).status_code == 400
