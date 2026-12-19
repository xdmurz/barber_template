"""Booking rules, configured per deployment through environment variables."""

from dataclasses import dataclass
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

MAX_DAYS_AHEAD_LIMIT = 365


@dataclass(frozen=True)
class BookingRules:
    slot_step: timedelta
    min_lead_time: timedelta
    max_days_ahead: int
    buffer: timedelta
    timezone: ZoneInfo
    closed_on_public_holidays: bool = True

    @classmethod
    def from_settings(cls) -> "BookingRules":
        if settings.BOOKING_SLOT_STEP_MIN <= 0 or 1440 % settings.BOOKING_SLOT_STEP_MIN:
            raise ImproperlyConfigured(
                "BOOKING_SLOT_STEP_MIN must divide a day, e.g. 5, 10, 15, 30."
            )
        if min(settings.BOOKING_MIN_LEAD_TIME_MIN, settings.BOOKING_MAX_DAYS_AHEAD,
               settings.BOOKING_BUFFER_MIN) < 0:  # fmt: skip
            raise ImproperlyConfigured("Booking rules cannot be negative.")
        if settings.BOOKING_MAX_DAYS_AHEAD > MAX_DAYS_AHEAD_LIMIT:
            raise ImproperlyConfigured(
                f"BOOKING_MAX_DAYS_AHEAD cannot exceed {MAX_DAYS_AHEAD_LIMIT} days."
            )
        if max(settings.BOOKING_MIN_LEAD_TIME_MIN, settings.BOOKING_BUFFER_MIN) > 60 * 24 * 30:
            raise ImproperlyConfigured("Lead time and buffer must be at most 30 days.")
        return cls(
            slot_step=timedelta(minutes=settings.BOOKING_SLOT_STEP_MIN),
            min_lead_time=timedelta(minutes=settings.BOOKING_MIN_LEAD_TIME_MIN),
            max_days_ahead=settings.BOOKING_MAX_DAYS_AHEAD,
            buffer=timedelta(minutes=settings.BOOKING_BUFFER_MIN),
            timezone=ZoneInfo(settings.TIME_ZONE),
            closed_on_public_holidays=settings.BOOKING_CLOSED_ON_PUBLIC_HOLIDAYS,
        )
