"""Production settings. Requires HTTPS behind a reverse proxy (Caddy)."""

import re

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .base import ADMIN_URL, ALLOWED_HOSTS, LANGUAGES, SECRET_KEY, env

DEBUG = False

if not ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must be set in production.")
if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 10 or SECRET_KEY.startswith("django-insecure"):
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be a long random value in production.")
# The admin is routed before the public URLs, so it must not shadow them.
_RESERVED_ADMIN_PATHS = {
    "admin",
    "api",
    "static",
    "media",
    "healthz",
    "dev",
    "sms",
    "staff",
    *(code for code, _ in LANGUAGES),
}
if (
    not re.fullmatch(r"[A-Za-z0-9_-]+/", ADMIN_URL)
    or ADMIN_URL.rstrip("/").lower() in _RESERVED_ADMIN_PATHS
):
    raise ImproperlyConfigured(
        'DJANGO_ADMIN_URL must be a non-default path like "panel-7f3k2/" in production.'
    )

CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

# HTTPS is terminated by the reverse proxy, which sets X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = env.int("DJANGO_HSTS_SECONDS", default=60 * 60 * 24 * 365)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("DJANGO_HSTS_INCLUDE_SUBDOMAINS", default=True)
SECURE_HSTS_PRELOAD = env.bool("DJANGO_HSTS_PRELOAD", default=False)

# Preload is opt-in: once a domain is on the browser preload list it is very hard to undo.
if not SECURE_HSTS_PRELOAD:
    SILENCED_SYSTEM_CHECKS = ["security.W021"]
