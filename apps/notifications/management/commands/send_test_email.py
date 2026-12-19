from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.notifications import ics


class Command(BaseCommand):
    help = "Send one test email (with a sample .ics) through the configured EMAIL_URL."

    def add_arguments(self, parser):
        parser.add_argument("to", help="Recipient email address")

    def handle(self, *args, to, **options):
        start = timezone.now().replace(microsecond=0) + timedelta(days=1)
        message = EmailMessage(
            subject="Test barber_template",
            body="To jest wiadomość testowa. / This is a test message.\n",
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[to],
        )
        end = start + timedelta(hours=1)
        calendar = ics.event(uid="test@barber-template", start=start, end=end, summary="Test")
        message.attach("test.ics", calendar, "text/calendar")
        try:
            message.send()
        except Exception as exc:  # report any transport error clearly
            raise CommandError(f"Not sent: {exc}") from exc
        self.stdout.write(self.style.SUCCESS(f"Sent to {to} via {settings.EMAIL_BACKEND}"))
