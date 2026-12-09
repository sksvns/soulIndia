from django.core.management.base import BaseCommand

from apps.masterdata.dealer_import import import_dealers


class Command(BaseCommand):
    help = (
        "Import the client's dealer list (.xlsx). Updates by name, never "
        "duplicates; a blank cell never erases a stored value."
    )

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, **options):
        result = import_dealers(options["path"])
        self.stdout.write(
            f"{result.created} created, {result.updated} updated, "
            f"{result.unchanged} unchanged, {len(result.rejected)} rejected"
        )
        for rejection in result.rejected:
            self.stdout.write(f"  row {rejection['row']}: {rejection['reason']}")
