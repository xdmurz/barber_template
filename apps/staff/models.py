from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class AccessLog(models.Model):
    """Who looked at which client's personal data, and when (RODO accountability)."""

    class Action(models.TextChoices):
        REVEAL_PHONE = "reveal_phone", _("revealed phone number")
        VIEW_CLIENT = "view_client", _("opened client record")
        EXPORT = "export", _("exported client data")
        ERASE = "erase", _("erased client data")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="access_logs",
        verbose_name=_("user"),
    )
    client = models.ForeignKey(
        "bookings.Client",
        on_delete=models.SET_NULL,
        null=True,
        related_name="access_logs",
        verbose_name=_("client"),
    )
    booking = models.ForeignKey(
        "bookings.Booking",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="access_logs",
        verbose_name=_("booking"),
    )
    action = models.CharField(_("action"), max_length=20, choices=Action.choices)
    at = models.DateTimeField(_("when"), default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-at", "-id"]
        verbose_name = _("access log entry")
        verbose_name_plural = _("access log")

    def __str__(self) -> str:
        return f"{self.user} – {self.get_action_display()}"


class LoginFailure(models.Model):
    """One failed password login (see ``throttle.py``). Keys are keyed hashes, not names
    or addresses; rows older than a day are deleted by ``apply_retention``."""

    user_key = models.CharField(max_length=64, db_index=True)
    ip_key = models.CharField(max_length=64, db_index=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        verbose_name = _("failed login")
        verbose_name_plural = _("failed logins")

    def __str__(self) -> str:
        return f"failed login {self.at:%Y-%m-%d %H:%M}"


class TOTPDevice(models.Model):
    """Authenticator app of a staff account (RFC 6238 time-based codes)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="totp_device",
        verbose_name=_("user"),
    )
    secret = models.CharField(max_length=64)
    confirmed = models.BooleanField(_("confirmed"), default=False)
    # Last accepted time step: a code cannot be used twice.
    last_step = models.BigIntegerField(default=0)
    # Wrong codes in a row, and the lock they cause (kept here, not in the session).
    failures = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)

    class Meta:
        verbose_name = _("two-factor device")
        verbose_name_plural = _("two-factor devices")

    def __str__(self) -> str:
        return f"TOTP {self.user}"
