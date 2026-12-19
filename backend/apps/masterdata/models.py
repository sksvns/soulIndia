from decimal import Decimal

from django.db import models

DEFAULT_GROSS_EARNING_PCT = Decimal("5.00")


class DocumentType(models.TextChoices):
    """What kind of document a file is, alongside which brand and product
    line it belongs to.

    Phase 1 only ever ingested one kind -- retailer sell-through -- so the
    kind was implicit and a config was keyed by (brand, product_line) alone.
    Phase 2 adds the two tiers above it plus warehouse stock and the orders
    they are all measured against, and those arrive as separate files with
    completely different columns. The kind therefore has to be an explicit
    axis rather than something inferred from the file.

    TERTIARY_SALES is the default so every existing config and batch keeps
    its current meaning without a data migration.
    """

    TERTIARY_SALES = "tertiary_sales", "Tertiary sales (retailer to customer)"
    PRIMARY_PURCHASE = "primary_purchase", "Primary purchase (supplier to us)"
    SECONDARY_SALES = "secondary_sales", "Secondary sales (us to retailer)"
    ORDER = "order", "Order placed on the brand"
    CLOSING_STOCK = "closing_stock", "Closing stock on hand"


class SalePeriod(models.TextChoices):
    """The three selling phases the client names. Module level rather
    than nested in BrandSalePeriod so the values are reachable from that
    model's Meta.constraints (a nested class body can't see its
    enclosing class's namespace) and importable elsewhere."""

    ATV = "ATV", "ATV"
    EOSS = "EOSS", "EOSS"
    FRESH = "FRESH", "Fresh"


class DimBrand(models.Model):
    brand_id = models.BigAutoField(primary_key=True)
    brand_code = models.CharField(max_length=32, unique=True)
    brand_name = models.CharField(max_length=128)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "dim_brand"

    def __str__(self):
        return self.brand_code


class BrandUploadConfig(models.Model):
    """Maps a (brand, product_line, document_type)'s source columns to
    canonical fields.

    Not versioned over time -- file formats are stable per the client, so
    each (brand, product_line, document_type) has exactly one active config.

    document_type defaults to tertiary sales, which is what every Phase 1
    config is, so existing rows keep their meaning untouched.
    """

    config_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT, related_name="upload_configs")
    product_line = models.CharField(max_length=32)
    document_type = models.CharField(
        max_length=24,
        choices=DocumentType.choices,
        default=DocumentType.TERTIARY_SALES,
    )
    name = models.CharField(max_length=128)
    column_map = models.JSONField()
    date_source = models.CharField(max_length=64)
    validation_rules = models.JSONField(default=dict, blank=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_upload_config"
        constraints = [
            models.UniqueConstraint(
                fields=["brand", "product_line", "document_type"],
                name="uniq_brand_product_line_document_config",
            ),
        ]

    def __str__(self):
        return f"{self.brand.brand_code}/{self.product_line}/{self.document_type}"


class GrossEarningBasis(models.TextChoices):
    """What a gross-earning % is applied to (client, 20 Dec). Only the two
    values every brand's sell-through file carries: MRP value and net sale
    value. TSP, MSP and a net-of-GST NRV were also asked for; none is in
    the data, so each waits on the client's definition rather than being
    offered and silently computed on something else."""

    MRP = "MRP", "MRP"
    NSV = "NSV", "Net Sales"


class BrandGrossEarningRate(models.Model):
    """A brand's gross-earning percentage for a date range -- period-
    aware, not one flat value: a brand can have several of these over
    time, and the Dashboard's Gross Earning stat (apps.analytics.queries.
    gross_earning) applies whichever period was actually in effect on
    each sale's own date. Any date not covered by an explicit period
    here falls back to DEFAULT_GROSS_EARNING_PCT.

    Periods for the same brand are never allowed to overlap -- adding or
    editing one that would overlap existing period(s) truncates/splits/
    deletes them instead (apps.masterdata.gross_earning_rates), always
    previewed and confirmed by the user first, never silent.
    """

    rate_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(
        DimBrand, on_delete=models.PROTECT, related_name="gross_earning_rates"
    )
    start_date = models.DateField()
    end_date = models.DateField(
        blank=True, null=True, help_text="Open-ended (in effect indefinitely) if blank."
    )
    percentage = models.DecimalField(max_digits=5, decimal_places=2)
    # MRP for every period that existed before the choice did -- what the
    # tile already showed (client, 25 Nov: "just change it to MRP").
    basis = models.CharField(
        max_length=8, choices=GrossEarningBasis.choices, default=GrossEarningBasis.MRP
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_gross_earning_rate"
        ordering = ["brand", "start_date"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__isnull=True)
                | models.Q(end_date__gte=models.F("start_date")),
                name="gross_earning_rate_end_after_start",
            ),
        ]

    def __str__(self):
        end = self.end_date.isoformat() if self.end_date else "open"
        return f"{self.brand.brand_code} {self.start_date.isoformat()}..{end} @ {self.percentage}%"


