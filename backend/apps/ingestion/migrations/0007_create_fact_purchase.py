"""Creates the partitioned fact_purchase table.

Hand-written for the same reason 0001_create_fact_sales.py is: Django's
schema editor has no concept of PostgreSQL declarative partitioning, and its
autodetector silently drops ForeignKey fields when generating CreateModel for
an unmanaged model. SeparateDatabaseAndState keeps Django's ORM state in sync
with the model while the real DDL runs as plain SQL.

Partitioned LIST(brand_id) then RANGE(bill_date), exactly like fact_sales, so
apps.ingestion.partitioning manages both through the same helpers.

Two deliberate differences from fact_sales, both because a purchase register
is a different document:

- quantity has no CHECK forbidding zero. "Ordered 5,000, received none" is a
  zero-quantity row, and it is precisely what the variance report exists to
  show.
- the money columns that a purchase register does not carry (mrp_value,
  unit_mrp, item_rate, tax_amount) are NULLable rather than NOT NULL, because
  the two real registers disagree about which of them they supply.
"""

import django.db.models.deletion
from django.db import migrations, models

CREATE_FACT_PURCHASE_SQL = """
CREATE TABLE fact_purchase (
    purchase_id BIGSERIAL,
    brand_id BIGINT NOT NULL REFERENCES dim_brand(brand_id),
    party_id BIGINT NOT NULL REFERENCES dim_party(party_id),
    product_id BIGINT NOT NULL REFERENCES dim_product(product_id),
    date_id BIGINT NOT NULL REFERENCES dim_calendar(date_id),
    bill_date DATE NOT NULL,
    season_id BIGINT NULL REFERENCES dim_season(season_id),
    bill_no VARCHAR(64) NOT NULL,
    quantity INTEGER NOT NULL,
    unit_mrp NUMERIC(12, 2) NULL,
    mrp_value NUMERIC(14, 2) NULL,
    item_rate NUMERIC(12, 2) NULL,
    net_value NUMERIC(14, 2) NOT NULL,
    tax_amount NUMERIC(14, 2) NULL,
    is_return BOOLEAN NOT NULL DEFAULT FALSE,
    extra JSONB NOT NULL DEFAULT '{}'::jsonb,
    upload_batch_id BIGINT NULL REFERENCES upload_batch(batch_id),
    source_row_no INTEGER NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (brand_id, bill_date, purchase_id)
) PARTITION BY LIST (brand_id);

CREATE INDEX fact_purchase_party_bill_product_idx
    ON fact_purchase (party_id, bill_no, product_id);
CREATE INDEX fact_purchase_party_id_idx ON fact_purchase (party_id);
CREATE INDEX fact_purchase_product_id_idx ON fact_purchase (product_id);
CREATE INDEX fact_purchase_date_id_idx ON fact_purchase (date_id);
CREATE INDEX fact_purchase_season_id_idx ON fact_purchase (season_id);
CREATE INDEX fact_purchase_upload_batch_id_idx ON fact_purchase (upload_batch_id);
CREATE INDEX fact_purchase_bill_date_brin_idx ON fact_purchase USING BRIN (bill_date);
"""

DROP_FACT_PURCHASE_SQL = "DROP TABLE IF EXISTS fact_purchase CASCADE;"


class Migration(migrations.Migration):
    dependencies = [
        ("ingestion", "0006_alter_dataalterationaudit_action_and_more"),
        ("masterdata", "0005_dimparty"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="FactPurchase",
                    fields=[
                        ("purchase_id", models.BigAutoField(primary_key=True, serialize=False)),
                        ("bill_date", models.DateField()),
                        ("bill_no", models.CharField(max_length=64)),
                        ("quantity", models.IntegerField()),
                        (
                            "unit_mrp",
                            models.DecimalField(
                                blank=True, decimal_places=2, max_digits=12, null=True
                            ),
                        ),
                        (
                            "mrp_value",
                            models.DecimalField(
                                blank=True, decimal_places=2, max_digits=14, null=True
                            ),
                        ),
                        (
                            "item_rate",
                            models.DecimalField(
                                blank=True, decimal_places=2, max_digits=12, null=True
                            ),
                        ),
                        ("net_value", models.DecimalField(decimal_places=2, max_digits=14)),
                        (
                            "tax_amount",
                            models.DecimalField(
                                blank=True, decimal_places=2, max_digits=14, null=True
                            ),
                        ),
                        ("is_return", models.BooleanField(default=False)),
                        ("extra", models.JSONField(blank=True, default=dict)),
                        ("source_row_no", models.IntegerField(blank=True, null=True)),
                        ("created_at", models.DateTimeField(auto_now_add=True)),
                        (
                            "brand",
                            models.ForeignKey(
                                db_column="brand_id",
                                on_delete=django.db.models.deletion.DO_NOTHING,
                                to="masterdata.dimbrand",
                            ),
                        ),
                        (
                            "party",
                            models.ForeignKey(
                                db_column="party_id",
                                on_delete=django.db.models.deletion.DO_NOTHING,
                                to="masterdata.dimparty",
                            ),
                        ),
                        (
                            "product",
                            models.ForeignKey(
                                db_column="product_id",
                                on_delete=django.db.models.deletion.DO_NOTHING,
                                to="masterdata.dimproduct",
                            ),
                        ),
                        (
                            "date",
                            models.ForeignKey(
                                db_column="date_id",
                                on_delete=django.db.models.deletion.DO_NOTHING,
                                to="masterdata.dimcalendar",
                            ),
                        ),
                        (
                            "season",
                            models.ForeignKey(
                                blank=True,
                                db_column="season_id",
                                null=True,
                                on_delete=django.db.models.deletion.DO_NOTHING,
                                to="masterdata.dimseason",
                            ),
                        ),
                        (
                            "batch",
                            models.ForeignKey(
                                blank=True,
                                db_column="upload_batch_id",
                                null=True,
                                on_delete=django.db.models.deletion.DO_NOTHING,
                                related_name="purchase_rows",
                                to="ingestion.uploadbatch",
                            ),
                        ),
                    ],
                    options={"db_table": "fact_purchase", "managed": False},
                ),
            ],
            database_operations=[],
        ),
        migrations.RunSQL(
            sql=CREATE_FACT_PURCHASE_SQL,
            reverse_sql=DROP_FACT_PURCHASE_SQL,
        ),
    ]
