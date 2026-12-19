"""Booking lifecycle: hold a slot, verify by SMS code, confirm, cancel, expire.

pending_verification ──code OK──▶ confirmed ──client──▶ cancelled
        │ hold timed out / too many wrong codes / SMS failed
        ▼
     expired
"""

import logging
import secrets
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.catalog.models import Barber, BarberService, Service
from apps.core.phone import mask_phone
from apps.notifications.models import SmsMessage
from apps.notifications.sms import SmsError
from apps.privacy.models import Consent
from apps.scheduling import slots
from apps.scheduling.rules import BookingRules
from apps.scheduling.services import available_slots, day_bounds
from apps.verification import codes
from apps.verification.models import PhoneVerification

from . import notify
from .models import Booking, Client

logger = logging.getLogger(__name__)


class BookingError(Exception):
    """Base class; ``code`` names the reason for the view."""

    code = "error"


class SlotTaken(BookingError):
    code = "slot_taken"


class RateLimited(BookingError):
    code = "rate_limited"


class SmsFailed(BookingError):
    code = "sms_failed"


class ResendNotAllowed(BookingError):
    code = "resend_not_allowed"


class NotCancellable(BookingError):
    code = "not_cancellable"


# --- Helpers -------------------------------------------------------------------------


def ip_hash(ip: str) -> str:
    """Keyed hash of the client IP: enough for rate limits, not reversible without the key."""
    return salted_hmac("bookings.ip", ip or "-", algorithm="sha256").hexdigest()


def client_ip(request) -> str:
    """REMOTE_ADDR, or the address added by our own proxies (``DJANGO_NUM_PROXIES``)."""
    if settings.NUM_PROXIES:
        forwarded = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")]
        forwarded = [p for p in forwarded if p]
        if len(forwarded) >= settings.NUM_PROXIES:
            return forwarded[-settings.NUM_PROXIES]
    return request.META.get("REMOTE_ADDR", "")


def hold_duration() -> timedelta:
    return timedelta(minutes=settings.BOOKING_HOLD_MIN)


def busy_intervals(barber_ids, start: datetime, end: datetime) -> dict[int, list[slots.Interval]]:
    """Busy provider for slot calculation: confirmed bookings and unexpired holds."""
    rows = (
        Booking.objects.holding()
        .filter(barber_id__in=list(barber_ids), starts_at__lt=end, ends_at__gt=start)
        .values_list("barber_id", "starts_at", "ends_at")
    )
    busy: dict[int, list[slots.Interval]] = {}
    for barber_id, starts_at, ends_at in rows:
        busy.setdefault(barber_id, []).append((starts_at, ends_at))
    return busy


def _since(now: datetime, **delta) -> datetime:
    return now - timedelta(**delta)


def client_for_booking(phone: str, defaults: dict) -> tuple[Client, bool]:
    """The client with this phone, locked for the rest of the transaction.

    The lock makes a booking and an anonymization of the same client exclusive: if the
    client was anonymized meanwhile (the phone became ``anon-<id>``), a new client is made.
    Call inside ``transaction.atomic()``.
    """
    for _attempt in range(3):
        client, created = Client.objects.get_or_create(phone=phone, defaults=defaults)
        try:
            client = Client.objects.select_for_update().get(pk=client.pk)
        except Client.DoesNotExist:
            continue  # deleted meanwhile by expire_holds (it never confirmed a booking)
        if client.phone == phone and not client.anonymized_at:
            return client, created
    raise BookingError("client changed during booking")


def check_sms_limits(phone: str, now: datetime) -> None:
    """Per-phone hourly and daily limits on codes, and the global daily SMS cap."""
    codes_sent = SmsMessage.objects.filter(phone=phone, kind=SmsMessage.Kind.CODE)
    if codes_sent.filter(created_at__gte=_since(now, hours=1)).count() >= (
        settings.SMS_LIMIT_PER_PHONE_HOUR
    ):
        raise RateLimited("phone_hour")
    if codes_sent.filter(created_at__gte=_since(now, days=1)).count() >= (
        settings.SMS_LIMIT_PER_PHONE_DAY
    ):
        raise RateLimited("phone_day")
    # Reminders do not count: they follow confirmed visits, and a busy day must not lock
    # out new bookings.
    sent_today = SmsMessage.objects.filter(created_at__gte=_since(now, days=1)).exclude(
        kind=SmsMessage.Kind.REMINDER
    )
    if sent_today.count() >= settings.SMS_DAILY_CAP:
        logger.error("Daily SMS cap (%s) reached", settings.SMS_DAILY_CAP)
        raise RateLimited("daily_cap")


