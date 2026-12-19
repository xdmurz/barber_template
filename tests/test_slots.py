"""Pure slot calculation: intervals, exceptions, alignment, buffers, DST."""

from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest

from apps.scheduling import slots
from apps.scheduling.slots import BREAK, CUSTOM_HOURS, DAY_OFF, DayRule

WAW = ZoneInfo("Europe/Warsaw")
MONDAY = date(2027, 1, 11)  # winter: UTC+1
SPRING_FORWARD = date(2027, 3, 28)  # 02:00 → 03:00
FALL_BACK = date(2027, 10, 31)  # 03:00 → 02:00
MIN = timedelta(minutes=1)


def at(day: date, hh_mm: str) -> datetime:
    return slots.localize(day, time.fromisoformat(hh_mm), WAW)


def local_times(starts: list[datetime]) -> list[str]:
    return [s.astimezone(WAW).strftime("%H:%M") for s in starts]


def find(working, busy=(), duration=30, step=30, buffer=0, earliest=None):
    return slots.free_slots(
        working,
        list(busy),
        timedelta(minutes=duration),
        step=timedelta(minutes=step),
        buffer=timedelta(minutes=buffer),
        earliest=earliest or datetime(2000, 1, 1, tzinfo=UTC),
        tz=WAW,
    )


# ---------- interval helpers ----------


def test_localize_is_utc_and_respects_offset():
    assert at(MONDAY, "09:00") == datetime(2027, 1, 11, 8, 0, tzinfo=UTC)
    assert at(date(2027, 7, 5), "09:00") == datetime(2027, 7, 5, 7, 0, tzinfo=UTC)


def test_localize_nonexistent_time_moves_forward():
    # 02:30 does not exist on spring-forward day; it maps to 03:30 local (01:30 UTC).
    assert at(SPRING_FORWARD, "02:30") == datetime(2027, 3, 28, 1, 30, tzinfo=UTC)


def test_localize_ambiguous_time_is_first_occurrence():
    # 02:30 happens twice on fall-back day; the first one is still summer time (UTC+2).
    assert at(FALL_BACK, "02:30") == datetime(2027, 10, 31, 0, 30, tzinfo=UTC)


def test_merge_joins_overlapping_and_touching():
    a, b, c, d = (at(MONDAY, t) for t in ("09:00", "10:00", "11:00", "12:00"))
    assert slots.merge([(c, d), (a, b), (b, c)]) == [(a, d)]
    assert slots.merge([(a, a)]) == []


def test_subtract_and_intersect():
    a, b, c, d = (at(MONDAY, t) for t in ("09:00", "10:00", "11:00", "12:00"))
    assert slots.subtract([(a, d)], [(b, c)]) == [(a, b), (c, d)]
    assert slots.subtract([(a, b)], [(a, d)]) == []
    assert slots.subtract([(a, d)], []) == [(a, d)]
    assert slots.intersect([(a, c)], [(b, d)]) == [(b, c)]
    assert slots.intersect([(a, b)], [(c, d)]) == []


# ---------- working intervals ----------

WEEKLY = [(time(9), time(17))]


def test_weekly_hours_without_exceptions():
    assert slots.working_intervals(MONDAY, WEEKLY, [], WAW) == [
        (at(MONDAY, "09:00"), at(MONDAY, "17:00"))
    ]


def test_no_weekly_hours_means_no_work():
    assert slots.working_intervals(MONDAY, [], [], WAW) == []


@pytest.mark.parametrize("shop_wide", [False, True])
def test_day_off_removes_the_day(shop_wide):
    rules = [DayRule(DAY_OFF, shop_wide=shop_wide)]
    assert slots.working_intervals(MONDAY, WEEKLY, rules, WAW) == []


def test_own_custom_hours_replace_weekly_hours():
    rules = [DayRule(CUSTOM_HOURS, time(12), time(20))]
    assert slots.working_intervals(MONDAY, WEEKLY, rules, WAW) == [
        (at(MONDAY, "12:00"), at(MONDAY, "20:00"))
    ]


def test_custom_hours_on_a_normally_free_day():
    rules = [DayRule(CUSTOM_HOURS, time(10), time(14))]
    assert slots.working_intervals(MONDAY, [], rules, WAW) == [
        (at(MONDAY, "10:00"), at(MONDAY, "14:00"))
    ]


def test_shop_custom_hours_limit_everyone():
    rules = [DayRule(CUSTOM_HOURS, time(8), time(13), shop_wide=True)]
    assert slots.working_intervals(MONDAY, WEEKLY, rules, WAW) == [
        (at(MONDAY, "09:00"), at(MONDAY, "13:00"))
    ]


