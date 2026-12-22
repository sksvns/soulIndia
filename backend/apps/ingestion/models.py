from django.conf import settings
from django.db import models

from apps.masterdata.models import (
    BrandUploadConfig,
    DimBrand,
    DimCalendar,
    DimParty,
    DimProduct,
    DimSeason,
    DimStore,
)


class UploadBatch(models.Model):
    """One uploaded file's provenance and lifecycle.

    `slices` records which (store, month) pairs this batch touched -- see
    ADR-0002 -- which is what the Day 6 loader iterates over, what targets
    MV refresh, and what a rollback undoes.
    """

    class Status(models.TextChoices):
        RECEIVED = "received", "Received"
        PARSING = "parsing", "Parsing"
        VALIDATING = "validating", "Validating"
        FAILED = "failed", "Failed"
        LOADED = "loaded", "Loaded"
        ROLLED_BACK = "rolled_back", "Rolled back"

    batch_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT, related_name="upload_batches")
    config = models.ForeignKey(
        BrandUploadConfig, on_delete=models.PROTECT, related_name="upload_batches"
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="upload_batches"
    )
    file_name = models.CharField(max_length=255)
    object_key = models.CharField(max_length=512)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RECEIVED)
    row_count = models.IntegerField(null=True, blank=True)
    error_count = models.IntegerField(null=True, blank=True)
    slices = models.JSONField(default=list, blank=True)
    error_report_key = models.CharField(max_length=512, null=True, blank=True)
    # The rejected rows grouped by column and problem, with Excel row
    # numbers -- what the Upload page lists so the file can be fixed and
    # uploaded again (error_report.summarize_errors).
    error_summary = models.JSONField(default=list, blank=True)
    # Set only for system-level failures (storage/DB errors, bugs) -- row-level
    # data-quality failures use error_count + error_report_key instead. Exists
    # so a batch can never go silently stuck: every failure is visible with a
    # reason, whether it's bad data or a system fault.
    failure_reason = models.TextField(null=True, blank=True)
    # Order uploads only: the season the order sheet is for. The sheet does
    # not say -- Pepe's is "AW26" by its file name alone -- so the person
    # uploading names it, and it is the unit a re-upload replaces.
    season = models.CharField(max_length=64, null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "upload_batch"
        permissions = [
            (
                "alter_existing_data",
                "Can replace or roll back sales data that is already loaded",
            ),
        ]

    def __str__(self):
        return f"batch#{self.batch_id} {self.brand.brand_code} {self.status}"


class FactSales(models.Model):
    """The partitioned fact table.

    Table is created and altered by hand-written SQL in migrations (see
    0001_create_fact_sales.py) because Django's schema editor has no concept
    of PostgreSQL declarative partitioning -- `managed = False` keeps Django
    from ever trying to run DDL against it. `sale_id` alone is unique (single
    shared sequence across all partitions) and is what Django treats as the
    ORM primary key; the real DB primary key is the composite
    (brand_id, sale_date, sale_id), because PostgreSQL requires a unique
    index on a partitioned table to include every partition-key column at
    every partitioning level (LIST(brand_id), then RANGE(sale_date) within
    each brand). See ADR-0002 for why there is deliberately no
    natural/business-column uniqueness constraint here.
    """

    sale_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.DO_NOTHING, db_column="brand_id")
    store = models.ForeignKey(DimStore, on_delete=models.DO_NOTHING, db_column="store_id")
    product = models.ForeignKey(DimProduct, on_delete=models.DO_NOTHING, db_column="product_id")
    date = models.ForeignKey(DimCalendar, on_delete=models.DO_NOTHING, db_column="date_id")
    sale_date = models.DateField()
    season = models.ForeignKey(
        DimSeason, on_delete=models.DO_NOTHING, db_column="season_id", null=True, blank=True
    )
    invoice_no = models.CharField(max_length=64)
    quantity = models.IntegerField()
    unit_mrp = models.DecimalField(max_digits=12, decimal_places=2)
    mrp_value = models.DecimalField(max_digits=14, decimal_places=2)
    net_value = models.DecimalField(max_digits=14, decimal_places=2)
    discount_value = models.DecimalField(max_digits=14, decimal_places=2)
    is_return = models.BooleanField(default=False)
    extra = models.JSONField(default=dict, blank=True)
    batch = models.ForeignKey(
        UploadBatch,
        on_delete=models.DO_NOTHING,
        db_column="upload_batch_id",
        null=True,
        blank=True,
        related_name="fact_rows",
    )
    source_row_no = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = False
        db_table = "fact_sales"

    def __str__(self):
        return f"sale#{self.sale_id} brand={self.brand_id} {self.sale_date}"


