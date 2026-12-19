from django.core.management.base import BaseCommand

from apps.bookings.services import expire_holds


class Command(BaseCommand):
    help = (
        "Release slots of bookings whose SMS code was not entered in time, and delete "
        "unconfirmed bookings older than a day. Run from cron every few minutes."
    )

    def handle(self, *args, **options):
        result = expire_holds()
        self.stdout.write(
            f"expired: {result['expired']}, deleted: {result['deleted']}, "
            f"clients deleted: {result['clients_deleted']}"
        )