def test_breaks_from_barber_and_shop_are_cut_out():
    rules = [
        DayRule(BREAK, time(12), time(13)),
        DayRule(BREAK, time(15), time(15, 30), shop_wide=True),
    ]
    assert slots.working_intervals(MONDAY, WEEKLY, rules, WAW) == [
        (at(MONDAY, "09:00"), at(MONDAY, "12:00")),
        (at(MONDAY, "13:00"), at(MONDAY, "15:00")),
        (at(MONDAY, "15:30"), at(MONDAY, "17:00")),
    ]


def test_split_shift():
    weekly = [(time(14, 30), time(19)), (time(10), time(14))]
    assert slots.working_intervals(MONDAY, weekly, [], WAW) == [
        (at(MONDAY, "10:00"), at(MONDAY, "14:00")),
        (at(MONDAY, "14:30"), at(MONDAY, "19:00")),
    ]


# ---------- free slots ----------


def test_slots_on_step_grid_and_service_must_fit():
    working = [(at(MONDAY, "09:00"), at(MONDAY, "11:00"))]
    assert local_times(find(working, duration=45, step=15)) == [
        "09:00", "09:15", "09:30", "09:45", "10:00", "10:15",
    ]  # fmt: skip


def test_service_longer_than_working_time_has_no_slots():
    working = [(at(MONDAY, "09:00"), at(MONDAY, "09:30"))]
    assert find(working, duration=45) == []


def test_busy_time_is_skipped_and_next_slot_aligns_to_grid():
    working = [(at(MONDAY, "09:00"), at(MONDAY, "12:00"))]
    busy = [(at(MONDAY, "09:20"), at(MONDAY, "10:10"))]
    assert local_times(find(working, busy, duration=30, step=15)) == [
        "10:15", "10:30", "10:45", "11:00", "11:15", "11:30",
    ]  # fmt: skip


def test_buffer_keeps_distance_from_bookings():
    working = [(at(MONDAY, "09:00"), at(MONDAY, "12:00"))]
    busy = [(at(MONDAY, "10:00"), at(MONDAY, "10:30"))]
    result = local_times(find(working, busy, duration=30, step=15, buffer=15))
    assert "09:15" in result and "09:30" not in result  # 09:30+30 would touch the buffer
    assert "10:30" not in result and "10:45" in result


def test_earliest_cuts_off_and_aligns():
    working = [(at(MONDAY, "09:00"), at(MONDAY, "11:00"))]
    earliest = at(MONDAY, "09:07") + timedelta(seconds=30)
    assert local_times(find(working, earliest=earliest, step=15))[0] == "09:15"


def test_earliest_exactly_on_grid_is_allowed():
    working = [(at(MONDAY, "09:00"), at(MONDAY, "10:00"))]
    assert local_times(find(working, earliest=at(MONDAY, "09:30"))) == ["09:30"]


def test_invalid_duration_or_step():
    working = [(at(MONDAY, "09:00"), at(MONDAY, "10:00"))]
    with pytest.raises(ValueError):
        find(working, duration=0)
    with pytest.raises(ValueError):
        find(working, step=0)


# ---------- daylight saving time ----------


def test_spring_forward_day_has_no_missing_hour():
    working = slots.working_intervals(SPRING_FORWARD, [(time(1), time(5))], [], WAW)
    (start, end), = working  # fmt: skip
    assert end - start == timedelta(hours=3)
    result = find(working, duration=30, step=30)
    assert local_times(result) == ["01:00", "01:30", "03:00", "03:30", "04:00", "04:30"]
    assert all(b - a == timedelta(minutes=30) for a, b in pairwise(result))


def test_fall_back_day_has_the_repeated_hour():
    working = slots.working_intervals(FALL_BACK, [(time(1), time(5))], [], WAW)
    (start, end), = working  # fmt: skip
    assert end - start == timedelta(hours=5)
    result = find(working, duration=60, step=30)
    assert local_times(result) == [
        "01:00", "01:30", "02:00", "02:30", "02:00", "02:30", "03:00", "03:30", "04:00",
    ]  # fmt: skip
    assert len(set(result)) == len(result)  # distinct instants despite equal wall times


def test_normal_hours_on_dst_days_are_unchanged():
    for day in (SPRING_FORWARD, FALL_BACK):
        working = slots.working_intervals(day, WEEKLY, [], WAW)
        assert local_times(find(working, duration=60, step=60)) == [
            f"{h:02d}:00" for h in range(9, 17)
        ]


def test_nonexistent_end_time_is_clamped_to_the_jump():
    working = slots.working_intervals(SPRING_FORWARD, [(time(0), time(2, 30))], [], WAW)
    assert working == [(at(SPRING_FORWARD, "00:00"), datetime(2027, 3, 28, 1, 0, tzinfo=UTC))]
    assert local_times(find(working, duration=30, step=30))[-1] == "01:30"


def test_localize_end_existing_time_unchanged():
    assert slots.localize_end(MONDAY, time(17), WAW) == at(MONDAY, "17:00")


def test_bookable_days():
    assert slots.bookable_days(MONDAY, 30) == (MONDAY, MONDAY + timedelta(days=30))
