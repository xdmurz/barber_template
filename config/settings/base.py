"""Base settings shared by all environments.

Every environment-specific value comes from environment variables (see .env.example).
"""

import re
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy as _

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
# A local .env file is optional; real environments pass variables directly.
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "django.contrib.postgres",
    "apps.core",
    "apps.catalog",
    "apps.scheduling",
    "apps.privacy",
    "apps.notifications",
    "apps.verification",
    "apps.bookings",
    "apps.staff",
]

MIDDLEWARE = [
    "apps.core.middleware.HealthzMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.staff.middleware.TwoFactorMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.site",
            ],
        },
    },
]

DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DATABASE_CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Internationalization -------------------------------------------------
# Polish is the default; every public URL carries a language prefix (/pl/, /en/),
# so no language cookie is needed (privacy by default).
LANGUAGE_CODE = "pl"
LANGUAGES = [
    ("pl", _("Polish")),
    ("en", _("English")),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
USE_I18N = True
USE_TZ = True
TIME_ZONE = "Europe/Warsaw"  # Display timezone of the shop; all datetimes are stored in UTC.

# --- Booking rules -----------------------------------------------------------
# Slots start every BOOKING_SLOT_STEP_MIN minutes (aligned to the local clock), no sooner
# than BOOKING_MIN_LEAD_TIME_MIN from now and at most BOOKING_MAX_DAYS_AHEAD days ahead.
# BOOKING_BUFFER_MIN keeps that many free minutes around every booking.
BOOKING_SLOT_STEP_MIN = env.int("BOOKING_SLOT_STEP_MIN", default=15)
BOOKING_MIN_LEAD_TIME_MIN = env.int("BOOKING_MIN_LEAD_TIME_MIN", default=60)
BOOKING_MAX_DAYS_AHEAD = env.int("BOOKING_MAX_DAYS_AHEAD", default=30)
BOOKING_BUFFER_MIN = env.int("BOOKING_BUFFER_MIN", default=0)
# Closed on Polish public holidays unless the shop enters its own hours for that date.
BOOKING_CLOSED_ON_PUBLIC_HOLIDAYS = env.bool("BOOKING_CLOSED_ON_PUBLIC_HOLIDAYS", default=True)
# Where slot calculation gets busy time from (confirmed bookings and unexpired holds).
SCHEDULING_BUSY_PROVIDER = "apps.bookings.services.busy_intervals"
# An unconfirmed booking holds its slot this long while the client enters the SMS code.
BOOKING_HOLD_MIN = env.int("BOOKING_HOLD_MIN", default=10)
# Clients can cancel online until this many minutes before the visit.
BOOKING_CANCEL_NOTICE_MIN = env.int("BOOKING_CANCEL_NOTICE_MIN", default=120)
# Online booking accepts only these country prefixes (SMS pumping protection).
BOOKING_PHONE_PREFIXES = env.list("BOOKING_PHONE_PREFIXES", default=["+48"])
# Abuse limits, counted from the database (no cache server needed).
BOOKING_LIMIT_PER_IP_HOUR = env.int("BOOKING_LIMIT_PER_IP_HOUR", default=10)
BOOKING_LIMIT_PER_IP_DAY = env.int("BOOKING_LIMIT_PER_IP_DAY", default=30)
SMS_LIMIT_PER_PHONE_HOUR = env.int("SMS_LIMIT_PER_PHONE_HOUR", default=5)
SMS_LIMIT_PER_PHONE_DAY = env.int("SMS_LIMIT_PER_PHONE_DAY", default=10)
# Hard cap on all SMS sent per day: protects the SMS budget if everything else fails.
SMS_DAILY_CAP = env.int("SMS_DAILY_CAP", default=300)
# Reverse proxies in front of Django that append to X-Forwarded-For (0 = use REMOTE_ADDR).
NUM_PROXIES = env.int("DJANGO_NUM_PROXIES", default=0)
# Version of the privacy policy and terms the client agrees to; change it with the texts.
LEGAL_TEXT_VERSION = env("LEGAL_TEXT_VERSION", default="2026-12-19")
# Client data is anonymized after this many months with no booking of any status
# (apply_retention).
DATA_RETENTION_MONTHS = env.int("DATA_RETENTION_MONTHS", default=24)
# Shorter-lived records (apply_retention): the SMS log, SMS code records and the staff
# access log.
SMS_LOG_RETENTION_DAYS = env.int("SMS_LOG_RETENTION_DAYS", default=90)
VERIFICATION_RETENTION_DAYS = env.int("VERIFICATION_RETENTION_DAYS", default=30)
ACCESS_LOG_RETENTION_MONTHS = env.int("ACCESS_LOG_RETENTION_MONTHS", default=24)
# SMS reminders, in minutes before the visit (send_reminders, from cron). Empty = none.
BOOKING_REMINDERS_MIN = sorted(
    {int(m) for m in env.list("BOOKING_REMINDERS_MIN", default=["1440", "120"]) if m},
    reverse=True,
)

# Public address of the site, used in links sent by SMS and email (no trailing slash).
SITE_URL = env("SITE_URL", default="http://localhost:8000")

# --- SMS ----------------------------------------------------------------------
# console: SMS printed to the log; outbox: stored and shown at /dev/outbox/ (staff only);
# smsapi: sent through SMSAPI.pl. Codes are stored readable only by console/outbox.
SMS_BACKEND = env("SMS_BACKEND", default="console")
SMSAPI_TOKEN = env("SMSAPI_TOKEN", default="")
SMSAPI_URL = env("SMSAPI_URL", default="https://api.smsapi.pl/sms.do")
# Sender name registered in SMSAPI; empty = the provider's default sender.
SMSAPI_SENDER = env("SMSAPI_SENDER", default="")
# True: SMSAPI validates the request but sends nothing and charges nothing.
SMSAPI_TEST = env.bool("SMSAPI_TEST", default=False)
# Secret part of the delivery report URL (/sms/delivery/<token>/), sent with each SMS as
# notify_url. Empty = no delivery reports. Generate: python -c "import secrets;
# print(secrets.token_urlsafe(32))"
SMSAPI_CALLBACK_TOKEN = env("SMSAPI_CALLBACK_TOKEN", default="")
# Replace Polish letters (ą→a) so an SMS fits 160 characters instead of 70.
SMS_ASCII_ONLY = env.bool("SMS_ASCII_ONLY", default=True)
# check --deploy warns about console/outbox in production; True allows them (staging).
SMS_ALLOW_FAKE_BACKEND = env.bool("SMS_ALLOW_FAKE_BACKEND", default=False)

# --- Email --------------------------------------------------------------------
# EMAIL_URL examples: smtp+tls://user:pass@smtp.example.eu:587, smtp://mailpit:1025,
# consolemail:// (printed to the log).
vars().update(env.email_url("EMAIL_URL", default="consolemail://"))
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="rezerwacje@localhost")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
# Who gets an email about new and cancelled bookings (comma separated; empty = nobody).
BOOKING_NOTIFY_EMAILS = env.list("BOOKING_NOTIFY_EMAILS", default=[])