class BrandSalePeriod(models.Model):
    """A brand's configured selling window: which sale period (ATV/EOSS/
    FRESH) ran for which season, between which dates. This is what the
    Dashboard's Season > Sale Period filter narrows every number down to.

    `season_label` is a NEW field the admin types on the Setup screen,
    deliberately *not* DimSeason/season_code. That one is brand-supplied
    vocabulary trusted as-is off the sales file ("SS23", but also
    "FASHION BASICS" and "CORE"), it's globally unique with no brand FK
    so one code can't hold different dates per brand, and Kraus supplies
    none at all. Two different concepts, two different fields, two
    different filter keys -- see apps.analytics.filters.
    SALE_PERIOD_FILTER_KEYS.

    Unlike BrandGrossEarningRate these are allowed to overlap, and there
    is deliberately no truncate/split/delete machinery. A gross-earning
    rate has to resolve one date to exactly one percentage, so overlap
    there is ambiguity to be resolved. Here the user names (brand,
    season, sale period) explicitly and the config is read as a
    set-membership test, so two EOSS waves inside one season are a
    legitimate union, and an ATV window overlapping an EOSS window is
    simply two answers to two different questions.
    """

    sale_period_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT, related_name="sale_periods")
    season_label = models.CharField(
        max_length=4, help_text="Exactly four characters, e.g. SS26. Stored upper-cased."
    )
    sale_period = models.CharField(max_length=8, choices=SalePeriod.choices)
    start_date = models.DateField()
    end_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_sale_period"
        ordering = ["brand", "start_date", "season_label", "sale_period"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="sale_period_end_after_start",
            ),
            # The client's rule ("will always be 4 chars long"), enforced
            # on length only -- the label is free-form text, so no
            # character-class restriction beyond that. The serializer
            # strips and upper-cases before this ever sees the value.
            models.CheckConstraint(
                condition=models.Q(season_label__regex=r"^.{4}$"),
                name="sale_period_season_label_is_four_characters",
            ),
            # `choices` is validation-layer only -- Django creates no DB
            # constraint for it, and this table is also written from the
            # admin and from data migrations.
            models.CheckConstraint(
                condition=models.Q(sale_period__in=[c.value for c in SalePeriod]),
                name="sale_period_is_a_known_value",
            ),
            # Deliberately NOT unique on (brand, season_label,
            # sale_period) -- see the class docstring. This narrower one
            # is only a double-submit guard.
            models.UniqueConstraint(
                fields=["brand", "season_label", "sale_period", "start_date"],
                name="uniq_brand_season_sale_period_start",
            ),
        ]
        indexes = [
            models.Index(
                fields=["brand", "season_label", "sale_period"],
                name="brand_sale_period_lookup",
            ),
        ]

    def __str__(self):
        return (
            f"{self.brand.brand_code} {self.season_label}/{self.sale_period} "
            f"{self.start_date.isoformat()}..{self.end_date.isoformat()}"
        )


class DimStore(models.Model):
    store_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT, related_name="stores")
    store_code = models.CharField(max_length=32)
    store_name = models.CharField(max_length=255)
    city = models.CharField(max_length=128, blank=True, null=True)
    state = models.CharField(max_length=128, blank=True, null=True)
    zone = models.CharField(max_length=64, blank=True, null=True)
    store_type = models.CharField(max_length=64, blank=True, null=True)
    distributor_name = models.CharField(max_length=255, blank=True, null=True)
    extra = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "dim_store"
        constraints = [
            models.UniqueConstraint(fields=["brand", "store_code"], name="uniq_brand_store_code"),
        ]

    def __str__(self):
        return f"{self.brand.brand_code}/{self.store_code}"


class PartyType(models.TextChoices):
    """Which side of a trade a counterparty sits on.

    Kept on one table rather than split into dim_supplier and dim_retailer:
    the two would be near-identical, and the client's own files call both
    "PARTY NAME". A single table also leaves the door open to joining the
    tiers later -- a decision deliberately deferred -- without a migration.
    """

    SUPPLIER = "supplier", "Supplier (we buy from them)"
    RETAILER = "retailer", "Retailer (we sell to them)"


