"""Phone numbers: normalization to E.164, allowed countries and masking for logs."""

import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

E164_RE = re.compile(r"\+[1-9]\d{6,14}")
POLISH_RE = re.compile(r"\+48\d{9}")
SEPARATORS_RE = re.compile(r"[\s\-().]")


def normalize_phone(raw: str) -> str:
    """Return the number in E.164 form or raise ``ValidationError``.

    Accepts spaces, dashes and brackets, a ``00`` prefix, and 9-digit Polish numbers without
    the country code. Only numbers starting with an allowed prefix pass
    (``BOOKING_PHONE_PREFIXES``, default ``+48``): this blocks SMS pumping to premium
    foreign numbers.
    """
    value = SEPARATORS_RE.sub("", raw or "")
    if value.startswith("00"):
        value = "+" + value[2:]
    if value.isascii() and value.isdigit() and len(value) == 9:
        value = "+48" + value
    if not value.isascii() or not E164_RE.fullmatch(value):
        raise ValidationError(_("Enter a valid phone number."), code="invalid")
    if value.startswith("+48") and not POLISH_RE.fullmatch(value):
        raise ValidationError(_("Enter a valid phone number."), code="invalid")
    if not any(value.startswith(prefix) for prefix in settings.BOOKING_PHONE_PREFIXES):
        raise ValidationError(
            _("Online booking accepts only phone numbers from: %(prefixes)s."),
            code="country",
            params={"prefixes": ", ".join(settings.BOOKING_PHONE_PREFIXES)},
        )
    return value


def mask_phone(phone: str) -> str:
    """``+48500600700`` → ``+48••••••700``, for logs and lists that need no full number."""
    if len(phone) < 7:
        return "•" * len(phone)
    return f"{phone[:3]}{'•' * (len(phone) - 6)}{phone[-3:]}"
