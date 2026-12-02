"""Creates the partitioned fact_secondary table -- what Soul India
dispatched to retailers.

Column-for-column the same as fact_purchase (0007), so the register loader
serves both through a spec rather than two loaders. Hand-written for the same
reason as both earlier fact tables: Django's schema editor has no concept of
declarative partitioning.

party_id here points at a retailer (dim_party.party_type = 'retailer'),
deliberately not at dim_store: per the Phase 2 decision the secondary tier's
retailers are kept separate from the tertiary data's stores.
"""

import django.db.models.deletion
from django.db import migrations, models

CREATE_FACT_SECONDARY_SQL = """
CREATE TABLE fact_secondary (
    secondary_id BIGSERIAL,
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
    PRIMARY KEY (brand_id, bill_date, secondary_id)
) PARTITION BY LIST (brand_id);

CREATE INDEX fact_secondary_party_bill_product_idx
    ON fact_secondary (party_id, bill_no, product_id);
CREATE INDEX fact_secondary_party_id_idx ON fact_secondary (party_id);
CREATE INDEX fact_secondary_product_id_idx ON fact_secondary (product_id);
CREATE INDEX fact_secondary_date_id_idx ON fact_secondary (date_id);
CREATE INDEX fact_secondary_season_id_idx ON fact_secondary (season_id);
CREATE INDEX fact_secondary_upload_batch_id_idx ON fact_secondary (upload_batch_id);
CREATE INDEX fact_secondary_bill_date_brin_idx ON fact_secondary USING BRIN (bill_date);
"""

DROP_FACT_SECONDARY_SQL = "DROP TABLE IF EXISTS fact_secondary CASCADE;"


class Migration(migrations.Migration):
    dependencies = [
        ("ingestion", "0007_create_fact_purchase"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="FactSecondary",
                    fields=[
                        ("secondary_id", models.BigAutoField(primary_key=True, serialize=False)),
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
                                related_name="secondary_rows",
                                to="ingestion.uploadbatch",
                            ),
                        ),
                    ],
                    options={"db_table": "fact_secondary", "managed": False},
                ),
            ],
            database_operations=[],
        ),
        migrations.RunSQL(
            sql=CREATE_FACT_SECONDARY_SQL,
            reverse_sql=DROP_FACT_SECONDARY_SQL,
        ),
    ]