class FactPurchase(models.Model):
    """What the brand actually dispatched to Soul India -- the primary tier.

    Partitioned exactly like fact_sales (LIST by brand, then RANGE by date
    per financial year) and created by hand-written SQL for the same reason:
    Django's schema editor has no concept of declarative partitioning, so
    `managed = False` keeps it from ever running DDL here. The composite
    primary key (brand_id, bill_date, purchase_id) is required because
    PostgreSQL insists a unique index on a partitioned table includes every
    partition-key column at every level.

    Differences from fact_sales, each because the document is different:

    - `party` replaces `store`. A supplier is not a shop, and fact_sales'
      store_id is NOT NULL, so this could never have been the same table.
    - No `discount_value`. A purchase register records cost, not markdown.
      `item_rate` is what we paid per unit, `unit_mrp` what it retails at.
    - `tax_amount` exists, because the client asked for a Tax Amount card
      and the registers carry IGST/CGST/SGST.
    - `quantity` is allowed to be zero. The whole point of the variance
      report is to show that something ordered never arrived, and a sales
      file's zero-quantity rule would throw exactly those rows away.
    """

    purchase_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.DO_NOTHING, db_column="brand_id")
    party = models.ForeignKey(DimParty, on_delete=models.DO_NOTHING, db_column="party_id")
    product = models.ForeignKey(DimProduct, on_delete=models.DO_NOTHING, db_column="product_id")
    date = models.ForeignKey(DimCalendar, on_delete=models.DO_NOTHING, db_column="date_id")
    bill_date = models.DateField()
    season = models.ForeignKey(
        DimSeason, on_delete=models.DO_NOTHING, db_column="season_id", null=True, blank=True
    )
    bill_no = models.CharField(max_length=64)
    quantity = models.IntegerField()
    unit_mrp = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    mrp_value = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    item_rate = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    net_value = models.DecimalField(max_digits=14, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    is_return = models.BooleanField(default=False)
    extra = models.JSONField(default=dict, blank=True)
    batch = models.ForeignKey(
        UploadBatch,
        on_delete=models.DO_NOTHING,
        db_column="upload_batch_id",
        null=True,
        blank=True,
        related_name="purchase_rows",
    )
    source_row_no = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = False
        db_table = "fact_purchase"

    def __str__(self):
        return f"purchase#{self.purchase_id} brand={self.brand_id} {self.bill_date}"


class FactSecondary(models.Model):
    """What Soul India dispatched to retailers -- the secondary tier.

    Column-for-column the same as FactPurchase, partitioned and created by
    hand-written SQL the same way, so the register loader treats the two as
    one shape with a different table. `party` is a retailer here, kept
    separate from DimStore by decision (see dim_party).

    Sales returns from retailers live here as negative lines. Purchase
    returns to the brand do NOT, even when they arrive in this file: they
    are primary-tier movement and are routed to fact_purchase, negated, so
    both brands follow one sign convention (see apps.ingestion.backfill).
    """

    secondary_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.DO_NOTHING, db_column="brand_id")
    party = models.ForeignKey(DimParty, on_delete=models.DO_NOTHING, db_column="party_id")
    product = models.ForeignKey(DimProduct, on_delete=models.DO_NOTHING, db_column="product_id")
    date = models.ForeignKey(DimCalendar, on_delete=models.DO_NOTHING, db_column="date_id")
    bill_date = models.DateField()
    season = models.ForeignKey(
        DimSeason, on_delete=models.DO_NOTHING, db_column="season_id", null=True, blank=True
    )
    bill_no = models.CharField(max_length=64)
    quantity = models.IntegerField()
    unit_mrp = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    mrp_value = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    item_rate = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    net_value = models.DecimalField(max_digits=14, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    is_return = models.BooleanField(default=False)
    extra = models.JSONField(default=dict, blank=True)
    batch = models.ForeignKey(
        UploadBatch,
        on_delete=models.DO_NOTHING,
        db_column="upload_batch_id",
        null=True,
        blank=True,
        related_name="secondary_rows",
    )
    source_row_no = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = False
        db_table = "fact_secondary"

    def __str__(self):
        return f"secondary#{self.secondary_id} brand={self.brand_id} {self.bill_date}"


class DataAlterationAudit(models.Model):
    """Every attempt to replace, roll back, or filter-delete already-loaded
    sales data -- allowed or blocked. `ingestion.alter_existing_data` is the
    capability that gates this (Super Admin has it, since seed_roles gives
    Super Admin every permission that exists; Data Inserter does not, since
    it's not on that role's curated allowlist). A fresh load into empty
    slices is never audited here -- only genuine alterations of existing
    rows.

    `batch` is nullable because a filter-based delete (brand + product_line
    + financial_year + month, from the Delete Data page) can span every
    batch that ever loaded into that slice, not just one -- there's no
    single UploadBatch to point at, so the filter criteria and affected row
    count live in `details` instead.
    """

    class Action(models.TextChoices):
        REPLACE = "replace", "Replace existing slice(s)"
        ROLLBACK = "rollback", "Roll back batch"
        DELETE_FILTERED = "delete_filtered", "Delete by brand/product line/month/year filter"

    audit_id = models.BigAutoField(primary_key=True)
    batch = models.ForeignKey(
        UploadBatch,
        on_delete=models.CASCADE,
        related_name="alteration_audits",
        null=True,
        blank=True,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="alteration_audits"
    )
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT)
    action = models.CharField(max_length=16, choices=Action.choices)
    details = models.JSONField(default=dict, blank=True)
    allowed = models.BooleanField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "data_alteration_audit"

    def __str__(self):
        verb = "allowed" if self.allowed else "BLOCKED"
        return (
            f"{verb} {self.action}: {self.user} on {self.brand.brand_code} (batch #{self.batch_id})"
        )


