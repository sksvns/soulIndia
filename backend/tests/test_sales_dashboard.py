"""The Dashboard's Sales section, over data loaded through the real
register pipeline.

Against the real 15-30 Oct sales register the cards matched the file
exactly: 24,574 units sold / Rs 4,92,32,425.26 net / Rs 7,58,76,701 at MRP
/ Rs 27,85,252.86 tax, with retailers' returns of -392 units shown apart,
and R-16's return to the supplier absent (it belongs to purchases). The
retailer filter gave CHANDA MAMA. -HAJIPUR 578 units / Rs 11,93,501, as
the file does.
"""

from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.analytics.register_queries import register_filter_options, register_summary
from apps.masterdata.models import DimBrand, DocumentType
from tests import test_killer_secondary as sales_file
from tests.test_purchase_dashboard import _upload

OTHER_RETAILER = "CHANDA MAMA.                  -HAJIPUR"

# The shared fixture file -- GST-2052 (5 units), JKL-101 (4, Junior
# Killer), GSR-540 (-1, a retailer return) and R-16 (to the supplier) --
# plus one sale to a second retailer, so the retailer filter has
# something to exclude.
FILE = sales_file.FILE + [sales_file._line("GST-2060", "8909622414603", 7, party=OTHER_RETAILER)]

killer = sales_file.killer  # seeds brands, calendar and upload configs


@pytest.fixture
def loaded(killer, super_admin_user):
    _upload(
        killer,
        DocumentType.SECONDARY_SALES,
        sales_file._workbook(FILE),
        super_admin_user,
        "sales.xlsx",
    )
    return killer, DimBrand.objects.get(brand_code="JUNIOR_KILLER")


def _ids(*brands):
    return [b.brand_id for b in brands]


@pytest.mark.django_db
def test_cards_total_the_sales_with_retailer_returns_beside_them(loaded):
    """Each unit is 1,000 + 5% tax at MRP 2,624. R-16 is not here: it is
    a return to the supplier and was routed to purchases."""
    killer, _ = loaded

    summary = register_summary("secondary", _ids(killer), {})

    assert summary["total"] == {
        "quantity": 12,
        "net_value": Decimal("12600.00"),
        "mrp_value": Decimal("31488.00"),
        "tax_amount": Decimal("600.00"),
    }
    assert summary["returns"] == {
        "quantity": -1,
        "net_value": Decimal("-1050.00"),
        "mrp_value": Decimal("-2624.00"),
        "tax_amount": Decimal("-50.00"),
    }


@pytest.mark.django_db
def test_all_brands_combined_adds_junior_killer(loaded):
    killer, junior = loaded

    assert register_summary("secondary", _ids(junior), {})["total"]["quantity"] == 4
    assert register_summary("secondary", _ids(killer, junior), {})["total"]["quantity"] == 16


@pytest.mark.django_db
def test_retailer_filter_matches_the_normalised_name(loaded):
    killer, junior = loaded

    summary = register_summary(
        "secondary", _ids(killer, junior), {"party": "CHANDA MAMA. -HAJIPUR"}
    )

    assert summary["total"]["quantity"] == 7
    assert summary["returns"]["quantity"] == 0


@pytest.mark.django_db
def test_a_retailer_trading_under_two_brands_is_combined(loaded):
    """Killer and Junior Killer each hold their own row for the same
    retailer. With every brand selected, picking the retailer must count
    both -- matching by id would count only one."""
    killer, junior = loaded

    summary = register_summary(
        "secondary", _ids(killer, junior), {"party": "SHANKER REDYMADE STORE -SIT"}
    )

    assert summary["total"]["quantity"] == 9  # 5 Killer + 4 Junior Killer
    assert summary["returns"]["quantity"] == -1


@pytest.mark.django_db
def test_season_is_the_line_own(loaded):
    killer, _ = loaded

    assert (
        register_summary("secondary", _ids(killer), {"season": "AW26"})["total"]["quantity"] == 12
    )
    assert register_summary("secondary", _ids(killer), {"season": "SS26"})["total"]["quantity"] == 0


@pytest.mark.django_db
def test_filter_options_list_each_retailer_once(loaded):
    killer, junior = loaded

    options = register_filter_options("secondary", _ids(killer, junior))

    assert options["parties"] == ["CHANDA MAMA. -HAJIPUR", "SHANKER REDYMADE STORE -SIT"]
    assert options["seasons"] == ["AW26"]
    assert (options["date_min"], options["date_max"]) == ("2026-10-15", "2026-10-15")


@pytest.mark.django_db
def test_endpoints(loaded, data_inserter_user):
    api = APIClient()
    api.force_authenticate(user=data_inserter_user)

    summary = api.get("/api/analytics/sales/", {"brand_code": "KILLER"})
    options = api.get("/api/analytics/sales/filter-options/")

    assert summary.status_code == 200
    assert summary.data["total"]["quantity"] == 12
    assert summary.data["cache_hit"] is False
    assert len(options.data["parties"]) == 2
