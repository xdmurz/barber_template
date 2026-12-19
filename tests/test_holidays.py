from datetime import UTC, date, datetime, time
from decimal import Decimal

import pytest

from apps.catalog.models import Barber, BarberService, Service
from apps.scheduling import services
from apps.scheduling.holidays import easter_sunday, is_polish_holiday, polish_holidays
from apps.scheduling.models import ScheduleException, WorkingHours


@pytest.mark.parametrize(
    ("year", "easter"),
    [(2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)), (2026, date(2026, 4, 5)),
     (2027, date(2027, 3, 28)), (2038, date(2038, 4, 25)), (2285, date(2285, 3, 22))],
)  # fmt: skip
def test_easter(year, easter):
    assert easter_sunday(year) == easter


def test_polish_holidays_2027():
    days = polish_holidays(2027)
    assert len(days) == 14
    for d in (date(2027, 3, 29), date(2027, 5, 16), date(2027, 5, 27), date(2027, 12, 24)):
        assert d in days  # Easter Monday, Pentecost, Corpus Christi, Wigilia
    assert not is_polish_holiday(date(2027, 3, 30))


def test_christmas_eve_only_from_2025():
    assert not is_polish_holiday(date(2024, 12, 24))
    assert is_polish_holiday(date(2025, 12, 24))


@pytest.fixture
def every_day_shop(db, settings):
    settings.BOOKING_SLOT_STEP_MIN = 60
    settings.BOOKING_MIN_LEAD_TIME_MIN = 0
    settings.BOOKING_MAX_DAYS_AHEAD = 60
    service = Service.objects.create(name_pl="Cięcie", duration_min=60, price_pln=Decimal(50))
    barber = Barber.objects.create(display_name="Kuba")
    BarberService.objects.create(barber=barber, service=service)
    for weekday in range(7):
        WorkingHours.objects.create(barber=barber, weekday=weekday, start=time(9), end=time(12))
    return service


NOW = datetime(2027, 12, 1, tzinfo=UTC)
XMAS = date(2027, 12, 25)


def test_shop_closed_on_holiday(every_day_shop):
    assert services.available_slots(every_day_shop, [XMAS], now=NOW)[XMAS] == []
    normal = date(2027, 12, 27)
    assert services.available_slots(every_day_shop, [normal], now=NOW)[normal]


def test_shop_can_open_on_holiday_with_own_hours(every_day_shop):
    ScheduleException.objects.create(date=XMAS, kind="custom_hours", start=time(10), end=time(12))
    found = services.available_slots(every_day_shop, [XMAS], now=NOW)[XMAS]
    assert len(found) == 2  # 10:00 and 11:00: barber 9–12 limited to shop 10–12


def test_holiday_closing_can_be_turned_off(every_day_shop, settings):
    settings.BOOKING_CLOSED_ON_PUBLIC_HOLIDAYS = False
    assert len(services.available_slots(every_day_shop, [XMAS], now=NOW)[XMAS]) == 3
