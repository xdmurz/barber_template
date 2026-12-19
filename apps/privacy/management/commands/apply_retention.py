from django.core.management.base import BaseCommand

from apps.privacy.retention import apply_retention


class Command(BaseCommand):
    help = (
        "Anonymize clients with no booking in DATA_RETENTION_MONTHS and delete old SMS log "
        "entries, SMS code records and access log entries. Run daily from cron."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only count, change nothing.")

    def handle(self, *args, dry_run=False, **options):
        result = apply_retention(dry_run=dry_run)
        prefix = "would change (dry run)" if dry_run else "done"
        self.stdout.write(prefix + ": " + ", ".join(f"{k}: {v}" for k, v in result.items()))
