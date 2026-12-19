"""Log of every SMS: what was sent, to whom, by which backend, and whether it worked.

The log also feeds the rate limits. One-time codes are stored only by the development
backends (console, outbox); with a real provider the code is masked.
"""

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.phone import mask_phone


class SmsMessage(models.Model):
    class Kind(models.TextChoices):
        CODE = "code", _("verification code")
        CONFIRMATION = "confirmation", _("booking confirmed")
        CANCELLATION = "cancellation", _("booking cancelled")
        REMINDER = "reminder", _("visit reminder")
        TEST = "test", _("test message")

    class Status(models.TextChoices):
        QUEUED = "queued", _("queued")
        SENT = "sent", _("sent")
        DELIVERED = "delivered", _("delivered")
        UNDELIVERED = "undelivered", _("not delivered")
        FAILED = "failed", _("failed")

    phone = models.CharField(_("phone"), max_length=16, db_index=True)
    body = models.TextField(_("text"))
    kind = models.CharField(_("kind"), max_length=20, choices=Kind.choices)
    status = models.CharField(
        _("status"), max_length=20, choices=Status.choices, default=Status.QUEUED
    )
    backend = models.CharField(_("backend"), max_length=40)
    provider_id = models.CharField(
        _("provider message id"), max_length=64, blank=True, db_index=True
    )
    error = models.CharField(_("error"), max_length=255, blank=True)
    booking = models.ForeignKey(
        "bookings.Booking",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sms_messages",
        verbose_name=_("booking"),
    )
    # Last delivery report from the provider (SMSAPI status code, e.g. 404 = delivered).
    delivery_code = models.PositiveSmallIntegerField(_("delivery report"), null=True, blank=True)
    delivery_at = models.DateTimeField(_("delivery report at"), null=True, blank=True)
    ip_hash = models.CharField(_("IP hash"), max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = _("SMS message")
        verbose_name_plural = _("SMS messages")

    def __str__(self) -> str:
        return f"{self.get_kind_display()} → {mask_phone(self.phone)}"
