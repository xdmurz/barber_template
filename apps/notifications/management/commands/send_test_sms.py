from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.core.phone import mask_phone, normalize_phone
from apps.notifications.models import SmsMessage
from apps.notifications.sms import SmsError, send_sms


class Command(BaseCommand):
    help = "Send one test SMS through the configured SMS_BACKEND (checks provider credentials)."

    def add_arguments(self, parser):
        parser.add_argument("phone", help="Recipient, e.g. +48500600700")
        parser.add_argument("--text", default="Test SMS z barber_template. Dziala!")

    def handle(self, *args, phone, text, **options):
        try:
            phone = normalize_phone(phone)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc
        try:
            message = send_sms(phone, text, kind=SmsMessage.Kind.TEST)
        except SmsError as exc:
            raise CommandError(f"Not sent: {exc}") from exc
        test = " (SMSAPI test mode: nothing delivered)" if settings.SMSAPI_TEST else ""
        self.stdout.write(
            self.style.SUCCESS(
                f"Sent to {mask_phone(phone)} via {settings.SMS_BACKEND}{test}; "
                f"provider id: {message.provider_id or '-'}"
            )
        )
