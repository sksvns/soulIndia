"""Idempotent load of an order sheet into fact_order.

The correction unit is (brand, season): an order sheet is a season's
whole order book (Pepe's OVD order sheet is "AW26"), re-sent as it
changes. Loading one replaces every order line already loaded for that
season, for every brand the sheet can carry -- the upload's brand and
every brand its config routes rows to (Pepe's sheet carries Pepe Kids
too). Every such brand, not just those with lines in this upload: a
revised sheet that drops all its Boys lines has cancelled those orders,
and keeping the old ones would show orders no one placed. Another
season's orders, or a brand the sheet never carries, are never touched.

Replacing a season that already has orders is an alteration of existing
data (ADR-0003): gated by ingestion.alter_existing_data and audited,
exactly as a sales or register replacement is. A season's first load is
never gated.
"""

from django.db import transaction
from django.db.models import Count

from apps.masterdata.models import DimBrand

from . import dimension_resolver
from .loader import _audit_and_require_permission
from .models import DataAlterationAudit, FactOrder
from .register_loader import _extra


def _brands_covered(batch) -> set[int]:
    rules = batch.config.validation_rules.get("brand_from") or []
    rules = rules if isinstance(rules, list) else [rules]
    codes = {batch.brand.brand_code} | {code for rule in rules for code in rule["values"].values()}
    return set(DimBrand.objects.filter(brand_code__in=codes).values_list("brand_id", flat=True))


def normalize_order_season(raw) -> str | None:
    """The season named at upload, written as dim_season holds it: "aw26 "
    and "AW26" are one season, not two."""
    if raw is None:
        return None
    return " ".join(str(raw).split()).upper() or None


def _order_extra(row: dict) -> dict:
    """The sheet's own category, kept on the line as well as given to the
    product. A product's category is whichever file created it first, and
    the registers word some differently ("TOP WEAR" where the order sheet
    says "Tees"); the variance report can then group by the client's own
    order categories, as his sample table does."""
    extra = _extra(row)
    if row.get("category"):
        extra["order_category"] = row["category"]
    if row.get("own_stock"):
        extra["own_stock"] = True
    return extra


def load_order_batch(batch, rows: list[dict]) -> list[dict]:
    """rows already carry party_id, product_id and (if the file splits
    brands) brand_id. Returns one summary per brand, for
    upload_batch.slices."""
    if not rows:
        return []
    season_code = batch.season
    # Soul India's own stock orders (e.g. "... - BUFFER"): part of the order
    # on the brand, but no retailer's, so the secondary tier leaves them out.
    own_stock = [
        needle.upper()
        for needle in (batch.config.validation_rules.get("own_stock") or {}).get(
            "party_contains", []
        )
    ]
    for row in rows:
        row["season"] = season_code
        name = (row.get("party_name") or "").upper()
        row["own_stock"] = any(needle in name for needle in own_stock)
    season_id = dimension_resolver.resolve_seasons(rows)[season_code]

    brand_ids = _brands_covered(batch)
    existing = (
        FactOrder.objects.filter(brand_id__in=brand_ids, season_id=season_id)
        .values("brand_id")
        .annotate(existing_row_count=Count("order_line_id"))
    )
    conflicts = [{**e, "season": season_code} for e in existing]
    if conflicts:
        _audit_and_require_permission(
            batch.uploaded_by,
            batch.brand,
            batch,
            DataAlterationAudit.Action.REPLACE,
            {"table": "fact_order", "seasons": conflicts},
            len(conflicts),
        )

    with transaction.atomic():
        FactOrder.objects.filter(brand_id__in=brand_ids, season_id=season_id).delete()
        FactOrder.objects.bulk_create(
            (
                FactOrder(
                    brand_id=row.get("brand_id") or batch.brand_id,
                    party_id=row["party_id"],
                    product_id=row["product_id"],
                    season_id=season_id,
                    quantity=row["quantity"],
                    unit_mrp=row.get("unit_mrp"),
                    mrp_value=row.get("mrp_value"),
                    order_line=row.get("order_line"),
                    extra=_order_extra(row),
                    upload_batch=batch,
                    source_row_no=row.get("_row_no"),
                )
                for row in rows
            ),
            batch_size=5000,
        )

    counts: dict[int, int] = {}
    for row in rows:
        brand_id = row.get("brand_id") or batch.brand_id
        counts[brand_id] = counts.get(brand_id, 0) + 1
    return [
        {"table": "fact_order", "brand_id": brand_id, "season": season_code, "row_count": count}
        for brand_id, count in sorted(counts.items())
    ]
