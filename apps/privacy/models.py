"""Consents: what a client agreed to, to which text version, and when (RODO art. 7(1))."""

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Consent(models.Model):
    class Kind(models.TextChoices):
        BOOKING = "booking", _("booking: terms and processing of booking data")
        MARKETING = "marketing", _("marketing messages")

    client = models.ForeignKey(
        "bookings.Client",
        on_delete=models.CASCADE,
        related_name="consents",
        verbose_name=_("client"),
    )
    booking = models.ForeignKey(
        "bookings.Booking",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="consents",
        verbose_name=_("booking"),
    )
    kind = models.CharField(_("kind"), max_length=20, choices=Kind.choices)
    text_version = models.CharField(_("text version"), max_length=40)
    given_at = models.DateTimeField(_("given at"), default=timezone.now)
    withdrawn_at = models.DateTimeField(_("withdrawn at"), null=True, blank=True)

    class Meta:
        ordering = ["-given_at"]
        verbose_name = _("consent")
        verbose_name_plural = _("consents")

    def __str__(self) -> str:
        return f"{self.get_kind_display()} ({self.text_version})"
