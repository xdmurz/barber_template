from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.staff.models import TOTPDevice


class Command(BaseCommand):
    help = "Remove a user's authenticator so they can set it up again at the next login."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, username, **options):
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise CommandError(f"No user {username!r}")
        deleted, _ = TOTPDevice.objects.filter(user=user).delete()
        self.stdout.write("Authenticator removed." if deleted else "No authenticator was set.")
