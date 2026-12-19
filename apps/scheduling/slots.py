"""Slot calculation: pure functions, no database, no Django.

All arithmetic is done on timezone-aware datetimes in UTC ("intervals" are half-open
``[start, end)`` pairs). Wall-clock times (working hours, slot alignment) are interpreted
in the shop's timezone, so days when the clocks change are handled correctly:

* spring forward: a working day of 01:00–05:00 is three hours long and has no 02:xx slots;
* fall back: the same working day is five hours long and the 02:xx hour exists twice.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

Interval = tuple[datetime, datetime]


@dataclass(frozen=True)
class DayRule:
    """A schedule exception for one date. ``start``/``end`` are None for a day off."""

    kind: str  # "day_off" | "custom_hours" | "break"
    start: time | None = None
    end: time | None = None
    shop_wide: bool = False


DAY_OFF = "day_off"
CUSTOM_HOURS = "custom_hours"
BREAK = "break"


def localize(day: date, at: time, tz: ZoneInfo) -> datetime:
    """Wall-clock time on a date → aware UTC datetime.

    A time that does not exist (skipped by spring forward) moves forward by the gap;
    an ambiguous time (repeated by fall back) means its first occurrence.
    """
    naive = datetime.combine(day, at)
    return naive.replace(tzinfo=tz, fold=0).astimezone(UTC)


def localize_end(day: date, at: time, tz: ZoneInfo) -> datetime:
    """Like localize(), but an end time skipped by spring forward is clamped back to the
    moment the clocks jumped, so working hours never run past their intended end."""
    naive = datetime.combine(day, at)
    later = naive.replace(tzinfo=tz, fold=0).astimezone(UTC)
    if later.astimezone(tz).replace(tzinfo=None) == naive:
        return later  # the time exists
    earlier = naive.replace(tzinfo=tz, fold=1).astimezone(UTC)
    target = later.astimezone(tz).utcoffset()
    low, high = earlier, later  # find the first instant with the new offset
    while high - low > timedelta(seconds=1):
        mid = low + (high - low) / 2
        if mid.astimezone(tz).utcoffset() == target:
            high = mid
        else:
            low = mid
    return high.replace(microsecond=0)


def merge(intervals: Iterable[Interval]) -> list[Interval]:
    """Sort and join overlapping or touching intervals; drop empty ones."""
    result: list[Interval] = []
    for start, end in sorted(i for i in intervals if i[1] > i[0]):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def subtract(intervals: Iterable[Interval], cuts: Iterable[Interval]) -> list[Interval]:
    result = merge(intervals)
    for cut_start, cut_end in merge(cuts):
        pieces: list[Interval] = []
        for start, end in result:
            if cut_end <= start or cut_start >= end:
                pieces.append((start, end))
                continue
            if start < cut_start:
                pieces.append((start, cut_start))
            if cut_end < end:
                pieces.append((cut_end, end))
        result = pieces
    return result


def intersect(a: Iterable[Interval], b: Iterable[Interval]) -> list[Interval]:
    b_merged = merge(b)
    result = []
    for a_start, a_end in merge(a):
        for b_start, b_end in b_merged:
            start, end = max(a_start, b_start), min(a_end, b_end)
            if start < end:
                result.append((start, end))
    return merge(result)


def working_intervals(
    day: date,
    weekly: Sequence[tuple[time, time]],
    rules: Sequence[DayRule],
    tz: ZoneInfo,
) -> list[Interval]:
    """When a barber works on ``day``.

    * a day off (the barber's or the whole shop's) means no work at all;
    * the barber's custom hours replace their weekly hours for that date;
    * the shop's custom hours limit everyone's hours (e.g. a short Christmas Eve);
    * breaks (the barber's or the shop's) are cut out.
    """
    if any(r.kind == DAY_OFF for r in rules):
        return []

    def to_intervals(pairs: Iterable[tuple[time, time]]) -> list[Interval]:
        return [(localize(day, s, tz), localize_end(day, e, tz)) for s, e in pairs]

    own_custom = [(r.start, r.end) for r in rules if r.kind == CUSTOM_HOURS and not r.shop_wide]
    shop_custom = [(r.start, r.end) for r in rules if r.kind == CUSTOM_HOURS and r.shop_wide]
    breaks = [(r.start, r.end) for r in rules if r.kind == BREAK]

    hours = to_intervals(own_custom) if own_custom else to_intervals(weekly)
    if shop_custom:
        hours = intersect(hours, to_intervals(shop_custom))
    return subtract(hours, to_intervals(breaks))


def _align_up(moment: datetime, step: timedelta, tz: ZoneInfo) -> datetime:
    """The first time at or after ``moment`` that falls on the local-clock step grid."""
    local = moment.astimezone(tz)
    step_s = int(step.total_seconds())
    seconds = local.hour * 3600 + local.minute * 60 + local.second
    remainder = seconds % step_s
    if remainder == 0 and local.microsecond == 0:
        return moment
    return moment + timedelta(seconds=step_s - remainder, microseconds=-local.microsecond)


def free_slots(
    working: Sequence[Interval],
    busy: Iterable[Interval],
    duration: timedelta,
    *,
    step: timedelta,
    buffer: timedelta,
    earliest: datetime,
    tz: ZoneInfo,
) -> list[datetime]:
    """Start times (UTC) where a service of ``duration`` fits.

    ``busy`` intervals are widened by ``buffer`` on both sides, so consecutive bookings
    are always at least ``buffer`` apart. Slots start on the local ``step`` grid and not
    before ``earliest``.
    """
    if duration <= timedelta(0) or step <= timedelta(0):
        raise ValueError("duration and step must be positive")
    blocked = [(start - buffer, end + buffer) for start, end in busy]
    slots = []
    for start, end in subtract(working, blocked):
        moment = _align_up(max(start, earliest), step, tz)
        while moment + duration <= end:
            slots.append(moment)
            moment = _align_up(moment + step, step, tz)
    return slots


def bookable_days(today: date, max_days_ahead: int) -> tuple[date, date]:
    """First and last date a client may book (inclusive)."""
    return today, today + timedelta(days=max_days_ahead)
