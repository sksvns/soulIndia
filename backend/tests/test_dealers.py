"""The dealer master (client request, 5 Dec).

The client's real list (DEALER LIST SIS & MBO.xlsx, 418 dealers) imported
with nothing rejected. Its business types match the client's own SUMMARY
pivot exactly -- Killer MBO 217 / SIS 148 / TOI 35 / NEW SIS 2 (since
read as SIS, client 9 Dec), Junior
Killer SIS 57. 149 of the 171 retailers in the Oct sales register link
to a dealer. A re-import changes nothing. The Sales section's Business
Type split summed to the unfiltered 24,574 units: SIS 20,981, non-SIS
(MBO and TOI) 1,343, not on the list 2,250.

These tests use a workbook built to the same layout, including its two
"KILLER" columns and its "NA" cells.
"""

from io import BytesIO, StringIO

import pytest
from django.core.management import call_command
from openpyxl import Workbook
from rest_framework.test import APIClient

from apps.analytics.register_queries import register_filter_options, register_summary
from apps.masterdata.dealer_import import import_dealers
from apps.masterdata.models import Dealer, DealerBrand
from tests import test_killer_secondary as sales_file
from tests.test_purchase_dashboard import _upload

HEADERS = [
    "Row Labels", "PARTY NAME", "CITY NAME", "MOBILE NO.",
    "KILLER", "JUNIOR KILLER", "KILLER", "PEPE", "PEPE KIDS", "KRAUS",
]  # fmt: skip

ROWS = [
    # The retailer sales_file.FILE bills, padded as the ERP pads it.
    ["SHANKER REDYMADE STORE        -SIT", "SHANKER REDYMADE STORE -SIT", "SITAMARHI",
     9430008001, "ESIS170", "SIS", "MBO", "NA", "NA", "NA"],
    ["AALIYA GARMENTS               -JAMUI", "AALIYA GARMENTS -JAMUI", "JAMUI",
     9534316969, "MBO", "NA", "TOI", "NA", "NA", "NA"],
    # Pepe-only, no ERP name, no city: still a dealer.
    [None, "FAST FASHION _ PEPE JEANS", None, None, None, None, None, "SIS", "NA", "NA"],
    [None, None, "PATNA", None, None, None, None, None, None, None],  # no name
]  # fmt: skip


def _workbook(rows=ROWS, headers=HEADERS):
    wb = Workbook()
    wb.active.title = "SUMMARY"
    wb.active.append(["Count of PARTY NAME"])
    sheet = wb.create_sheet("LIST")
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


@pytest.fixture
def brands(db):
    call_command("seed_brands", stdout=StringIO())


def _types(dealer):
    return dict(dealer.brand_types.values_list("brand__brand_code", "business_type"))


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_import_reads_the_list_layout(brands):
    result = import_dealers(_workbook())

    assert (result.created, result.updated) == (3, 0)
    assert result.rejected == [{"row": 5, "reason": "No dealer name."}]

    shanker = Dealer.objects.get(name="SHANKER REDYMADE STORE -SIT")
    assert shanker.match_name == "SHANKER REDYMADE STORE -SIT"
    assert (shanker.city, shanker.mobile, shanker.dealer_code) == (
        "SITAMARHI",
        "9430008001",
        "ESIS170",
    )
    # The second KILLER column is the type; JUNIOR KILLER's is its own.
    assert _types(shanker) == {"KILLER": "MBO", "JUNIOR_KILLER": "SIS"}


@pytest.mark.django_db
def test_na_is_blank_and_mbo_in_the_code_column_is_no_code(brands):
    import_dealers(_workbook())

    aaliya = Dealer.objects.get(name="AALIYA GARMENTS -JAMUI")
    assert aaliya.dealer_code is None
    assert _types(aaliya) == {"KILLER": "TOI"}


@pytest.mark.django_db
def test_only_the_name_is_mandatory(brands):
    import_dealers(_workbook())

    pepe_only = Dealer.objects.get(name="FAST FASHION _ PEPE JEANS")
    assert (pepe_only.erp_name, pepe_only.city) == (None, None)
    assert pepe_only.match_name == "FAST FASHION _ PEPE JEANS"
    assert _types(pepe_only) == {"PEPE": "SIS"}


