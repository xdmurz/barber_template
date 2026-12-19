"""One-time SMS codes: generation, hashing and checking. No I/O except the model.

Limits (ARCHITECTURE "OTP and SMS budget protection"): a code lives 5 minutes, at most
5 wrong attempts per booking, a new code no sooner than 60 s, at most 3 codes per booking.
"""

import hmac
import secrets
from datetime import datetime, timedelta
from enum import Enum

from django.utils.crypto import salted_hmac

from .models import PhoneVerification

CODE_LENGTH = 6
CODE_TTL = timedelta(minutes=5)
MAX_ATTEMPTS = 5
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_SENDS = 3


class Check(Enum):
    OK = "ok"
    WRONG = "wrong"
    EXPIRED = "expired"  # this code timed out; a new one may be requested
    LOCKED = "locked"  # too many wrong attempts
    ALREADY = "already"  # already verified


def _hash(verification: PhoneVerification, code: str) -> str:
    message = f"{verification.booking.public_id}:{code}"
    return salted_hmac("verification.code", message, algorithm="sha256").hexdigest()


def new_code(verification: PhoneVerification, now: datetime) -> str:
    """Generate a code, store its hash and count the send. The caller saves and sends."""
    code = f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"
    verification.code_hash = _hash(verification, code)
    verification.expires_at = now + CODE_TTL
    verification.sent_count += 1
    verification.last_sent_at = now
    return code


def resend_wait(verification: PhoneVerification, now: datetime) -> int:
    """Seconds until a new code may be sent (0 = now); -1 if no more codes are allowed."""
    if verification.sent_count >= MAX_SENDS:
        return -1
    if verification.last_sent_at is None:
        return 0
    left = verification.last_sent_at + RESEND_COOLDOWN - now
    return max(0, int(left.total_seconds() + 0.999))


def attempts_left(verification: PhoneVerification) -> int:
    return max(0, MAX_ATTEMPTS - verification.attempts)


def check(verification: PhoneVerification, code: str, now: datetime) -> Check:
    """Compare in constant time and count wrong attempts. The caller saves."""
    if verification.verified_at:
        return Check.ALREADY
    if verification.attempts >= MAX_ATTEMPTS:
        return Check.LOCKED
    code = (code or "").strip().replace(" ", "")
    valid_format = code.isascii() and code.isdigit() and len(code) == CODE_LENGTH
    if valid_format and now < verification.expires_at:
        if hmac.compare_digest(_hash(verification, code), verification.code_hash):
            verification.verified_at = now
            return Check.OK
    elif valid_format:
        return Check.EXPIRED
    verification.attempts += 1
    return Check.LOCKED if verification.attempts >= MAX_ATTEMPTS else Check.WRONG
