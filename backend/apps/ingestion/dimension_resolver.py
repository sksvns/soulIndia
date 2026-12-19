"""Phase B: bulk resolve-or-create for dim_store/dim_product. Only runs
after Phase A validation has fully passed for the whole file (see
validation.py) -- "new product-line values are auto-created as dimension
rows during load, zero code changes" (docs/architecture.md, extensibility
principle), but only for files that are otherwise clean.
"""

from apps.masterdata.fit_mapping import mapped_fit, mapping_for
from apps.masterdata.models import DimCalendar, DimParty, DimProduct, DimSeason, DimStore


def resolve_stores(brand, rows: list[dict]) -> dict[str, int]:
    codes = {r["store_code"] for r in rows if r.get("store_code")}
    existing = {
        s.store_code: s.store_id for s in DimStore.objects.filter(brand=brand, store_code__in=codes)
    }

    missing = codes - existing.keys()
    if missing:
        first_row_by_code = {}
        for row in rows:
            code = row.get("store_code")
            if code in missing and code not in first_row_by_code:
                first_row_by_code[code] = row

        DimStore.objects.bulk_create(
            [
                DimStore(
                    brand=brand,
                    store_code=code,
                    store_name=row.get("store_name") or code,
                    city=row.get("city"),
                    state=row.get("state"),
                    zone=row.get("zone"),
                    store_type=row.get("store_type"),
                    distributor_name=row.get("distributor_name"),
                )
                for code, row in first_row_by_code.items()
            ]
        )
        existing.update(
            {
                s.store_code: s.store_id
                for s in DimStore.objects.filter(brand=brand, store_code__in=missing)
            }
        )
    return existing


def normalize_party_name(raw) -> str | None:
    """Strip and upper-case, the same treatment store_name already gets.

    The real files make this necessary rather than tidy: the same retailer
    arrives as "BOMBAY FASHION              -MADHUBANI" with whatever padding
    the export tool emitted that day. Without normalising, one shop becomes
    several parties and every total splits.
    """
    if raw is None:
        return None
    name = " ".join(str(raw).split()).upper()
    return name or None


def resolve_parties(brand, party_type: str, rows: list[dict]) -> dict[str, int]:
    """Resolve-or-create counterparties, keyed by normalised name.

    Name is the key because it is the only thing every real file supplies --
    Killer's purchase register has no supplier code and Pepe's secondary
    sheet has no retailer code. Attributes (code, GST, city) are written
    only when creating, never updated, matching how resolve_products already
    treats product attributes: whichever file arrives first wins, and a
    later file does not silently rewrite history.

    Returns {normalised name: party_id}.
    """
    names = {n for r in rows if (n := normalize_party_name(r.get("party_name")))}
    if not names:
        return {}

    existing = {
        p.party_name: p.party_id
        for p in DimParty.objects.filter(brand=brand, party_type=party_type, party_name__in=names)
    }

    missing = names - existing.keys()
    if missing:
        first_row_by_name = {}
        for row in rows:
            name = normalize_party_name(row.get("party_name"))
            if name in missing and name not in first_row_by_name:
                first_row_by_name[name] = row

        DimParty.objects.bulk_create(
            [
                DimParty(
                    brand=brand,
                    party_type=party_type,
                    party_name=name,
                    party_code=row.get("party_code"),
                    gst_no=row.get("gst_no"),
                    city=row.get("city"),
                )
                for name, row in first_row_by_name.items()
            ]
        )
        existing.update(
            {
                p.party_name: p.party_id
                for p in DimParty.objects.filter(
                    brand=brand, party_type=party_type, party_name__in=missing
                )
            }
        )
    return existing


def resolve_products(brand, rows: list[dict]) -> dict[str, int]:
    barcodes = {r["barcode"] for r in rows if r.get("barcode")}
    existing = {
        p.barcode: p.product_id
        for p in DimProduct.objects.filter(brand=brand, barcode__in=barcodes)
    }

    missing = barcodes - existing.keys()
    if missing:
        first_row_by_barcode = {}
        for row in rows:
            barcode = row.get("barcode")
            if barcode in missing and barcode not in first_row_by_barcode:
                first_row_by_barcode[barcode] = row

        # The client's fit mapping, when the brand has one: a new product
        # gets its mapped fit, and keeps the brand's spelling beside it.
        fits = mapping_for(brand)
        DimProduct.objects.bulk_create(
            [
                DimProduct(
                    brand=brand,
                    barcode=barcode,
                    article_code=row.get("article_code"),
                    category=row.get("category"),
                    sub_category=row.get("sub_category"),
                    gender=row.get("gender"),
                    fit=mapped_fit(fits, row.get("fit")) if fits else row.get("fit"),
                    extra={"raw_fit": row.get("fit")} if fits else {},
                    color=row.get("color"),
                    size=row.get("size"),
                    print_type=row.get("print_type"),
                )
                for barcode, row in first_row_by_barcode.items()
            ]
        )
        existing.update(
            {
                p.barcode: p.product_id
                for p in DimProduct.objects.filter(brand=brand, barcode__in=missing)
            }
        )
    return existing


def resolve_seasons(rows: list[dict]) -> dict[str, int]:
    """dim_season has no brand FK (plan.md Sec 3) -- season values are a
    shared global vocabulary, not brand-scoped. Rows with no season are
    simply skipped (season_id is nullable on fact_sales)."""
    codes = {r["season"] for r in rows if r.get("season")}
    if not codes:
        return {}

    existing = {s.season_code: s.season_id for s in DimSeason.objects.filter(season_code__in=codes)}
    missing = codes - existing.keys()
    if missing:
        DimSeason.objects.bulk_create([DimSeason(season_code=code) for code in missing])
        existing.update(
            {s.season_code: s.season_id for s in DimSeason.objects.filter(season_code__in=missing)}
        )
    return existing


def resolve_calendar_dates(rows: list[dict], date_field: str = "sale_date") -> dict:
    """dim_calendar is seeded once (Day 2, a wide fixed range) and never
    auto-extended here -- a sale_date outside that range means either a
    seeding gap that needs a deliberate fix, or a genuine data error (e.g. a
    garbled year), and either way should fail loudly rather than silently
    growing the calendar from whatever a file happens to contain.
    """
    dates = {r[date_field] for r in rows if r.get(date_field)}
    if not dates:
        return {}

    found = {c.date: c.date_id for c in DimCalendar.objects.filter(date__in=dates)}
    missing = dates - found.keys()
    if missing:
        example = sorted(missing)[0]
        raise ValueError(
            f"{len(missing)} {date_field} value(s) have no dim_calendar row (e.g. {example}); "
            f"re-run seed_calendar with a wider --start/--end range"
        )
    return found