def check_ip_limits(ip_digest: str, now: datetime) -> None:
    started = Booking.objects.filter(ip_hash=ip_digest)
    if started.filter(created_at__gte=_since(now, hours=1)).count() >= (
        settings.BOOKING_LIMIT_PER_IP_HOUR
    ):
        raise RateLimited("ip_hour")
    if started.filter(created_at__gte=_since(now, days=1)).count() >= (
        settings.BOOKING_LIMIT_PER_IP_DAY
    ):
        raise RateLimited("ip_day")


# --- Choosing a slot -----------------------------------------------------------------


def free_barbers(
    service: Service, barber: Barber | None, starts_at: datetime, now: datetime
) -> list[int]:
    """Barbers free for ``service`` at exactly ``starts_at``, least busy that day first."""
    rules = BookingRules.from_settings()
    day = timezone.localtime(starts_at, rules.timezone).date()
    found = available_slots(service, [day], barber, now=now, rules=rules)[day]
    candidates = next((slot.barber_ids for slot in found if slot.start == starts_at), [])
    if len(candidates) < 2:
        return list(candidates)
    day_start, day_end = day_bounds(day, rules)
    load = Counter(
        Booking.objects.holding(now)
        .filter(barber_id__in=candidates, starts_at__gte=day_start, starts_at__lt=day_end)
        .values_list("barber_id", flat=True)
    )
    order = {barber_id: i for i, barber_id in enumerate(candidates)}  # barber sort order
    return sorted(candidates, key=lambda b: (load[b], order[b]))


# --- Lifecycle -----------------------------------------------------------------------


@dataclass
class Contact:
    first_name: str
    phone: str
    email: str
    language: str


def expire_stale_holds(now: datetime, barber_ids=None) -> int:
    """Mark holds whose time ran out as expired, freeing their slots."""
    stale = Booking.objects.filter(status=Booking.Status.PENDING, hold_expires_at__lte=now)
    if barber_ids is not None:
        stale = stale.filter(barber_id__in=list(barber_ids))
    return stale.update(status=Booking.Status.EXPIRED)


def create_hold(
    *,
    service: Service,
    barber: Barber | None,
    starts_at: datetime,
    contact: Contact,
    ip_digest: str,
    now: datetime | None = None,
) -> Booking:
    """Hold the slot for ``BOOKING_HOLD_MIN`` minutes as a pending booking.

    Raises RateLimited or SlotTaken. The database constraint is the final word on
    overlaps, so two clients racing for one slot cannot both get it.
    """
    now = now or timezone.now()
    check_ip_limits(ip_digest, now)
    check_sms_limits(contact.phone, now)
    rules = BookingRules.from_settings()
    candidates = free_barbers(service, barber, starts_at, now)
    if not candidates:
        raise SlotTaken
    links = {
        link.barber_id: link
        for link in BarberService.objects.filter(
            service=service, barber_id__in=candidates
        ).select_related("service")
    }
    with transaction.atomic():
        expire_stale_holds(now, candidates)
        # Nobody has proven they own this phone yet: an existing client's data stays as it
        # is, and the submitted details wait on the verification until the code is right.
        client, _ = client_for_booking(
            contact.phone,
            {"first_name": contact.first_name, "language": contact.language, "created_at": now},
        )
        for barber_id in candidates:
            link = links.get(barber_id)
            if link is None:
                continue
            ends_at = starts_at + timedelta(minutes=link.duration_min)
            try:
                with transaction.atomic():
                    booking = Booking.objects.create(
                        client=client,
                        barber_id=barber_id,
                        service=service,
                        starts_at=starts_at,
                        ends_at=ends_at,
                        blocked_until=ends_at + rules.buffer,
                        duration_min=link.duration_min,
                        price_pln=link.price_pln,
                        price_is_from=service.price_is_from,
                        language=contact.language,
                        hold_expires_at=now + hold_duration(),
                        ip_hash=ip_digest,
                        created_at=now,
                    )
            except IntegrityError:
                continue  # someone else just took this barber at this time
            Consent.objects.create(
                client=client,
                booking=booking,
                kind=Consent.Kind.BOOKING,
                text_version=settings.LEGAL_TEXT_VERSION,
                given_at=now,
            )
            PhoneVerification.objects.create(
                booking=booking,
                phone=contact.phone,
                code_hash="",
                expires_at=now,
                first_name=contact.first_name,
                email=contact.email,
            )
            return booking
    raise SlotTaken


