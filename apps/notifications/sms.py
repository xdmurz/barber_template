"""Sending SMS through a pluggable backend (``SMS_BACKEND``), like Django's email backends.

Every message is logged in ``SmsMessage`` before it is handed to the backend, so the rate
limits and the daily cap count it even when sending fails.
"""

import json
import logging
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.utils import timezone
from django.utils.module_loading import import_string

from apps.core.phone import mask_phone

from .models import SmsMessage

logger = logging.getLogger(__name__)

# Messages sent by the in-memory backend (tests), like django.core.mail.outbox.
outbox: list[tuple[str, str]] = []


class SmsError(Exception):
    """The SMS could not be sent."""


class BaseBackend:
    # True for development backends whose whole point is to show the text, codes included.
    shows_secrets = False

    def send(self, phone: str, body: str) -> str:
        """Send one SMS; return the provider's message id ("" if none). Raise SmsError."""
        raise NotImplementedError


class ConsoleBackend(BaseBackend):
    """Writes the SMS to the log. Development only."""

    shows_secrets = True

    def send(self, phone: str, body: str) -> str:
        logger.warning("SMS (console backend) to %s:\n%s", mask_phone(phone), body)
        return ""


class OutboxBackend(BaseBackend):
    """Sends nothing: the logged message is the outbox shown at /dev/outbox/ to staff."""

    shows_secrets = True

    def send(self, phone: str, body: str) -> str:
        return ""


class LocmemBackend(BaseBackend):
    """Keeps messages in ``outbox`` for tests."""

    shows_secrets = True

    def send(self, phone: str, body: str) -> str:
        outbox.append((phone, body))
        return ""


def delivery_report_url() -> str:
    from django.urls import reverse

    path = reverse("sms_delivery", kwargs={"token": settings.SMSAPI_CALLBACK_TOKEN})
    return settings.SITE_URL.rstrip("/") + path


class SmsapiBackend(BaseBackend):
    """SMSAPI.pl REST API (https://www.smsapi.pl/docs). ``SMSAPI_TEST`` sends nothing."""

    timeout = 10

    def send(self, phone: str, body: str) -> str:
        if not settings.SMSAPI_TOKEN:
            raise SmsError("SMSAPI_TOKEN is not set")
        if not settings.SMSAPI_URL.startswith("https://"):
            raise SmsError("SMSAPI_URL must use https")
        params = {
            "to": phone.removeprefix("+"),
            "message": body,
            "format": "json",
            "encoding": "utf-8",
        }
        if settings.SMSAPI_SENDER:
            params["from"] = settings.SMSAPI_SENDER
        if settings.SMSAPI_TEST:
            params["test"] = "1"
        if settings.SMSAPI_CALLBACK_TOKEN:
            params["notify_url"] = delivery_report_url()
        request = Request(  # noqa: S310  (fixed https URL from settings, checked above)
            settings.SMSAPI_URL,
            data=urlencode(params).encode(),
            headers={
                "Authorization": f"Bearer {settings.SMSAPI_TOKEN}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                payload = json.loads(response.read().decode())
        except HTTPError as exc:
            raise SmsError(f"SMSAPI HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise SmsError(f"SMSAPI unreachable: {exc.__class__.__name__}") from exc
        if not isinstance(payload, dict):
            raise SmsError("SMSAPI: unexpected response")
        if "error" in payload:
            raise SmsError(f"SMSAPI error {payload.get('error')}: {payload.get('message', '')}")
        try:
            return str(payload["list"][0]["id"])
        except (KeyError, IndexError, TypeError) as exc:
            raise SmsError("SMSAPI: unexpected response") from exc


BACKENDS = {
    "console": ConsoleBackend,
    "outbox": OutboxBackend,
    "locmem": LocmemBackend,
    "smsapi": SmsapiBackend,
}


def get_backend() -> BaseBackend:
    name = settings.SMS_BACKEND
    cls = BACKENDS.get(name) or import_string(name)
    return cls()


# Polish letters that NFKD does not decompose.
_ASCII_EXTRA = str.maketrans({"ł": "l", "Ł": "L", "–": "-", "—": "-", "„": '"', "”": '"'})


def sms_text(text: str) -> str:
    """With ``SMS_ASCII_ONLY`` drop diacritics, so one SMS holds 160 characters, not 70."""
    text = " ".join(line.strip() for line in text.strip().splitlines() if line.strip())
    if not settings.SMS_ASCII_ONLY:
        return text
    text = unicodedata.normalize("NFKD", text.translate(_ASCII_EXTRA))
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def send_sms(
    phone: str,
    body: str,
    *,
    kind: str,
    booking=None,
    ip_hash: str = "",
    secret: str | None = None,
) -> SmsMessage:
    """Log and send one SMS. ``secret`` (a code) is masked in the log for real providers.

    Raises ``SmsError`` when sending fails; the message stays logged as failed.
    """
    backend = get_backend()
    text = sms_text(body)
    stored = text
    if secret and not backend.shows_secrets:
        stored = text.replace(secret, "•" * len(secret))
    message = SmsMessage.objects.create(
        phone=phone,
        body=stored,
        kind=kind,
        backend=settings.SMS_BACKEND,
        booking=booking,
        ip_hash=ip_hash,
        created_at=timezone.now(),
    )
    try:
        provider_id = backend.send(phone, text)
    except SmsError as exc:
        message.status = SmsMessage.Status.FAILED
        message.error = str(exc)[:255]
        message.save(update_fields=["status", "error"])
        logger.error("SMS %s to %s failed: %s", kind, mask_phone(phone), exc)
        raise
    message.status = SmsMessage.Status.SENT
    message.provider_id = provider_id[:64]
    message.save(update_fields=["status", "provider_id"])
    logger.info("SMS %s sent to %s", kind, mask_phone(phone))
    return message
