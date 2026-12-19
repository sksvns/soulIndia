from django.core.management.base import BaseCommand

from apps.analytics import cache as analytics_cache
from apps.analytics.materialized_views import refresh_all
from apps.masterdata.fit_mapping import import_fit_mapping
from apps.masterdata.models import DimBrand


class Command(BaseCommand):
    help = (
        "Import the client's fit mapping workbook (a FIT MAPPING column beside "
        "Fit on each brand's sheet) and re-map every product's fit."
    )

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, **options):
        result = import_fit_mapping(options["path"])
        for code, counts in result.brands.items():
            self.stdout.write(
                f"{code}: {counts['mapped']} spellings onto {counts['fits']} fits, "
                f"{counts['products_changed']} products changed"
            )
        if result.skipped_sheets:
            self.stdout.write(f"skipped sheets: {', '.join(result.skipped_sheets)}")
        # Every fit view and cached figure reads dim_product.fit.
        refresh_all()
        for brand_id in DimBrand.objects.values_list("brand_id", flat=True):
            analytics_cache.bust(brand_id)
        self.stdout.write("materialized views refreshed, analytics cache busted")
