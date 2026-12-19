from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security, deploy=True)
def two_factor_check(app_configs, **kwargs):
    if not settings.STAFF_REQUIRE_2FA:
        return [
            Warning(
                "STAFF_REQUIRE_2FA is off: staff and admin accounts log in with a password only.",
                id="staff.W001",
            )
        ]
    return []
