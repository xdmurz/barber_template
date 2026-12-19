"""SMS reminders before a visit (``BOOKING_REMINDERS_MIN``, default 24 h and 2 h).

``send_reminders`` runs from cron every few minutes. For each confirmed upcoming visit it
finds the reminders that are due; only the nearest one is sent, so a late cron run never
sends two at once. A reminder that fell due before the visit was booked is skipped: the
client has just received the confirmation. ``Booking.last_reminder_min`` is claimed with
a conditional update before sending, so parallel runs cannot send the same reminder twice.
"""

import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.core.models import SiteSettings
from apps.notifications.models import SmsMessage
from apps.notifications.sms import SmsError, send_sms

from .models import Booking
from .notify import when

logger = logging.getLogger(__name__)


def reminder_text(booking: Booking, site: SiteSettings) -> str:
    with translation.override(booking.language):
        text = _(
            "%(shop)s: reminder of your visit %(when)s, %(service)s, %(barber)s. "
            "To cancel, use the link from the confirmation SMS."
        ) % {
            "shop": site.name,
            "when": when(booking),
            "service": booking.service.name,
            "barber": booking.barber.display_name,
        }
        if site.phone:
            text += " " + _("Phone: %(phone)s") % {"phone": site.phone}
        return text


def due_offset(booking: Booking, offsets: list[int], now: datetime) -> int | None:
    """The nearest reminder offset that is due and not yet handled, if any."""
    due = [m for m in offsets if booking.starts_at - timedelta(minutes=m) <= now]
    if not due:
        return None
    nearest = min(due)
    if booking.last_reminder_min is not None and booking.last_reminder_min <= nearest:
        return None
    return nearest


def send_reminders(now: datetime | None = None) -> dict:
    now = now or timezone.now()
    offsets = settings.BOOKING_REMINDERS_MIN
    result = {"sent": 0, "skipped": 0, "failed": 0}
    if not offsets:
        return result
    site = SiteSettings.load()
    upcoming = (
        Booking.objects.filter(
            status=Booking.Status.CONFIRMED,
            starts_at__gt=now,
            starts_at__lte=now + timedelta(minutes=max(offsets)),
        )
        .filter(Q(last_reminder_min__isnull=True) | Q(last_reminder_min__gt=min(offsets)))
        .exclude(client__no_reminders=True)
        .select_related("client", "service", "barber")
    )
    for booking in upcoming:
        offset = due_offset(booking, offsets, now)
        if offset is None:
            continue
        claimed = Booking.objects.filter(
            pk=booking.pk,
            status=Booking.Status.CONFIRMED,
            last_reminder_min=booking.last_reminder_min,
        ).update(last_reminder_min=offset)
        if not claimed:
            continue  # another run took it, or the visit was just cancelled
        reminder_time = booking.starts_at - timedelta(minutes=offset)
        confirmed_at = booking.confirmed_at or booking.created_at
        if confirmed_at > reminder_time:
            result["skipped"] += 1  # booked after this reminder was due
            continue
        try:
            send_sms(
                booking.client.phone,
                reminder_text(booking, site),
                kind=SmsMessage.Kind.REMINDER,
                booking=booking,
            )
        except SmsError:
            # Not retried: a reminder sent late is worse than none. The log shows it.
            result["failed"] += 1
            continue
        result["sent"] += 1
    if result["sent"] or result["failed"]:
        logger.info("Reminders: %s", result)
    return result
