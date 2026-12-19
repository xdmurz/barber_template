from django.core.management.base import BaseCommand

from apps.staff.throttle import unlock


class Command(BaseCommand):
    help = "Clear failed staff/admin logins, for one account or (without a name) for everyone."

    def add_arguments(self, parser):
        parser.add_argument("username", nargs="?", help="Only this account.")

    def handle(self, *args, username=None, **options):
        self.stdout.write(f"failed logins cleared: {unlock(username)}")
