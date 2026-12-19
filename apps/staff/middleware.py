from urllib.parse import quote

from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import translation

from .roles import needs_second_factor

SESSION_KEY = "staff_2fa_device"


def device_marker(device) -> str:
    """What the session remembers: user and device. Removing the device (reset) ends
    the second step of every session that used it."""
    return f"{device.user_id}:{device.pk}"


def _verified(request, user) -> bool:
    from .models import TOTPDevice

    marker = request.session.get(SESSION_KEY, "")
    user_id, _sep, device_id = marker.partition(":")
    if user_id != str(user.pk) or not device_id.isdigit():
        return False
    return TOTPDevice.objects.filter(pk=int(device_id), user=user, confirmed=True).exists()


def _prefixes() -> tuple[str, ...]:
    paths = [f"/{settings.ADMIN_URL}", "/dev/"]
    for code, _name in settings.LANGUAGES:
        with translation.override(code):
            paths.append(reverse("staff:day"))
    return tuple(paths)


def _exempt() -> tuple[str, ...]:
    paths = [f"/{settings.ADMIN_URL}logout/"]
    for code, _name in settings.LANGUAGES:
        with translation.override(code):
            paths += [reverse("staff:two_factor"), reverse("staff:login"), reverse("staff:logout")]
    return tuple(paths)


class TwoFactorMiddleware:
    """Staff pages, the admin and the dev outbox need a second factor after the password.

    Turned off with ``STAFF_REQUIRE_2FA=False`` (development); ``check --deploy`` warns.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self._paths = None

    def __call__(self, request):
        if settings.STAFF_REQUIRE_2FA and self._needs_code(request):
            target = reverse("staff:two_factor")
            # After the code, go back to the page, or for a form post to the panel.
            back = request.get_full_path() if request.method == "GET" else reverse("staff:day")
            return redirect(f"{target}?next={quote(back)}")
        return self.get_response(request)

    def _needs_code(self, request) -> bool:
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return False
        if self._paths is None:
            self._paths = (_prefixes(), _exempt())
        protected, exempt = self._paths
        path = request.path
        if not path.startswith(protected) or path.startswith(exempt):
            return False
        if not needs_second_factor(user):
            return False
        return not _verified(request, user)