class FactOrder(models.Model):
    """What retailers ordered, per EAN, for a season -- the "asked for" side
    of orders vs dispatch.

    One sheet serves both tiers (client, 9 Dec: "Dono same sheet hai,
    usme retailers ke naam se order honge"): the order Soul India places
    on the brand is the sum of its retailers' orders. So the primary tier
    compares the sum per EAN with fact_purchase, and the secondary tier
    compares each retailer's line with fact_secondary.

    `party` is the retailer as the sales register names it. Pepe's order
    sheet carries that name in its VLOOKUP column -- filled from the
    client's own NAME CORRECTION sheet -- so orders and sales meet on the
    same DimParty row; 23 of the sheet's 25 names match the register.

    Not partitioned and Django-managed, unlike the registers: a season's
    sheet is about 20,000 lines, and it is replaced whole -- by (brand,
    season) -- not by date or bill, so neither partition key would serve.
    No natural key on a line, for the same reason fact_sales has none: the
    real sheet repeats (store, EAN) pairs 248 times.
    """

    order_line_id = models.BigAutoField(primary_key=True)
    brand = models.ForeignKey(DimBrand, on_delete=models.PROTECT, related_name="+")
    party = models.ForeignKey(DimParty, on_delete=models.PROTECT, related_name="+")
    product = models.ForeignKey(DimProduct, on_delete=models.PROTECT, related_name="+")
    season = models.ForeignKey(DimSeason, on_delete=models.PROTECT, related_name="+")
    quantity = models.IntegerField()
    unit_mrp = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    mrp_value = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    # The sheet's LINE: MAIN LINE or FASHION BASIC.
    order_line = models.CharField(max_length=64, null=True, blank=True)
    extra = models.JSONField(default=dict, blank=True)
    upload_batch = models.ForeignKey(
        UploadBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    source_row_no = models.IntegerField(null=True, blank=True)

    class Meta:
        db_table = "fact_order"
        indexes = [
            models.Index(fields=["brand", "season"], name="fact_order_brand_season_idx"),
            models.Index(fields=["party", "product"], name="fact_order_party_product_idx"),
        ]