# --- Static files -----------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
# Uploaded images (hero, barbers, gallery). Served by the reverse proxy in production.
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
FILE_UPLOAD_PERMISSIONS = 0o640
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# --- Admin ----------------------------------------------------------------
# Non-default admin path, configured per deployment.
ADMIN_URL = env("DJANGO_ADMIN_URL", default="admin/")

# --- Staff ---------------------------------------------------------------------
# Staff panel and admin require an authenticator-app code after the password.
STAFF_REQUIRE_2FA = env.bool("STAFF_REQUIRE_2FA", default=True)
LOGIN_URL = "staff:login"
# Failed password logins (staff panel and admin) allowed in 15 minutes from one address:
# per account, and in total. Then that address is refused for the rest of the window.
STAFF_LOGIN_LIMIT_PER_USER = env.int("STAFF_LOGIN_LIMIT_PER_USER", default=10)
STAFF_LOGIN_LIMIT_PER_IP = env.int("STAFF_LOGIN_LIMIT_PER_IP", default=30)

# --- Scheduler (run_scheduler) ---------------------------------------------------------
# Local time of the daily jobs (apply_retention, cleanup_media, check_backups), "HH:MM";
# in production keep it shortly after BACKUP_AT.
SCHEDULER_DAILY_AT = env("SCHEDULER_DAILY_AT", default="03:30")
if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", SCHEDULER_DAILY_AT):
    raise ImproperlyConfigured('SCHEDULER_DAILY_AT must look like "03:30".')

# Folder with the backup files, watched by the daily check_backups job ("" = no check).
BACKUP_DIR = env("BACKUP_DIR", default="")
BACKUP_MAX_AGE_HOURS = env.int("BACKUP_MAX_AGE_HOURS", default=26)

# --- Error emails -----------------------------------------------------------------------
# Who gets an email about server errors (comma separated; empty = nobody). The email has
# the message and traceback without request data or variable values; secret-looking URL
# parts are masked. Exception messages themselves can still contain data.
ADMINS = [("", e) for e in env.list("ERROR_EMAILS", default=[])]

# --- Security (all environments) -------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# Strict Content-Security-Policy: only first-party resources (no CDNs, no trackers).
# Optional integrations (map, analytics) must extend this explicitly in later stages.
CONTENT_SECURITY_POLICY = {
    "default-src": ["'self'"],
    "script-src": ["'self'"],
    "style-src": ["'self'"],
    "img-src": ["'self'", "data:"],
    "font-src": ["'self'"],
    "connect-src": ["'self'"],
    "frame-src": ["'none'"],
    "object-src": ["'none'"],
    "base-uri": ["'self'"],
    "form-action": ["'self'"],
    "frame-ancestors": ["'none'"],
}
PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"

# --- Logging --------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"mask_secrets": {"()": "config.reporting.MaskSecretsFilter"}},
    "formatters": {
        "simple": {"format": "{asctime} {levelname} {name} {message}", "style": "{"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
            # Booking links and callback tokens in logged paths are masked.
            "filters": ["mask_secrets"],
        },
        "error_email": {"class": "config.reporting.ErrorEmailHandler", "level": "ERROR"},
    },
    "loggers": {
        # Replace Django's default handlers: its error email would include request data
        # (phone numbers, codes). Errors reach error_email through the root logger.
        "django": {"handlers": [], "level": "INFO", "propagate": True},
    },
    "root": {
        "handlers": ["console", "error_email"],
        "level": env("DJANGO_LOG_LEVEL", default="INFO"),
    },
}