class DimParty(models.Model):
    """A trading counterparty: the brand we buy from, or the retailer we
    sell to.

    Deliberately NOT DimStore. A store is where a consumer buys, which is
    what the tertiary data measures; fact_sales.store_id is NOT NULL and a
    supplier is not a store. The retailers here also stay separate from
    DimStore by decision -- the same shop can appear in both populations
    under differently-written names, and matching them was judged not worth
    the risk of wrongly merging two businesses.

    Identity is the name, because it is the only thing every file supplies.
    Killer's purchase register has no supplier code at all, and Pepe's
    secondary sheet has no retailer code; only Killer's secondary register
    carries a GST number. The name is normalised (stripped, upper-cased) on
    the way in, the same treatment store_name already gets.
    """

    party_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT, related_name="parties")
    party_type = models.CharField(max_length=16, choices=PartyType.choices)
    party_name = models.CharField(max_length=255)
    # Everything below is an attribute, never identity -- each is absent
    # from at least one of the real files.
    party_code = models.CharField(max_length=64, blank=True, null=True)
    gst_no = models.CharField(max_length=32, blank=True, null=True)
    city = models.CharField(max_length=128, blank=True, null=True)
    extra = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "dim_party"
        ordering = ["brand", "party_type", "party_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["brand", "party_type", "party_name"],
                name="uniq_brand_party_type_name",
            ),
        ]
        indexes = [
            models.Index(fields=["brand", "party_type"], name="dim_party_brand_type_idx"),
        ]

    def __str__(self):
        return f"{self.brand.brand_code}/{self.party_type}/{self.party_name}"


class DimProduct(models.Model):
    product_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT, related_name="products")
    barcode = models.CharField(max_length=64)
    article_code = models.CharField(max_length=128, blank=True, null=True)
    category = models.CharField(max_length=128, blank=True, null=True)
    sub_category = models.CharField(max_length=128, blank=True, null=True)
    gender = models.CharField(max_length=32, blank=True, null=True)
    fit = models.CharField(max_length=64, blank=True, null=True)
    color = models.CharField(max_length=64, blank=True, null=True)
    size = models.CharField(max_length=32, blank=True, null=True)
    print_type = models.CharField(max_length=64, blank=True, null=True)
    extra = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "dim_product"
        constraints = [
            models.UniqueConstraint(fields=["brand", "barcode"], name="uniq_brand_barcode"),
        ]

    def __str__(self):
        return f"{self.brand.brand_code}/{self.barcode}"


class DimCalendar(models.Model):
    date_id = models.BigAutoField(primary_key=True)
    date = models.DateField(unique=True)
    day = models.PositiveSmallIntegerField()
    month_no = models.PositiveSmallIntegerField()
    month_name = models.CharField(max_length=16)
    quarter = models.PositiveSmallIntegerField(help_text="Fiscal quarter: Apr-Jun=1 .. Jan-Mar=4")
    financial_year = models.CharField(max_length=8, help_text="e.g. '23-24', Apr-Mar")

    class Meta:
        db_table = "dim_calendar"

    def __str__(self):
        return self.date.isoformat()