@pytest.mark.django_db
def test_reimport_updates_and_never_duplicates(brands):
    import_dealers(_workbook())
    shanker = Dealer.objects.get(name="SHANKER REDYMADE STORE -SIT")
    shanker.address = "Station Road"
    shanker.save()

    changed = [list(r) for r in ROWS]
    changed[0][6] = "SIS"  # Killer: MBO -> SIS
    changed[0][2] = None  # city blank in the newer file
    result = import_dealers(_workbook(changed))

    assert (result.created, result.updated, result.unchanged) == (0, 1, 2)
    assert Dealer.objects.count() == 3
    shanker.refresh_from_db()
    assert _types(shanker)["KILLER"] == "SIS"
    assert shanker.city == "SITAMARHI"  # a blank never erases
    assert shanker.address == "Station Road"  # nor does a column the file lacks


@pytest.mark.django_db
def test_new_sis_is_read_as_sis(brands):
    """The client, 9 Dec: "New SIS ignore kar do, call it SIS"."""
    row = list(ROWS[0])
    row[6] = "NEW SIS"

    import_dealers(_workbook([row]))

    assert _types(Dealer.objects.get())["KILLER"] == "SIS"


@pytest.mark.django_db
def test_toi_counts_as_non_sis_in_sales(sales_with_dealers):
    """Tagged TOI on the dealer, but the same treatment as MBO."""
    killer, junior = sales_with_dealers
    DealerBrand.objects.filter(brand=killer, business_type="MBO").update(business_type="TOI")

    non_sis = register_summary(
        "secondary", [killer.brand_id, junior.brand_id], {"business_type": "NON-SIS"}
    )

    assert non_sis["total"]["quantity"] == 5


@pytest.mark.django_db
def test_the_same_dealer_twice_in_one_file_is_reported(brands):
    result = import_dealers(_workbook([ROWS[0], ROWS[0]]))

    assert result.created == 1
    assert result.rejected[0]["row"] == 3
    assert "row 2" in result.rejected[0]["reason"]


@pytest.mark.django_db
def test_a_sheet_without_a_name_column_is_refused(brands):
    with pytest.raises(ValueError, match="PARTY NAME"):
        import_dealers(_workbook(headers=["A", "B"]))


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------


@pytest.fixture
def api(data_inserter_user):
    client = APIClient()
    client.force_authenticate(user=data_inserter_user)
    return client


@pytest.mark.django_db
def test_import_endpoint(brands, api):
    upload = _workbook()
    upload.name = "DEALER LIST.xlsx"

    response = api.post("/api/masterdata/dealers/import/", {"file": upload}, format="multipart")

    assert response.status_code == 200
    assert response.data["created"] == 3
    assert len(response.data["rejected"]) == 1


@pytest.mark.django_db
def test_import_endpoint_refuses_other_files(brands, api):
    upload = BytesIO(b"name,city")
    upload.name = "dealers.csv"

    response = api.post("/api/masterdata/dealers/import/", {"file": upload}, format="multipart")

    assert response.status_code == 400


