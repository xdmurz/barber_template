"""Error emails and logs without secrets.

Django's default error email contains request data and local variables (phone numbers,
codes). ``ErrorEmailHandler`` sends only the message and the traceback, masks long URL
segments (manage links, callback tokens) and sends the same error at most once per 10
minutes. ``MaskSecretsFilter`` applies the same masking to every logged line (Django logs
the path of each 4xx response). Exception messages can still carry data (for example a
database error naming a value), so error emails go to trusted people only.
"""

import logging
import re
import sys
import time
import traceback

from django.conf import settings
from django.core.mail import mail_admins

# Path segments that look like secrets: long URL-safe strings (tokens). UUIDs (booking
# ids) are not secret and stay readable.
SECRET_SEGMENT = re.compile(r"/([A-Za-z0-9_-]{24,})(?=/|$)")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The delivery report token is masked whatever its length.
CALLBACK = re.compile(r"/sms/delivery/[^/\s]+")
HIDDEN = "…"
REPEAT_AFTER = 600
MAX_REMEMBERED = 500

_last_sent: dict[str, float] = {}


def mask(text: str) -> str:
    text = CALLBACK.sub(f"/sms/delivery/{HIDDEN}", text)
    return SECRET_SEGMENT.sub(
        lambda m: m.group(0) if UUID.fullmatch(m.group(1)) else f"/{HIDDEN}", text
    )


class MaskSecretsFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        masked = mask(message)
        if masked != message:
            record.msg, record.args = masked, None
        return True


class ErrorEmailHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if not settings.ADMINS:
            return
        try:
            message = mask(record.getMessage())
            key = f"{record.name}:{message}"
            now = time.monotonic()
            if now - _last_sent.get(key, -REPEAT_AFTER) < REPEAT_AFTER:
                return
            if len(_last_sent) >= MAX_REMEMBERED:
                _last_sent.clear()
            _last_sent[key] = now
            body = message
            if record.exc_info:
                body += "\n\n" + mask("".join(traceback.format_exception(*record.exc_info)))
            # A header must be one line (Django refuses newlines in a subject).
            subject = " ".join(message.split())[:120]
            mail_admins(f"{record.levelname}: {subject}", body, fail_silently=True)
        except Exception:
            self.handleError(record)

    def handleError(self, record: logging.LogRecord) -> None:
        # The default prints the whole record (unmasked) to stderr: name the failure only.
        if logging.raiseExceptions:
            sys.stderr.write(f"Error email for a {record.levelname} log record failed\n")
