import hashlib
import uuid

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeBoundary, RangeOperators
from django.db import models
from django.db.models import F, Func, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.phone import mask_phone


class TsTzRange(Func):
    function = "TSTZRANGE"
    output_field = DateTimeRangeField()


class Client(models.Model):
    """A person who booked. No account: first name and phone only (data minimization)."""

    first_name = models.CharField(_("first name"), max_length=50)
    phone = models.CharField(_("phone"), max_length=16, unique=True)
    email = models.EmailField(_("email"), blank=True)
    language = models.CharField(
        _("language"), max_length=5, choices=settings.LANGUAGES, default="pl"
    )
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    last_visit_at = models.DateTimeField(_("last visit"), null=True, blank=True)
    # The client asked not to get SMS reminders (objection; set in the admin).
    no_reminders = models.BooleanField(_("no SMS reminders"), default=False)
    # Set when the personal data was erased (retention or a request); bookings stay for
    # statistics, without anything that identifies the person.
    anonymized_at = models.DateTimeField(_("anonymized at"), null=True, blank=True)

    class Meta:
        ordering = ["first_name", "id"]
        verbose_name = _("client")
        verbose_name_plural = _("clients")

    def __str__(self) -> str:
        if self.anonymized_at:
            return _("anonymized client #%(id)s") % {"id": self.pk}
        return f"{self.first_name} ({mask_phone(self.phone)})"


class BookingQuerySet(models.QuerySet):
    def holding(self, now=None) -> "BookingQuerySet":
        """Bookings that occupy their time: confirmed, or awaiting a code within the hold."""
        now = now or timezone.now()
        return self.filter(
            Q(status=Booking.Status.CONFIRMED)
            | Q(status=Booking.Status.PENDING, hold_expires_at__gt=now)
        )


class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending_verification", _("awaiting SMS code")
        CONFIRMED = "confirmed", _("confirmed")
        CANCELLED = "cancelled", _("cancelled")
        COMPLETED = "completed", _("completed")
        NO_SHOW = "no_show", _("no-show")
        EXPIRED = "expired", _("expired (no code entered)")

    class Source(models.TextChoices):
        ONLINE = "online", _("online")
        STAFF = "staff", _("by staff")

    class CancelledBy(models.TextChoices):
        CLIENT = "client", _("client")
        STAFF = "staff", _("shop")

    # Statuses covered by the no-overlap constraint.
    BLOCKING = (Status.PENDING, Status.CONFIRMED)

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    client = models.ForeignKey(
        Client, on_delete=models.PROTECT, related_name="bookings", verbose_name=_("client")
    )
    barber = models.ForeignKey(
        "catalog.Barber",
        on_delete=models.PROTECT,
        related_name="bookings",
        verbose_name=_("barber"),
    )
    service = models.ForeignKey(
        "catalog.Service",
        on_delete=models.PROTECT,
        related_name="bookings",
        verbose_name=_("service"),
    )
    starts_at = models.DateTimeField(_("starts at"))
    ends_at = models.DateTimeField(_("ends at"))
    # End of the time kept free for this booking: ends_at plus the buffer at booking time.
    blocked_until = models.DateTimeField(_("blocked until"))
    # Snapshot at booking time: later price or duration changes do not alter the booking.
    duration_min = models.PositiveSmallIntegerField(_("duration (minutes)"))
    price_pln = models.DecimalField(_("price (PLN)"), max_digits=7, decimal_places=2)
    price_is_from = models.BooleanField(_("price “from”"), default=False)
    language = models.CharField(_("language"), max_length=5, choices=settings.LANGUAGES)
    status = models.CharField(
        _("status"), max_length=24, choices=Status.choices, default=Status.PENDING
    )
    hold_expires_at = models.DateTimeField(_("hold expires at"), null=True, blank=True)
    manage_token_hash = models.CharField(
        max_length=64, unique=True, null=True, blank=True, editable=False
    )
    ip_hash = models.CharField(_("IP hash"), max_length=64, blank=True, editable=False)
    created_at = models.DateTimeField(_("created at"), default=timezone.now, db_index=True)
    confirmed_at = models.DateTimeField(_("confirmed at"), null=True, blank=True)
    cancelled_at = models.DateTimeField(_("cancelled at"), null=True, blank=True)
    cancelled_by = models.CharField(
        _("cancelled by"), max_length=10, choices=CancelledBy.choices, blank=True
    )
    source = models.CharField(
        _("source"), max_length=10, choices=Source.choices, default=Source.ONLINE
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("created by"),
    )
    # The smallest reminder offset (minutes before the visit) already handled, so each
    # reminder goes out once even if cron runs late or twice (BOOKING_REMINDERS_MIN).
    last_reminder_min = models.PositiveIntegerField(
        _("last reminder (minutes before)"), null=True, blank=True, editable=False
    )

    objects = BookingQuerySet.as_manager()

    class Meta:
        ordering = ["starts_at"]
        verbose_name = _("booking")
        verbose_name_plural = _("bookings")
        indexes = [models.Index(fields=["barber", "starts_at"], name="booking_barber_start")]
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at")), name="booking_ends_after_start"
            ),
            models.CheckConstraint(
                condition=Q(blocked_until__gte=F("ends_at")), name="booking_blocked_after_end"
            ),
            # No double booking: a barber's blocking bookings may not overlap, even when two
            # requests race. Expired holds must be marked expired before the slot is reused.
            ExclusionConstraint(
                name="booking_no_overlap",
                expressions=[
                    (
                        TsTzRange("starts_at", "blocked_until", RangeBoundary()),
                        RangeOperators.OVERLAPS,
                    ),
                    ("barber", RangeOperators.EQUAL),
                ],
                condition=Q(status__in=["pending_verification", "confirmed"]),
            ),
        ]

    def __str__(self) -> str:
        local = timezone.localtime(self.starts_at)
        return f"{local:%Y-%m-%d %H:%M} {self.service} – {self.barber}"

    @staticmethod
    def hash_token(raw: str) -> str:
        # The token has 256 bits of entropy, so a plain hash is enough (no brute force).
        return hashlib.sha256(raw.encode()).hexdigest()
