"""Repair for Kraus DimStore rows fractured by a swapped-column export.

Some of Kraus's real exports put the KRA-x tier code under STORE NAME
instead of STORE CODE, with an unrelated, non-identifying per-row
reference number in the other column. Any ingestion that takes STORE
CODE at face value fractures one physical store into hundreds of fake
per-invoice ones.

apps.ingestion.derivations.apply_store_identity_overrides prevents that
at ingest time, but only for codes present in the brand's
store_identity_overrides config -- so this command exists for two
situations: data loaded before that fix existed (2026-09-12), and data
loaded for a retailer that had not yet been added to the override table
(KRA-4/PAHNAWA, 2026-10-18).

The override table is read from the brand's upload config rather than
hardcoded here. It used to be a copy, and the copy went stale the moment
a 4th retailer appeared: the seed knew about KRA-4 and this command did
not, so it would have left exactly the rows it exists to repair. One
source of truth, seeded from kraus_womenswear.json.

For every fake DimStore row (store_name holds a tier code rather than a
real name), repoints every fact_sales row referencing it to the correct
canonical DimStore, then deletes the now-orphaned fake row. Idempotent
-- re-running finds nothing left to repair.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.analytics import cache as analytics_cache
from apps.analytics.materialized_views import refresh_all
from apps.ingestion.models import FactSales
from apps.masterdata.models import BrandUploadConfig, DimBrand, DimStore


class Command(BaseCommand):
    help = (
        "Merge Kraus's fake per-invoice 'stores' into the real ones, repointing "
        "fact_sales rows and deleting the orphaned duplicates."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--yes", action="store_true", help="Actually apply the fix (dry-run otherwise)."
        )

    def handle(self, *args, **options):
        try:
            brand = DimBrand.objects.get(brand_code="KRAUS")
        except DimBrand.DoesNotExist:
            raise CommandError("No KRAUS brand found.")

        overrides = {}
        for config in BrandUploadConfig.objects.filter(brand=brand):
            overrides.update(config.validation_rules.get("store_identity_overrides", {}))
        if not overrides:
            raise CommandError(
                "KRAUS has no store_identity_overrides configured -- run "
                "seed_upload_configs first, or this would silently repair nothing."
            )

        canonical = {}
        for code, name in overrides.items():
            store, _ = DimStore.objects.get_or_create(
                brand=brand, store_code=code, defaults={"store_name": name}
            )
            if store.store_name != name:
                store.store_name = name
                store.save(update_fields=["store_name"])
            canonical[code] = store

        # A fake row (per the actual production bug) has the tier code
        # itself sitting in store_name -- e.g. store_code="0202-0016039",
        # store_name="KRA-3" -- never the other way around, since a
        # correctly-resolved row's store_name is always the real name
        # ("THE BOMBAY FASHION"), which never equals a tier code.
        fake_stores = list(DimStore.objects.filter(brand=brand, store_name__in=overrides.keys()))

        if not fake_stores:
            self.stdout.write(
                self.style.SUCCESS("Nothing to repair -- no fake Kraus stores found.")
            )
            return

        total_rows = 0
        for fake in fake_stores:
            target = canonical[fake.store_name]
            row_count = FactSales.objects.filter(store=fake).count()
            verb = "Repointing" if options["yes"] else "Would repoint"
            self.stdout.write(
                f"{verb} {row_count} row(s) from fake store {fake.store_code!r} "
                f"({fake.store_name}) -> {target.store_code} ({target.store_name})"
            )
            total_rows += row_count

        self.stdout.write(
            f"{len(fake_stores)} fake store(s), {total_rows} fact_sales row(s) total."
        )

        if not options["yes"]:
            self.stdout.write(self.style.WARNING("Dry run -- re-run with --yes to apply."))
            return

        with transaction.atomic():
            for fake in fake_stores:
                target = canonical[fake.store_name]
                FactSales.objects.filter(store=fake).update(store=target)
                fake.delete()

        refresh_all()
        analytics_cache.bust(brand.brand_id)
        self.stdout.write(
            self.style.SUCCESS(
                f"Repaired: repointed {total_rows} row(s) across {len(fake_stores)} fake store(s)."
            )
        )
