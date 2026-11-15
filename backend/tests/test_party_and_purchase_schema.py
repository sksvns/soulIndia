"""The party dimension, the purchase fact table, and the partition helper
now that it serves more than one table.

The party name normalisation is the part worth guarding hardest. The real
files pad names inconsistently -- "BOMBAY FASHION              -MADHUBANI"
-- and without normalising, one shop becomes several parties and every
total silently splits.
"""

from datetime import date
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction

from apps.ingestion import partitioning
from apps.ingestion.dimension_resolver import normalize_party_name, resolve_parties
from apps.masterdata.models import DimBrand, DimParty, PartyType


@pytest.fixture
def brands(db):
    call_command("seed_brands", stdout=StringIO())
    return {
        "killer": DimBrand.objects.get(brand_code="KILLER"),
        "pepe": DimBrand.objects.get(brand_code="PEPE"),
    }


# --------------------------------------------------------------------------
# Name normalisation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("BOMBAY FASHION              -MADHUBANI", "BOMBAY FASHION -MADHUBANI"),
        ("  Daftari Textiles Pvt Ltd  ", "DAFTARI TEXTILES PVT LTD"),
        ("KEWAL KIRAN\tCLOTHING", "KEWAL KIRAN CLOTHING"),
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_party_names_are_normalised(raw, expected):
    assert normalize_party_name(raw) == expected


@pytest.mark.django_db
def test_the_same_retailer_written_two_ways_is_one_party(brands):
    """The failure this prevents: inconsistent padding splitting one shop
    into several parties, which splits every total that follows."""
    rows = [
        {"party_name": "BOMBAY FASHION              -MADHUBANI"},
        {"party_name": "bombay fashion -madhubani"},
        {"party_name": "  BOMBAY FASHION -MADHUBANI  "},
    ]

    resolved = resolve_parties(brands["killer"], PartyType.RETAILER, rows)

    assert len(resolved) == 1
    assert DimParty.objects.filter(brand=brands["killer"]).count() == 1


# --------------------------------------------------------------------------
# The dimension
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_resolve_parties_creates_then_reuses(brands):
    rows = [{"party_name": "KEWAL KIRAN CLOTHING", "city": "MUMBAI"}]

    first = resolve_parties(brands["killer"], PartyType.SUPPLIER, rows)
    second = resolve_parties(brands["killer"], PartyType.SUPPLIER, rows)

    assert first == second
    assert DimParty.objects.count() == 1
    assert DimParty.objects.get().city == "MUMBAI"


@pytest.mark.django_db
def test_a_supplier_and_a_retailer_may_share_a_name(brands):
    """They do, in the real data: Kewal Kiran appears as the supplier on the
    purchase register and again as the counterparty on purchase-return lines
    in the sales register. Two roles, two rows, deliberately."""
    rows = [{"party_name": "KEWAL KIRAN CLOTHING"}]

    resolve_parties(brands["killer"], PartyType.SUPPLIER, rows)
    resolve_parties(brands["killer"], PartyType.RETAILER, rows)

    assert DimParty.objects.filter(party_name="KEWAL KIRAN CLOTHING").count() == 2


@pytest.mark.django_db
def test_parties_are_scoped_to_their_brand(brands):
    rows = [{"party_name": "SHARED NAME"}]

    resolve_parties(brands["killer"], PartyType.RETAILER, rows)
    resolve_parties(brands["pepe"], PartyType.RETAILER, rows)

    assert DimParty.objects.filter(party_name="SHARED NAME").count() == 2


@pytest.mark.django_db
def test_the_same_party_cannot_be_created_twice(brands):
    DimParty.objects.create(
        brand=brands["killer"], party_type=PartyType.SUPPLIER, party_name="KEWAL KIRAN"
    )

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            DimParty.objects.create(
                brand=brands["killer"], party_type=PartyType.SUPPLIER, party_name="KEWAL KIRAN"
            )


@pytest.mark.django_db
def test_attributes_are_written_on_create_but_never_rewritten(brands):
    """Matches how resolve_products already treats product attributes --
    whichever file arrives first wins, and a later file does not silently
    rewrite history."""
    resolve_parties(brands["killer"], PartyType.RETAILER, [{"party_name": "SHOP", "city": "PATNA"}])
    resolve_parties(brands["killer"], PartyType.RETAILER, [{"party_name": "SHOP", "city": "GAYA"}])

    assert DimParty.objects.get(party_name="SHOP").city == "PATNA"


# --------------------------------------------------------------------------
# The fact table and its partitions
# --------------------------------------------------------------------------


@pytest.mark.django_db
def test_fact_purchase_partitions_through_the_shared_helper(brands):
    """The helper was hardcoded to fact_sales/sale_date. It now takes the
    table and range column, so one implementation serves both rather than
    two copies drifting apart."""
    brand_id = brands["killer"].brand_id

    name = partitioning.ensure_partition_for_date(
        brand_id, date(2026, 10, 15), table="fact_purchase", range_column="bill_date"
    )

    assert name == f"fact_purchase_b{brand_id}_fy2627"
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_class WHERE relname = %s", [name])
        assert cursor.fetchone() is not None


@pytest.mark.django_db
def test_partition_helper_still_defaults_to_fact_sales(brands):
    """Every Phase 1 caller passes no table at all and must be unaffected."""
    brand_id = brands["pepe"].brand_id

    name = partitioning.ensure_partition_for_date(brand_id, date(2026, 10, 15))

    assert name == f"fact_sales_b{brand_id}_fy2627"


@pytest.mark.django_db
def test_sales_and_purchase_partitions_do_not_collide(brands):
    """Same brand, same financial year, two tables -- the partition names
    must differ or the second CREATE fails."""
    brand_id = brands["killer"].brand_id

    sales = partitioning.ensure_partition_for_date(brand_id, date(2026, 10, 15))
    purchase = partitioning.ensure_partition_for_date(
        brand_id, date(2026, 10, 15), table="fact_purchase", range_column="bill_date"
    )

    assert sales != purchase


@pytest.mark.django_db
def test_a_zero_quantity_purchase_row_is_accepted(brands, seed_calendar):
    """fact_sales rejects zero quantity as a data-quality problem. Here it
    is the point: "ordered 5,000, received none" is a zero-quantity row, and
    the variance report exists to show exactly that."""
    from apps.ingestion.models import FactPurchase
    from apps.masterdata.models import DimCalendar, DimProduct

    brand = brands["killer"]
    partitioning.ensure_partition_for_date(
        brand.brand_id, date(2026, 10, 15), table="fact_purchase", range_column="bill_date"
    )
    party = DimParty.objects.create(
        brand=brand, party_type=PartyType.SUPPLIER, party_name="KEWAL KIRAN"
    )
    product = DimProduct.objects.create(brand=brand, barcode="8909544220221")

    row = FactPurchase.objects.create(
        brand=brand,
        party=party,
        product=product,
        date=DimCalendar.objects.get(date=date(2026, 10, 15)),
        bill_date=date(2026, 10, 15),
        bill_no="KGD1-17160",
        quantity=0,
        net_value=0,
    )

    assert row.purchase_id is not None
    assert FactPurchase.objects.filter(quantity=0).count() == 1