class DimSeason(models.Model):
    """Season values as supplied by brands, trusted as-is -- never derived from the date."""

    season_id = models.BigAutoField(primary_key=True)
    season_code = models.CharField(max_length=64, unique=True)
    season_type = models.CharField(max_length=32, blank=True, null=True)
    season_year = models.PositiveSmallIntegerField(blank=True, null=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "dim_season"

    def __str__(self):
        return self.season_code


class AttributeRegistry(models.Model):
    """Declares which canonical attributes the filter/analytics layer exposes."""

    attr_id = models.BigAutoField(primary_key=True)
    canonical_name = models.CharField(max_length=64, unique=True)
    source = models.CharField(max_length=255)
    is_filterable = models.BooleanField(default=True)
    is_dimension = models.BooleanField(default=True)
    data_type = models.CharField(max_length=32)
    active = models.BooleanField(default=True)

    class Meta:
        db_table = "attribute_registry"

    def __str__(self):
        return self.canonical_name


class BusinessType(models.TextChoices):
    """How a dealer stocks a brand, as the client's dealer list records it
    -- per brand, so one shop can be SIS for Killer and MBO for Pepe.

    The client, 9 Dec: "New SIS ignore kar do, call it SIS", so there is
    no NEW SIS -- the import reads it as SIS. "MBO and MBO TOI has same
    treatment ... tagged separately but no separate logic needed": TOI
    stays a tag of its own, and NON_SIS_TYPES puts it with MBO wherever a
    rule applies.
    """

    SIS = "SIS", "SIS"
    MBO = "MBO", "MBO"
    TOI = "TOI", "TOI"


# Everything that is not SIS, for the SIS / non-SIS split the
# requirements mark IMPORTANT.
NON_SIS_TYPES = (BusinessType.MBO, BusinessType.TOI)


class Dealer(models.Model):
    """A retailer Soul India sells to, as the client's own dealer list
    describes it -- the source of truth for retailer details (client
    request, 5 Dec), maintained on the Setup screen.

    Linked to the sales register by name, not by a foreign key: a
    register's retailers are DimParty rows created by whatever file
    arrived first, and the dealer list can be imported before or after
    any of them. match_name is the ERP name normalised exactly as
    DimParty.party_name is, so the join is an equality whichever came
    first. On the client's list that links 149 of the 171 retailers
    already loaded; the rest are listed on the Setup screen.

    Only the name is mandatory (6 Dec): 61 dealers on the list have no
    city, and mobile, GST and address are free text the client fills in
    as he has them.
    """

    dealer_id = models.BigAutoField(primary_key=True)
    name = models.CharField(max_length=255)
    # The name as the ERP writes it on bills, e.g. "BOMBAY FASHION
    # -MADHUBANI". Optional: blank means the dealer's own name is used.
    erp_name = models.CharField(max_length=255, blank=True, null=True)
    match_name = models.CharField(max_length=255, unique=True, editable=False)
    city = models.CharField(max_length=128, blank=True, null=True)
    mobile = models.CharField(max_length=32, blank=True, null=True)
    gst_no = models.CharField(max_length=32, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    dealer_code = models.CharField(max_length=64, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dim_dealer"
        ordering = ["name"]

    def __str__(self):
        return self.name

    @staticmethod
    def match_name_for(name: str | None, erp_name: str | None) -> str | None:
        # Imported here: ingestion imports masterdata, not the reverse.
        from apps.ingestion.dimension_resolver import normalize_party_name

        return normalize_party_name(erp_name) or normalize_party_name(name)

    def save(self, *args, **kwargs):
        self.match_name = self.match_name_for(self.name, self.erp_name)
        super().save(*args, **kwargs)


class DealerBrand(models.Model):
    dealer = models.ForeignKey(Dealer, on_delete=models.CASCADE, related_name="brand_types")
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT, related_name="dealer_types")
    business_type = models.CharField(max_length=16, choices=BusinessType.choices)

    class Meta:
        db_table = "dealer_brand"
        constraints = [
            models.UniqueConstraint(fields=["dealer", "brand"], name="uniq_dealer_brand"),
        ]
        indexes = [models.Index(fields=["brand", "business_type"], name="dealer_brand_type_idx")]


# Where a fit the client's mapping does not name goes, and where a product
# with no fit goes: "NA should go on other fits" (client, 20 Dec).
OTHER_FIT = "OTHERS"


class FitMapping(models.Model):
    """The client's own fit list (20 Dec): Killer's export alone carries
    112 fit spellings ("BIG/B C/P SLIM FIT", "KS-071 F/S SLENDER FIT"...),
    which made every Fit filter unusable. He mapped each to one of about 30
    real fits; a fit he left blank, or a product with none, is OTHERS.

    Applied to dim_product.fit itself (see masterdata.fit_mapping), so
    every page, filter and view shows the mapped fit with no query aware of
    it. The fit as the brand wrote it is kept on the product
    (extra["raw_fit"]), so a corrected mapping re-applies cleanly.

    Per brand: the same spelling can mean different fits in different
    brands' catalogues. A brand with no rows here is left untouched --
    Kraus has no fit data, and OTHERS on every Kraus product would be
    noise.
    """

    brand = models.ForeignKey(DimBrand, on_delete=models.CASCADE, related_name="fit_mappings")
    # Upper-cased, whitespace collapsed -- the form apply_fit_mapping looks up.
    raw_fit = models.CharField(max_length=64)
    fit = models.CharField(max_length=64)

    class Meta:
        db_table = "fit_mapping"
        constraints = [
            models.UniqueConstraint(fields=["brand", "raw_fit"], name="uniq_brand_raw_fit"),
        ]
