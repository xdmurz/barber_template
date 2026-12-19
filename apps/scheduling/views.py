"""Read-only availability API used by the booking page.

GET /api/slots?service=<id>&date=YYYY-MM-DD[&barber=<id>|any]
GET /api/days?service=<id>&start=YYYY-MM-DD[&days=1..31][&barber=<id>|any]

Responses carry no personal data and set no cookies.
"""

import re
from datetime import date, timedelta

from django.http import HttpRequest, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from apps.catalog.models import Barber, Service

from .rules import BookingRules
from .services import Unavailable, available_slots

MAX_RANGE_DAYS = 31
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class BadRequest(Exception):
    pass


def _error(message: str, status: int) -> JsonResponse:
    return JsonResponse({"error": message}, status=status)


def _int_param(request: HttpRequest, name: str) -> int:
    raw = request.GET.get(name, "")
    if not raw.isascii() or not raw.isdigit() or len(raw) > 9:
        raise BadRequest(f"'{name}' must be a positive integer")
    return int(raw)


def _date_param(request: HttpRequest, name: str) -> date:
    raw = request.GET.get(name, "")
    if not DATE_RE.fullmatch(raw):
        raise BadRequest(f"'{name}' must be a date in YYYY-MM-DD format")
    try:
        value = date.fromisoformat(raw)
    except ValueError:
        raise BadRequest(f"'{name}' must be a date in YYYY-MM-DD format") from None
    # Only dates near the bookable window make sense; this also keeps date arithmetic safe.
    today = timezone.localdate()
    rules = BookingRules.from_settings()
    if (
        not today - timedelta(days=MAX_RANGE_DAYS)
        <= value
        <= today + timedelta(days=rules.max_days_ahead + MAX_RANGE_DAYS)
    ):
        raise BadRequest(f"'{name}' is outside the bookable period")
    return value


def _lookup(request: HttpRequest) -> tuple[Service, Barber | None]:
    service = Service.objects.active().filter(pk=_int_param(request, "service")).first()
    if service is None:
        raise Unavailable("service")
    barber_raw = request.GET.get("barber", "any")
    if barber_raw == "any":
        return service, None
    barber = Barber.objects.active().filter(pk=_int_param(request, "barber")).first()
    if barber is None:
        raise Unavailable("barber")
    return service, barber


def _handle(view):
    def wrapper(request: HttpRequest) -> JsonResponse:
        try:
            return view(request)
        except BadRequest as exc:
            return _error(str(exc), 400)
        except Unavailable as exc:
            return _error(f"{exc} not available", 404)

    wrapper.__name__ = view.__name__
    wrapper.__doc__ = view.__doc__
    return never_cache(require_GET(wrapper))


@_handle
def slots_view(request: HttpRequest) -> JsonResponse:
    """Free start times on one date."""
    day = _date_param(request, "date")  # validate input before looking anything up
    service, barber = _lookup(request)
    rules = BookingRules.from_settings()
    found = available_slots(service, [day], barber, rules=rules)[day]
    return JsonResponse(
        {
            "date": day.isoformat(),
            "timezone": str(rules.timezone),
            "service": service.pk,
            "barber": barber.pk if barber else "any",
            "slots": [
                {
                    "start": timezone.localtime(slot.start, rules.timezone).isoformat(),
                    "time": timezone.localtime(slot.start, rules.timezone).strftime("%H:%M"),
                    "barbers": slot.barber_ids,
                }
                for slot in found
            ],
        }
    )


@_handle
def days_view(request: HttpRequest) -> JsonResponse:
    """Which dates in a range have at least one free slot (for a calendar)."""
    start = _date_param(request, "start")
    count = _int_param(request, "days") if "days" in request.GET else 7
    if not 1 <= count <= MAX_RANGE_DAYS:
        raise BadRequest(f"'days' must be between 1 and {MAX_RANGE_DAYS}")
    service, barber = _lookup(request)
    days = [start + timedelta(days=i) for i in range(count)]
    found = available_slots(service, days, barber)
    return JsonResponse(
        {
            "service": service.pk,
            "barber": barber.pk if barber else "any",
            "days": [{"date": d.isoformat(), "available": bool(found[d])} for d in days],
        }
    )
