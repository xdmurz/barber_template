"""System checks for messaging settings. ``check --deploy`` flags development backends."""

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.utils.module_loading import import_string

FAKE_SMS_BACKENDS = {"console", "outbox", "locmem"}


@register()
def sms_backend_check(app_configs, **kwargs):
    from .sms import BACKENDS

    name = settings.SMS_BACKEND
    if name not in BACKENDS:
        try:
            import_string(name)
        except ImportError:
            return [
                Error(
                    f"SMS_BACKEND {name!r} is unknown.",
                    hint=f"Use one of: {', '.join(sorted(BACKENDS))}.",
                    id="notifications.E001",
                )
            ]
    if name == "smsapi" and not settings.SMSAPI_TOKEN:
        return [Error("SMS_BACKEND is smsapi but SMSAPI_TOKEN is empty.", id="notifications.E002")]
    token = settings.SMSAPI_CALLBACK_TOKEN
    if token and (len(token) < 24 or not token.replace("-", "").replace("_", "").isalnum()):
        return [
            Error(
                "SMSAPI_CALLBACK_TOKEN must be at least 24 URL-safe characters.",
                hint='Generate one: python -c "import secrets; print(secrets.token_urlsafe(32))"',
                id="notifications.E003",
            )
        ]
    return []


@register(Tags.security, deploy=True)
def messaging_deploy_check(app_configs, **kwargs):
    problems = []
    if settings.SMS_BACKEND in FAKE_SMS_BACKENDS and not settings.SMS_ALLOW_FAKE_BACKEND:
        problems.append(
            Warning(
                f"SMS_BACKEND is {settings.SMS_BACKEND!r}: no SMS will reach clients.",
                hint="Use smsapi in production, or set SMS_ALLOW_FAKE_BACKEND=True on staging.",
                id="notifications.W001",
            )
        )
    if settings.EMAIL_BACKEND.endswith(("console.EmailBackend", "locmem.EmailBackend")):
        problems.append(
            Warning(
                "Emails are not sent (console or memory backend).",
                hint="Set EMAIL_URL to your SMTP server.",
                id="notifications.W002",
            )
        )
    if not settings.SITE_URL.startswith("https://"):
        problems.append(
            Warning(
                "SITE_URL does not start with https://; links in SMS and emails would be wrong.",
                id="notifications.W003",
            )
        )
    return problems