def send_code(booking: Booking, ip_digest: str, now: datetime | None = None) -> None:
    """Send a new code for a pending booking, within all limits.

    Raises ResendNotAllowed (cooldown or max codes), RateLimited or SmsFailed. When the
    very first code cannot be sent the hold is released.
    """
    now = now or timezone.now()
    with transaction.atomic():
        locked = Booking.objects.select_for_update().get(pk=booking.pk)
        verification = PhoneVerification.objects.select_for_update().get(booking=booking)
        expired = locked.hold_expires_at is not None and locked.hold_expires_at <= now
        if (
            locked.status != Booking.Status.PENDING
            or expired
            or codes.resend_wait(verification, now)
        ):
            raise ResendNotAllowed
        check_sms_limits(verification.phone, now)
        first = verification.sent_count == 0
        code = codes.new_code(verification, now)
        verification.save()
    try:
        notify.send_code(booking, verification.phone, code, ip_digest)
    except SmsError:
        if first:
            _release(booking)
        raise SmsFailed from None


def send_first_code(booking: Booking, ip_digest: str) -> None:
    """The first code after a hold: if it cannot go out for any reason, free the slot."""
    try:
        send_code(booking, ip_digest)
    except BookingError:
        _release(booking)
        raise


def _release(booking: Booking) -> None:
    Booking.objects.filter(pk=booking.pk, status=Booking.Status.PENDING).update(
        status=Booking.Status.EXPIRED
    )
    booking.status = Booking.Status.EXPIRED


@dataclass
class VerifyResult:
    # ok | wrong | code_expired | locked (too many wrong codes) | hold_expired | already
    outcome: str
    manage_token: str = ""
    attempts_left: int = 0


def verify(booking: Booking, code: str, now: datetime | None = None) -> VerifyResult:
    """Check the code; on success confirm the booking and return the manage-link token."""
    now = now or timezone.now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related("client", "barber", "service")
            .get(pk=booking.pk)
        )
        verification = PhoneVerification.objects.select_for_update().get(booking=booking)
        if booking.status == Booking.Status.CONFIRMED:
            return VerifyResult("already")
        if booking.status != Booking.Status.PENDING or (
            booking.hold_expires_at and booking.hold_expires_at <= now
        ):
            if booking.status == Booking.Status.PENDING:
                booking.status = Booking.Status.EXPIRED
                booking.save(update_fields=["status"])
            return VerifyResult("hold_expired")
        outcome = codes.check(verification, code, now)
        verification.save(update_fields=["attempts", "verified_at"])
        if outcome == codes.Check.LOCKED:
            booking.status = Booking.Status.EXPIRED
            booking.save(update_fields=["status"])
            return VerifyResult("locked")
        if outcome == codes.Check.EXPIRED:
            return VerifyResult("code_expired", attempts_left=codes.attempts_left(verification))
        if outcome != codes.Check.OK:
            return VerifyResult("wrong", attempts_left=codes.attempts_left(verification))
        token = secrets.token_urlsafe(32)
        booking.status = Booking.Status.CONFIRMED
        booking.confirmed_at = now
        booking.hold_expires_at = None
        booking.manage_token_hash = Booking.hash_token(token)
        booking.save(
            update_fields=["status", "confirmed_at", "hold_expires_at", "manage_token_hash"]
        )
        # The phone is proven now: apply the details given with this booking.
        client = booking.client
        client.first_name = verification.first_name or client.first_name
        client.language = booking.language
        if verification.email:
            client.email = verification.email
        client.save(update_fields=["first_name", "language", "email"])
        # The copies on the code record are no longer needed (data minimization).
        PhoneVerification.objects.filter(pk=verification.pk).update(first_name="", email="")
    logger.info("Booking %s confirmed for %s", booking.public_id, mask_phone(booking.client.phone))
    notify.booking_confirmed(booking, token)
    return VerifyResult("ok", manage_token=token)


def find_by_token(raw: str) -> Booking | None:
    if not raw or len(raw) > 100:
        return None
    return (
        Booking.objects.select_related("client", "barber", "service")
        .filter(manage_token_hash=Booking.hash_token(raw))
        .first()
    )


def cancel_deadline(booking: Booking) -> datetime:
    return booking.starts_at - timedelta(minutes=settings.BOOKING_CANCEL_NOTICE_MIN)


def can_cancel(booking: Booking, now: datetime | None = None) -> bool:
    now = now or timezone.now()
    return booking.status == Booking.Status.CONFIRMED and now < cancel_deadline(booking)


def cancel(booking: Booking, token: str, now: datetime | None = None) -> Booking:
    """Cancel by the client from the manage page. Raises NotCancellable."""
    now = now or timezone.now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update()
            .select_related("client", "barber", "service")
            .get(pk=booking.pk)
        )
        if not can_cancel(booking, now):
            raise NotCancellable
        booking.status = Booking.Status.CANCELLED
        booking.cancelled_at = now
        booking.cancelled_by = Booking.CancelledBy.CLIENT
        booking.save(update_fields=["status", "cancelled_at", "cancelled_by"])
    logger.info("Booking %s cancelled by the client", booking.public_id)
    notify.booking_cancelled(booking, token)
    return booking


