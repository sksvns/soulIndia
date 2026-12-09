"""Which brands an upload can touch."""

from apps.masterdata.models import DimBrand


def brands_covered(batch) -> set[int]:
    """The upload's brand and every brand its config routes rows to
    (brand_from) -- Killer's files carry Junior Killer, Pepe's carry Pepe
    Kids. A re-upload replaces across all of them, not just the brands its
    rows happen to land in this time: a revised order sheet with no Boys
    lines has cancelled Pepe Kids' orders, and a sales bill whose brand
    rule changed must not survive under the brand it used to be filed in.
    """
    rules = batch.config.validation_rules.get("brand_from") or []
    rules = rules if isinstance(rules, list) else [rules]
    codes = {batch.brand.brand_code} | {code for rule in rules for code in rule["values"].values()}
    return set(DimBrand.objects.filter(brand_code__in=codes).values_list("brand_id", flat=True))
