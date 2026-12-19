from django.core.management.base import BaseCommand

from apps.bookings.reminders import send_reminders


class Command(BaseCommand):
    help = (
        "Send SMS reminders before visits (BOOKING_REMINDERS_MIN, default 24 h and 2 h). "
        "Run from cron every 5-10 minutes; safe to run more often or twice."
    )

    def handle(self, *args, **options):
        result = send_reminders()
        self.stdout.write(
            f"sent: {result['sent']}, skipped: {result['skipped']}, failed: {result['failed']}"
        )