def expire_holds(now: datetime | None = None, keep: timedelta = timedelta(days=1)) -> dict:
    """Release timed-out holds, then delete unconfirmed bookings older than ``keep``
    together with clients that have no other bookings (they never confirmed their phone).
    """
    now = now or timezone.now()
    expired = expire_stale_holds(now)
    with transaction.atomic():
        old = Booking.objects.filter(status=Booking.Status.EXPIRED, created_at__lt=now - keep)
        old_ids = list(old.values_list("pk", flat=True))
        client_ids = set(old.values_list("client_id", flat=True))
        Consent.objects.filter(booking_id__in=old_ids).delete()
        Booking.objects.filter(pk__in=old_ids).delete()
        orphans = Client.objects.filter(pk__in=client_ids, bookings__isnull=True)
        clients_deleted = orphans.count()
        orphans.delete()
        deleted = len(old_ids)
    return {"expired": expired, "deleted": deleted, "clients_deleted": clients_deleted}


# --- Staff actions ---------------------------------------------------------------------


class Overlaps(BookingError):
    code = "overlaps"


def create_staff_booking(
    *,
    barber: Barber,
    service: Service,
    starts_at: datetime,
    first_name: str,
    phone: str,
    email: str,
    language: str,
    user,
    notify_client: bool,
    now: datetime | None = None,
) -> Booking:
    """A booking entered by staff (phone call, walk-in): confirmed at once, no SMS code.

    Staff may book outside the online grid and hours; only overlaps are refused.
    An existing client's details are kept; blanks are filled in.
    """
    now = now or timezone.now()
    rules = BookingRules.from_settings()
    link = BarberService.objects.select_related("service").get(barber=barber, service=service)
    ends_at = starts_at + timedelta(minutes=link.duration_min)
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        expire_stale_holds(now, [barber.pk])
        client, created = client_for_booking(
            phone,
            {"first_name": first_name, "email": email, "language": language, "created_at": now},
        )
        if not created and email and not client.email:
            client.email = email
            client.save(update_fields=["email"])
        try:
            with transaction.atomic():
                booking = Booking.objects.create(
                    client=client,
                    barber=barber,
                    service=service,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    blocked_until=ends_at + rules.buffer,
                    duration_min=link.duration_min,
                    price_pln=link.price_pln,
                    price_is_from=service.price_is_from,
                    language=client.language,
                    status=Booking.Status.CONFIRMED,
                    manage_token_hash=Booking.hash_token(token),
                    source=Booking.Source.STAFF,
                    created_by=user,
                    created_at=now,
                    confirmed_at=now,
                )
        except IntegrityError:
            raise Overlaps from None
    logger.info("Booking %s entered by staff user %s", booking.public_id, user.pk)
    if notify_client:
        notify.booking_confirmed(booking, token, notify_shop=False)
    notify.barber_informed_of_shop_change(booking, "Nowa wizyta (wpisana przez salon)", user)
    return booking


def mark_visit(booking: Booking, status: str, now: datetime | None = None) -> Booking:
    """completed / no_show, once the visit has started."""
    now = now or timezone.now()
    if status not in (Booking.Status.COMPLETED, Booking.Status.NO_SHOW):
        raise NotCancellable
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        allowed = (Booking.Status.CONFIRMED, Booking.Status.COMPLETED, Booking.Status.NO_SHOW)
        if booking.status not in allowed or booking.starts_at > now:
            raise NotCancellable
        booking.status = status
        booking.save(update_fields=["status"])
        # The last visit is the latest completed one: a no-show is not a visit.
        last = (
            Booking.objects.filter(client_id=booking.client_id, status=Booking.Status.COMPLETED)
            .order_by("-starts_at")
            .values_list("starts_at", flat=True)
            .first()
        )
        Client.objects.filter(pk=booking.client_id).update(last_visit_at=last)
    return booking


def cancel_by_shop(
    booking: Booking, notify_client: bool, now: datetime | None = None, actor=None
) -> Booking:
    now = now or timezone.now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related("client", "barber", "service")
            .get(pk=booking.pk)
        )
        if booking.status != Booking.Status.CONFIRMED or booking.starts_at <= now:
            raise NotCancellable
        booking.status = Booking.Status.CANCELLED
        booking.cancelled_at = now
        booking.cancelled_by = Booking.CancelledBy.STAFF
        booking.save(update_fields=["status", "cancelled_at", "cancelled_by"])
    logger.info("Booking %s cancelled by the shop", booking.public_id)
    if notify_client:
        notify.booking_cancelled_by_shop(booking)
    notify.barber_informed_of_shop_change(booking, "Wizyta odwołana przez salon", actor)
    return booking
