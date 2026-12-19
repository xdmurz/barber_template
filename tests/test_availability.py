"""Availability from the database, and the /api/slots and /api/days endpoints."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Barber, BarberService, Service
from apps.scheduling import services
from apps.scheduling.models import ScheduleException, WorkingHours
from apps.scheduling.rules import BookingRules

pytestmark = pytest.mark.django_db

MONDAY = date(2027, 1, 11)
NOW = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)  # Sunday 13:00 in Warsaw


@pytest.fixture
def shop(settings):
    settings.BOOKING_SLOT_STEP_MIN = 30
    settings.BOOKING_MIN_LEAD_TIME_MIN = 60
    settings.BOOKING_MAX_DAYS_AHEAD = 30
    settings.BOOKING_BUFFER_MIN = 0
    cut = Service.objects.create(name_pl="Strzyżenie", duration_min=60, price_pln=Decimal(90))
    beard = Service.objects.create(name_pl="Broda", duration_min=30, price_pln=Decimal(50))
    anna = Barber.objects.create(display_name="Anna")
    piotr = Barber.objects.create(display_name="Piotr")
    BarberService.objects.create(barber=anna, service=cut)
    BarberService.objects.create(barber=piotr, service=cut, duration_min_override=90)
    BarberService.objects.create(barber=piotr, service=beard)
    WorkingHours.objects.create(barber=anna, weekday=0, start=time(9), end=time(12))
    WorkingHours.objects.create(barber=piotr, weekday=0, start=time(10), end=time(13))
    return {"cut": cut, "beard": beard, "anna": anna, "piotr": piotr}


def times(found, day=MONDAY):
    return [(s.start.astimezone(BookingRules.from_settings().timezone).strftime("%H:%M"),
             s.barber_ids) for s in found[day]]  # fmt: skip


def test_one_barber(shop):
    found = services.available_slots(shop["cut"], [MONDAY], shop["anna"], now=NOW)
    a = shop["anna"].pk
    assert times(found) == [("09:00", [a]), ("09:30", [a]), ("10:00", [a]), ("10:30", [a]),
                            ("11:00", [a])]  # fmt: skip


def test_any_barber_merges_and_uses_own_duration(shop):
    found = services.available_slots(shop["cut"], [MONDAY], None, now=NOW)
    a, p = shop["anna"].pk, shop["piotr"].pk
    # Piotr does the cut in 90 minutes, so his last start is 11:30.
    assert times(found) == [
        ("09:00", [a]), ("09:30", [a]), ("10:00", [a, p]), ("10:30", [a, p]),
        ("11:00", [a, p]), ("11:30", [p]),
    ]  # fmt: skip


def test_barber_not_offering_service_is_unavailable(shop):
    with pytest.raises(services.Unavailable):
        services.available_slots(shop["beard"], [MONDAY], shop["anna"], now=NOW)


def test_inactive_service_or_barber(shop):
    shop["cut"].is_active = False
    shop["cut"].save()
    with pytest.raises(services.Unavailable):
        services.available_slots(shop["cut"], [MONDAY], None, now=NOW)
    shop["cut"].is_active = True
    shop["cut"].save()
    shop["piotr"].is_active = False
    shop["piotr"].save()
    found = services.available_slots(shop["cut"], [MONDAY], None, now=NOW)
    assert all(s.barber_ids == [shop["anna"].pk] for s in found[MONDAY])


def test_exceptions_from_database(shop):
    ScheduleException.objects.create(barber=shop["anna"], date=MONDAY, kind="day_off")
    ScheduleException.objects.create(
        barber=None, date=MONDAY, kind="break", start=time(11), end=time(11, 30)
    )
    found = services.available_slots(shop["cut"], [MONDAY], None, now=NOW)
    p = shop["piotr"].pk
    # Piotr's cut takes 90 min: 10:00–11:00 is too short, 11:30–13:00 fits exactly once.
    assert times(found) == [("11:30", [p])]


def test_shop_day_off_closes_everyone(shop):
    ScheduleException.objects.create(barber=None, date=MONDAY, kind="day_off", note="Święto")
    assert services.available_slots(shop["cut"], [MONDAY], None, now=NOW)[MONDAY] == []


def test_lead_time_and_bookable_window(shop):
    morning = datetime(2027, 1, 11, 8, 15, tzinfo=UTC)  # 09:15 local on that Monday
    found = services.available_slots(shop["cut"], [MONDAY], shop["anna"], now=morning)
    assert times(found)[0][0] == "10:30"  # 09:15 + 60 min lead, aligned up
    past = services.available_slots(shop["cut"], [MONDAY - timedelta(days=7)], None, now=NOW)
    assert past[MONDAY - timedelta(days=7)] == []
    far = MONDAY + timedelta(days=35)
    assert services.available_slots(shop["cut"], [far], None, now=NOW)[far] == []


def test_busy_provider_is_used(shop):
    anna = shop["anna"].pk

    def busy(ids, start, end):
        assert anna in ids
        assert start <= datetime(2027, 1, 11, 8, tzinfo=UTC) < end
        return {
            anna: [(datetime(2027, 1, 11, 8, tzinfo=UTC), datetime(2027, 1, 11, 9, tzinfo=UTC))]
        }

    found = services.available_slots(
        shop["cut"], [MONDAY], shop["anna"], now=NOW, busy_provider=busy
    )
    assert [t for t, _ in times(found)] == ["10:00", "10:30", "11:00"]


def test_schedule_loads_in_constant_queries(shop, django_assert_max_num_queries):
    days = [MONDAY + timedelta(days=i) for i in range(14)]
    with django_assert_max_num_queries(4):  # links, weekly hours, exceptions (+ service check)
        services.available_slots(shop["cut"], days, None, now=NOW)


def test_shop_opening_hours_union(shop):
    hours = dict(services.shop_opening_hours())
    assert hours[0] == [(time(9), time(13))]
    assert hours[1] == []


# ---------- model validation and constraints ----------


def test_working_hours_overlap_rejected(shop):
    row = WorkingHours(barber=shop["anna"], weekday=0, start=time(11), end=time(14))
    with pytest.raises(ValidationError):
        row.full_clean()
    WorkingHours(barber=shop["anna"], weekday=0, start=time(12), end=time(14)).full_clean()


def test_working_hours_end_after_start_in_db(shop):
    with transaction.atomic(), pytest.raises(IntegrityError):
        WorkingHours.objects.create(barber=shop["anna"], weekday=1, start=time(12), end=time(9))


@pytest.mark.parametrize(
    ("kind", "start", "end"),
    [("day_off", time(9), time(10)), ("break", None, None), ("custom_hours", time(10), time(9))],
)
def test_exception_times_must_match_kind(shop, kind, start, end):
    exc = ScheduleException(barber=shop["anna"], date=MONDAY, kind=kind, start=start, end=end)
    with pytest.raises(ValidationError):
        exc.full_clean()
    with transaction.atomic(), pytest.raises(IntegrityError):
        exc.save()


@pytest.mark.parametrize(
    ("name", "value"),
    [("BOOKING_SLOT_STEP_MIN", 0), ("BOOKING_SLOT_STEP_MIN", 7), ("BOOKING_BUFFER_MIN", -5)],
)
def test_invalid_rules_rejected(settings, name, value):
    setattr(settings, name, value)
    with pytest.raises(ImproperlyConfigured):
        BookingRules.from_settings()


# ---------- API ----------


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr(services.timezone, "now", lambda: NOW)


def test_api_slots(client, shop, frozen_now):
    response = client.get(
        "/api/slots", {"service": shop["cut"].pk, "date": "2027-01-11", "barber": shop["anna"].pk}
    )
    assert response.status_code == 200
    assert "no-cache" in response["Cache-Control"]
    assert not response.cookies
    data = response.json()
    assert data["timezone"] == "Europe/Warsaw"
    assert data["slots"][0] == {
        "start": "2027-01-11T09:00:00+01:00",
        "time": "09:00",
        "barbers": [shop["anna"].pk],
    }


def test_api_slots_any_barber_default(client, shop, frozen_now):
    data = client.get("/api/slots", {"service": shop["cut"].pk, "date": "2027-01-11"}).json()
    assert data["barber"] == "any"
    assert [s["time"] for s in data["slots"]][-1] == "11:30"


@pytest.mark.parametrize(
    "params",
    [
        {"date": "2027-01-11"},
        {"service": "abc", "date": "2027-01-11"},
        {"service": "-1", "date": "2027-01-11"},
        {"service": "1" * 30, "date": "2027-01-11"},
        {"service": "1", "date": "11.01.2027"},
        {"service": "1", "date": "2027-02-30"},
        {"service": "1", "date": "2027-01-11", "barber": "x"},
        {"service": "1", "date": "2027-W02-1"},  # ISO week date: not YYYY-MM-DD
        {"service": "1", "date": "9999-12-31"},  # far outside the bookable period
        {"service": "1", "date": "0001-01-01"},
    ],
)
def test_api_slots_bad_request(client, shop, params):
    if params.get("service") == "1":
        params["service"] = str(shop["cut"].pk)
    response = client.get("/api/slots", params)
    assert response.status_code == 400
    assert "error" in response.json()


def test_api_slots_not_found(client, shop):
    params = {"service": shop["beard"].pk, "date": "2027-01-11", "barber": shop["anna"].pk}
    assert client.get("/api/slots", params).status_code == 404
    params = {"service": 999999, "date": "2027-01-11"}
    assert client.get("/api/slots", params).status_code == 404


def test_api_rejects_post(client, shop):
    from django.test import Client

    assert client.post("/api/slots").status_code == 405  # require_GET
    # A real browser request without a CSRF token is stopped even earlier.
    assert Client(enforce_csrf_checks=True).post("/api/slots").status_code == 403


def test_api_validates_input_before_lookup(client, shop):
    assert client.get("/api/slots", {"service": 999999, "date": "bad"}).status_code == 400


def test_api_days(client, shop, frozen_now):
    response = client.get(
        "/api/days", {"service": shop["cut"].pk, "start": "2027-01-10", "days": 9}
    )
    assert response.status_code == 200
    days = {d["date"]: d["available"] for d in response.json()["days"]}
    assert len(days) == 9
    assert days["2027-01-11"] is True and days["2027-01-18"] is True
    assert days["2027-01-12"] is False  # nobody works on Tuesdays here


@pytest.mark.parametrize("start", ["9999-12-31", "9999-12-30", "0001-01-01", "2026-W52-1"])
def test_api_days_rejects_unsafe_start(client, shop, frozen_now, start):
    params = {"service": shop["cut"].pk, "start": start, "days": 31}
    assert client.get("/api/days", params).status_code == 400


def test_today_follows_local_midnight(shop, settings):
    settings.BOOKING_MAX_DAYS_AHEAD = 1
    settings.BOOKING_MIN_LEAD_TIME_MIN = 0
    late = datetime(2027, 1, 10, 23, 30, tzinfo=UTC)  # 00:30 on Monday 11th in Warsaw
    days = [MONDAY - timedelta(days=1), MONDAY, MONDAY + timedelta(days=1)]
    found = services.available_slots(shop["cut"], days, None, now=late)
    assert found[days[0]] == []  # yesterday, locally
    assert found[MONDAY]
    found_far = services.available_slots(shop["cut"], [MONDAY + timedelta(days=7)], None, now=late)
    assert found_far[MONDAY + timedelta(days=7)] == []  # beyond max days ahead


def test_dst_through_services_and_api(client, shop, settings, monkeypatch):
    spring = date(2027, 3, 28)  # a Sunday
    WorkingHours.objects.create(barber=shop["anna"], weekday=6, start=time(1), end=time(5))
    now = datetime(2027, 3, 20, tzinfo=UTC)
    monkeypatch.setattr(services.timezone, "now", lambda: now)
    settings.BOOKING_CLOSED_ON_PUBLIC_HOLIDAYS = False
    params = {"service": shop["cut"].pk, "date": "2027-03-28", "barber": shop["anna"].pk}
    data = client.get("/api/slots", params).json()
    # 01:30 CET + 60 min ends at 03:30 CEST: the clock jump is not "lost" time
    assert [s["time"] for s in data["slots"]] == ["01:00", "01:30", "03:00", "03:30", "04:00"]
    assert data["slots"][0]["start"] == "2027-03-28T01:00:00+01:00"
    assert data["slots"][2]["start"] == "2027-03-28T03:00:00+02:00"
    assert spring.weekday() == 6


@pytest.mark.parametrize(
    ("name", "value"),
    [("BOOKING_MAX_DAYS_AHEAD", 366), ("BOOKING_BUFFER_MIN", 60 * 24 * 31)],
)
def test_rules_upper_bounds(settings, name, value):
    setattr(settings, name, value)
    with pytest.raises(ImproperlyConfigured):
        BookingRules.from_settings()


@pytest.mark.parametrize("count", ["0", "32", "x"])
def test_api_days_range_limits(client, shop, count):
    params = {"service": shop["cut"].pk, "start": "2027-01-10", "days": count}
    assert client.get("/api/days", params).status_code == 400
