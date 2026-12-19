"""Data retention, export and erasure (RODO art. 5(1)(e), 15, 17, 20).

- ``anonymize_client``: erase a client's personal data. Bookings stay for the shop's
  statistics (service, barber, time, price) but point to a record with no name, phone or
  email. SMS log entries, SMS code records and consents of that person are deleted.
- ``apply_retention``: run daily from cron. Anonymizes clients with no booking in the last
  ``DATA_RETENTION_MONTHS`` and deletes old SMS log entries, SMS code records and staff
  access log entries.
- ``export_client``: everything stored about one client, as JSON-ready data.
"""

import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Q
from django.utils import timezone, translation

from apps.bookings.models import Booking, Client
from apps.notifications.models import SmsMessage
from apps.privacy.models import Consent
from apps.verification.models import PhoneVerification

logger = logging.getLogger(__name__)


class HasUpcomingVisits(Exception):
    """The client has upcoming visits: cancel them before erasing the data."""


def months_ago(now: datetime, months: int) -> datetime:
    return now - timedelta(days=round(months * 30.44))


def anonymize_client(client: Client, now: datetime | None = None) -> None:
    """Erase the personal data of one client. Refused while visits are upcoming."""
    now = now or timezone.now()
    with transaction.atomic():
        client = Client.objects.select_for_update().get(pk=client.pk)
        if client.anonymized_at:
            return
        if client.bookings.filter(status__in=Booking.BLOCKING, starts_at__gt=now).exists():
            raise HasUpcomingVisits
        bookings = client.bookings.all()
        PhoneVerification.objects.filter(booking__in=bookings).delete()
        client_sms(client).delete()
        Consent.objects.filter(client=client).delete()
        bookings.update(ip_hash="", manage_token_hash=None)
        client.first_name = ""
        client.email = ""
        client.phone = f"anon-{client.pk}"  # unique, never a real number
        client.anonymized_at = now
        client.no_reminders = False
        client.save(update_fields=["first_name", "email", "phone", "anonymized_at", "no_reminders"])
        # The admin history stores str(client) (name and phone digits) for each change.
        LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(Client), object_id=str(client.pk)
        ).update(object_repr=str(client))
    logger.info("Client %s anonymized", client.pk)


def client_sms(client: Client):
    """SMS to the client's number or about their bookings (the number may have changed)."""
    return SmsMessage.objects.filter(Q(phone=client.phone) | Q(booking__client=client))


def stale_clients(now: datetime):
    """Clients with no booking (of any status) in the retention period."""
    cutoff = months_ago(now, settings.DATA_RETENTION_MONTHS)
    return Client.objects.filter(anonymized_at__isnull=True, created_at__lt=cutoff).exclude(
        bookings__starts_at__gte=cutoff
    )


def apply_retention(now: datetime | None = None, *, dry_run: bool = False) -> dict:
    from apps.staff.models import AccessLog, LoginFailure

    now = now or timezone.now()
    clients = list(stale_clients(now))
    sms = SmsMessage.objects.filter(
        created_at__lt=now - timedelta(days=settings.SMS_LOG_RETENTION_DAYS)
    )
    # Codes are only needed while a booking awaits confirmation.
    verifications = PhoneVerification.objects.filter(
        booking__created_at__lt=now - timedelta(days=settings.VERIFICATION_RETENTION_DAYS)
    ).exclude(booking__status=Booking.Status.PENDING)
    access = AccessLog.objects.filter(at__lt=months_ago(now, settings.ACCESS_LOG_RETENTION_MONTHS))
    login_failures = LoginFailure.objects.filter(at__lt=now - timedelta(days=1))
    result = {
        "clients_anonymized": len(clients),
        "sms_deleted": sms.count(),
        "verifications_deleted": verifications.count(),
        "access_log_deleted": access.count(),
        "login_failures_deleted": login_failures.count(),
    }
    if dry_run:
        return result
    for client in clients:
        try:
            anonymize_client(client, now)
        except HasUpcomingVisits:  # booked meanwhile; picked up again later if stale
            result["clients_anonymized"] -= 1
    sms.delete()
    verifications.delete()
    access.delete()
    login_failures.delete()
    logger.info("Retention: %s", result)
    return result


def _dt(value):
    return value.isoformat() if value else None


def export_client(client: Client) -> dict:
    """Everything stored about one client (access and portability requests)."""
    from apps.staff.models import AccessLog

    bookings = client.bookings.select_related("service", "barber").order_by("starts_at")
    with translation.override(client.language):
        return _export(client, bookings, AccessLog)


def _export(client, bookings, access_log) -> dict:
    return {
        "exported_at": timezone.now().isoformat(),
        "client": {
            "first_name": client.first_name,
            "phone": client.phone,
            "email": client.email,
            "language": client.language,
            "created_at": _dt(client.created_at),
            "last_visit_at": _dt(client.last_visit_at),
            "no_sms_reminders": client.no_reminders,
        },
        "bookings": [
            {
                "id": str(b.public_id),
                "service": str(b.service.name),
                "barber": b.barber.display_name,
                "starts_at": _dt(b.starts_at),
                "ends_at": _dt(b.ends_at),
                "price_pln": str(b.price_pln),
                "status": b.status,
                "source": b.source,
                "created_at": _dt(b.created_at),
                "confirmed_at": _dt(b.confirmed_at),
                "cancelled_at": _dt(b.cancelled_at),
            }
            for b in bookings
        ],
        "consents": [
            {
                "kind": c.kind,
                "text_version": c.text_version,
                "given_at": _dt(c.given_at),
                "withdrawn_at": _dt(c.withdrawn_at),
            }
            for c in client.consents.order_by("given_at")
        ],
        "sms": [
            {
                "phone": m.phone,
                "kind": m.kind,
                "text": m.body,
                "status": m.status,
                "sent_at": _dt(m.created_at),
            }
            for m in client_sms(client).order_by("created_at")
        ],
        "phone_verifications": [
            {
                "booking": str(v.booking.public_id),
                "phone": v.phone,
                "first_name": v.first_name,
                "email": v.email,
                "codes_sent": v.sent_count,
                "verified_at": _dt(v.verified_at),
            }
            for v in PhoneVerification.objects.filter(booking__client=client).select_related(
                "booking"
            )
        ],
        # Who on the staff opened this client's data, and when (not who they are).
        "staff_access": [
            {"action": e.action, "at": _dt(e.at)}
            for e in access_log.objects.filter(client=client).order_by("at")
        ],
    }