@pytest.mark.django_db
def test_add_search_and_edit(brands, api):
    created = api.post(
        "/api/masterdata/dealers/",
        {
            "name": "Bombay Fashion",
            "city": "Madhubani",
            "brand_types": [{"brand_code": "KILLER", "business_type": "SIS"}],
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    dealer_id = created.data["dealer_id"]

    found = api.get("/api/masterdata/dealers/", {"search": "madhu"})
    assert [d["name"] for d in found.data["results"]] == ["Bombay Fashion"]

    edited = api.patch(
        f"/api/masterdata/dealers/{dealer_id}/",
        {
            "mobile": "9999999999",
            "brand_types": [
                {"brand_code": "KILLER", "business_type": "MBO"},
                {"brand_code": "PEPE", "business_type": "SIS"},
            ],
        },
        format="json",
    )
    assert edited.status_code == 200, edited.data
    dealer = Dealer.objects.get(pk=dealer_id)
    assert dealer.mobile == "9999999999"
    assert _types(dealer) == {"KILLER": "MBO", "PEPE": "SIS"}

    # A partial edit that does not send brand_types leaves them alone.
    api.patch(f"/api/masterdata/dealers/{dealer_id}/", {"city": "Darbhanga"}, format="json")
    assert DealerBrand.objects.filter(dealer=dealer).count() == 2


@pytest.mark.django_db
def test_a_duplicate_dealer_can_be_deleted_with_its_brand_types(brands, api):
    """The client's way to remove duplicates (20 Dec)."""
    import_dealers(_workbook())
    duplicate = Dealer.objects.get(name="AALIYA GARMENTS -JAMUI")

    response = api.delete(f"/api/masterdata/dealers/{duplicate.dealer_id}/")

    assert response.status_code == 204
    assert not Dealer.objects.filter(pk=duplicate.pk).exists()
    assert not DealerBrand.objects.filter(dealer_id=duplicate.pk).exists()
    assert Dealer.objects.count() == 2


@pytest.mark.django_db
def test_deleting_a_dealer_that_is_gone_is_a_404(brands, api):
    assert api.delete("/api/masterdata/dealers/999999/").status_code == 404


@pytest.mark.django_db
def test_a_deleted_dealers_retailer_reads_as_unlisted(sales_with_dealers):
    killer, junior = sales_with_dealers
    Dealer.objects.get(name="SHANKER REDYMADE STORE -SIT").delete()

    options = register_filter_options("secondary", [killer.brand_id, junior.brand_id])

    assert options["business_types"] == ["UNLISTED"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        {"name": "  "},
        {"name": "x", "brand_types": [{"brand_code": "KILLER", "business_type": "FRANCHISE"}]},
        {
            "name": "x",
            "brand_types": [
                {"brand_code": "KILLER", "business_type": "SIS"},
                {"brand_code": "KILLER", "business_type": "MBO"},
            ],
        },
    ],
)
def test_invalid_dealers_are_refused(brands, api, payload):
    assert api.post("/api/masterdata/dealers/", payload, format="json").status_code == 400


@pytest.mark.django_db
def test_a_second_dealer_with_the_same_name_is_refused(brands, api):
    api.post("/api/masterdata/dealers/", {"name": "Bombay Fashion"}, format="json")

    response = api.post("/api/masterdata/dealers/", {"name": "  BOMBAY   fashion "}, format="json")

    assert response.status_code == 400
    assert "name" in response.data


# --------------------------------------------------------------------------
# Linking to the sales register
# --------------------------------------------------------------------------


@pytest.fixture
def sales_with_dealers(brands, seed_calendar, super_admin_user):
    from apps.masterdata.models import DimBrand

    call_command("seed_upload_configs", stdout=StringIO())
    killer = DimBrand.objects.get(brand_code="KILLER")
    other = sales_file._line("GST-2060", "8909622414603", 7, party="UNKNOWN TRADERS -GAYA")
    _upload(
        killer,
        "secondary_sales",
        sales_file._workbook(sales_file.FILE + [other]),
        super_admin_user,
        "sales.xlsx",
    )
    import_dealers(_workbook())
    return killer, DimBrand.objects.get(brand_code="JUNIOR_KILLER")


@pytest.mark.django_db
def test_business_type_is_per_brand_and_the_split_sums_to_the_total(sales_with_dealers):
    """SHANKER is MBO for Killer and SIS for Junior Killer; UNKNOWN
    TRADERS is on no list."""
    ids = [b.brand_id for b in sales_with_dealers]

    options = register_filter_options("secondary", ids)["business_types"]
    parts = {
        t: register_summary("secondary", ids, {"business_type": t})["total"]["quantity"]
        for t in options
    }

    assert parts == {"NON-SIS": 5, "SIS": 4, "UNLISTED": 7}
    assert sum(parts.values()) == register_summary("secondary", ids, {})["total"]["quantity"]


@pytest.mark.django_db
def test_unlisted_retailers_are_listed(sales_with_dealers, api):
    response = api.get("/api/masterdata/dealers/unlisted-retailers/")

    assert [(r["party_name"], r["quantity"]) for r in response.data["results"]] == [
        ("UNKNOWN TRADERS -GAYA", 7)
    ]


@pytest.mark.django_db
def test_management_command(brands, tmp_path):
    path = tmp_path / "dealers.xlsx"
    path.write_bytes(_workbook().getvalue())
    out = StringIO()

    call_command("import_dealers", str(path), stdout=out)

    assert "3 created" in out.getvalue()
    assert "row 5: No dealer name." in out.getvalue()
