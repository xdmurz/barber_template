"""Password guessing protection for the staff login and the admin login.

Failed logins are counted in the database (shared by all workers) as keyed hashes of the
username and the client address (an IPv6 address counts by its /64 network, which one
client can rotate through). Logins are refused, even with the right password, for an
address that has failed ``STAFF_LOGIN_LIMIT_PER_USER`` times for that account or
``STAFF_LOGIN_LIMIT_PER_IP`` times in total within 15 minutes. The lock is per address on
purpose: an attacker elsewhere cannot lock the owner out. Guessing from many addresses is
still stopped by the second step (authenticator code, with its own lockout). A successful
login clears the account's failures; ``manage.py unlock_logins`` clears them by hand.
"""

import ipaddress
from datetime import timedelta

from django.conf import settings
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import signals
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.dispatch import receiver
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext_lazy as _

from .models import LoginFailure

WINDOW = timedelta(minutes=15)


def _key(kind: str, value: str) -> str:
    return salted_hmac(f"staff.login.{kind}", value, algorithm="sha256").hexdigest()


def _network(ip: str) -> str:
    """The address as counted: IPv4 as is, IPv6 by its /64 network."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip or "-"
    if address.version == 4:
        return str(address)
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network(f"{address}/64", strict=False))


def _keys(request, username: str) -> tuple[str, str]:
    from apps.bookings.services import client_ip

    ip = client_ip(request) if request is not None else ""
    return _key("user", (username or "").strip().lower()), _key("ip", _network(ip))


def is_locked(request, username: str) -> bool:
    user_key, ip_key = _keys(request, username)
    since = timezone.now() - WINDOW
    recent = LoginFailure.objects.filter(at__gte=since)
    return (
        recent.filter(user_key=user_key, ip_key=ip_key).count()
        >= settings.STAFF_LOGIN_LIMIT_PER_USER
        or recent.filter(ip_key=ip_key).count() >= settings.STAFF_LOGIN_LIMIT_PER_IP
    )


def unlock(username: str | None = None) -> int:
    """Clear failed logins (all, or one account's). Returns how many were removed."""
    failures = LoginFailure.objects.all()
    if username:
        failures = failures.filter(user_key=_key("user", username.strip().lower()))
    return failures.delete()[0]


@receiver(signals.user_login_failed)
def record_failure(sender, credentials, request=None, **kwargs):
    user_key, ip_key = _keys(request, credentials.get("username", ""))
    LoginFailure.objects.create(user_key=user_key, ip_key=ip_key)


@receiver(signals.user_logged_in)
def clear_failures(sender, request, user, **kwargs):
    user_key, _ip_key = _keys(request, user.get_username())
    LoginFailure.objects.filter(user_key=user_key).delete()


THROTTLED = _("Too many failed logins. Try again in 15 minutes.")


class ThrottleMixin:
    def clean(self):
        if is_locked(self.request, self.cleaned_data.get("username", "")):
            raise ValidationError(THROTTLED, code="throttled")
        return super().clean()


class ThrottledAuthenticationForm(ThrottleMixin, AuthenticationForm):
    """The staff panel login."""


class ThrottledAdminAuthenticationForm(ThrottleMixin, AdminAuthenticationForm):
    """The admin's own login page (staff accounts only, as in Django's admin form)."""
