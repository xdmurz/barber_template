from django.db import models
from django.utils.translation import gettext_lazy as _


class PhoneVerification(models.Model):
    """The SMS code of one booking. Only an HMAC of the code is stored."""

    booking = models.OneToOneField(
        "bookings.Booking",
        on_delete=models.CASCADE,
        related_name="verification",
        verbose_name=_("booking"),
    )
    phone = models.CharField(_("phone"), max_length=16)
    code_hash = models.CharField(max_length=64)
    attempts = models.PositiveSmallIntegerField(_("wrong attempts"), default=0)
    sent_count = models.PositiveSmallIntegerField(_("codes sent"), default=0)
    last_sent_at = models.DateTimeField(_("last code sent at"), null=True, blank=True)
    expires_at = models.DateTimeField(_("code expires at"))
    verified_at = models.DateTimeField(_("verified at"), null=True, blank=True)
    # Details from the booking form, applied to the client only after the code is verified.
    first_name = models.CharField(_("first name"), max_length=50, blank=True)
    email = models.EmailField(_("email"), blank=True)

    class Meta:
        verbose_name = _("phone verification")
        verbose_name_plural = _("phone verifications")

    def __str__(self) -> str:
        return f"verification #{self.pk}"
