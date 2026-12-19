"""Availability from the database: who can do which service, when."""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.module_loading import import_string

from apps.catalog.models import Barber, BarberService, Service

from . import slots
from .holidays import is_polish_holiday
from .models import ScheduleException, WorkingHours
from .rules import BookingRules

# Returns, per barber id, the busy intervals (UTC) overlapping [start, end).
BusyProvider = Callable[[Iterable[int], datetime, datetime], dict[int, list[slots.Interval]]]


def no_bookings(barber_ids, start, end) -> dict[int, list[slots.Interval]]:
    """A busy provider that sees no bookings (tests, previews)."""
    return {}


def default_busy_provider() -> BusyProvider:
    """``SCHEDULING_BUSY_PROVIDER``: by default the bookings app's confirmed bookings and holds.

    Loaded by dotted path so this app does not import the bookings app, which imports it.
    """
    return import_string(settings.SCHEDULING_BUSY_PROVIDER)


@dataclass
class Slot:
    start: datetime  # UTC
    barber_ids: list[int] = field(default_factory=list)


class Unavailable(Exception):
    """The service, barber or combination cannot be booked."""


def offers(service: Service, barber: Barber | None) -> list[BarberService]:
    """Active barbers offering an active service (one barber, or all of them)."""
    if not service.is_active:
        raise Unavailable("service")
    links = BarberService.objects.filter(service=service, barber__is_active=True).select_related(
        "barber", "service"
    )
    if barber is not None:
        links = links.filter(barber=barber)
    links = list(links)
    if barber is not None and not links:
        raise Unavailable("barber")
    return links


class Schedule:
    """Working hours and exceptions of some barbers over a date range, loaded in two queries."""

    def __init__(self, barber_ids: list[int], first: date, last: date, rules: BookingRules):
        self.rules = rules
        self.weekly: dict[tuple[int, int], list[tuple[time, time]]] = defaultdict(list)
        for row in WorkingHours.objects.filter(barber_id__in=barber_ids):
            self.weekly[(row.barber_id, row.weekday)].append((row.start, row.end))
        self.exceptions: dict[tuple[int | None, date], list[slots.DayRule]] = defaultdict(list)
        rows = ScheduleException.objects.filter(
            Q(barber_id__in=barber_ids) | Q(barber__isnull=True), date__range=(first, last)
        )
        for row in rows:
            self.exceptions[(row.barber_id, row.date)].append(row.as_rule())

    def working(self, barber_id: int, day: date) -> list[slots.Interval]:
        shop_rules = self.exceptions[(None, day)]
        rules = self.exceptions[(barber_id, day)] + shop_rules
        shop_opens = any(r.kind == slots.CUSTOM_HOURS for r in shop_rules)
        if self.rules.closed_on_public_holidays and is_polish_holiday(day) and not shop_opens:
            return []
        return slots.working_intervals(
            day, self.weekly[(barber_id, day.weekday())], rules, self.rules.timezone
        )


def day_bounds(day: date, rules: BookingRules) -> tuple[datetime, datetime]:
    return (
        slots.localize(day, time(0), rules.timezone),
        slots.localize(day + timedelta(days=1), time(0), rules.timezone),
    )


def available_slots(
    service: Service,
    days: list[date],
    barber: Barber | None = None,
    *,
    now: datetime | None = None,
    rules: BookingRules | None = None,
    busy_provider: BusyProvider | None = None,
) -> dict[date, list[Slot]]:
    """Free slots per day for a service, with one barber or "any barber" (``barber=None``).

    Days outside the bookable window get no slots. With "any barber" each slot lists every
    barber free at that time; ``bookings.services.free_barbers`` picks the least busy one.
    """
    rules = rules or BookingRules.from_settings()
    now = now or timezone.now()
    busy_provider = busy_provider or default_busy_provider()
    today = timezone.localtime(now, rules.timezone).date()
    first_ok, last_ok = slots.bookable_days(today, rules.max_days_ahead)
    result: dict[date, list[Slot]] = {day: [] for day in days}
    days = [d for d in days if first_ok <= d <= last_ok]
    links = offers(service, barber)
    if not days or not links:
        return result

    barber_ids = [link.barber_id for link in links]
    schedule = Schedule(barber_ids, min(days), max(days), rules)
    range_start = day_bounds(min(days), rules)[0] - rules.buffer
    range_end = day_bounds(max(days), rules)[1] + rules.buffer
    busy = busy_provider(barber_ids, range_start, range_end)
    earliest = now + rules.min_lead_time

    for day in days:
        by_start: dict[datetime, list[int]] = defaultdict(list)
        for link in links:
            starts = slots.free_slots(
                schedule.working(link.barber_id, day),
                busy.get(link.barber_id, []),
                timedelta(minutes=link.duration_min),
                step=rules.slot_step,
                buffer=rules.buffer,
                earliest=earliest,
                tz=rules.timezone,
            )
            for start in starts:
                by_start[start].append(link.barber_id)
        result[day] = [Slot(start, ids) for start, ids in sorted(by_start.items())]
    return result


def shop_opening_hours() -> list[tuple[int, list[tuple[time, time]]]]:
    """Regular weekly hours of the shop: the union of all active barbers' hours per weekday."""
    per_day: dict[int, list[tuple[time, time]]] = defaultdict(list)
    for row in WorkingHours.objects.filter(barber__is_active=True):
        per_day[row.weekday].append((row.start, row.end))
    result = []
    for weekday in range(7):
        merged: list[tuple[time, time]] = []
        for start, end in sorted(per_day.get(weekday, [])):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        result.append((weekday, merged))
    return result
