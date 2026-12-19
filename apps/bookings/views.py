"""Booking pages. They work without JavaScript: every step is a plain link or form.

The choice so far travels in the query string (service, barber, date, at), so no session
or cookie is needed until the contact form, whose CSRF cookie is strictly necessary.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from apps.catalog.models import Barber, BarberService, Service
from apps.core.phone import mask_phone
from apps.scheduling import slots
from apps.scheduling.rules import BookingRules
from apps.scheduling.services import available_slots
from apps.verification import codes

from . import notify, services
from .forms import CodeForm, ContactForm
from .models import Booking

DAYS_PER_PAGE = 14


def _private(response: HttpResponse) -> HttpResponse:
    """Booking pages are personal: keep them out of search engines.

    The site-wide ``Referrer-Policy: same-origin`` already keeps the manage-link token from
    other sites. ``no-referrer`` must not be used here: browsers then send ``Origin: null``
    with the form and Django's CSRF check rejects it.
    """
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _int(raw: str | None) -> int | None:
    if raw and raw.isascii() and raw.isdigit() and len(raw) <= 9:
        return int(raw)
    return None


def _date(raw: str | None) -> date | None:
    if not raw or len(raw) != 10 or not raw.isascii():
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


@dataclass
class Selection:
    """What the client has chosen so far, parsed and checked from the query string."""

    service: Service | None = None
    barber: Barber | None = None
    barber_param: str = ""  # "any", a barber id, or "" (not chosen yet)
    day: date | None = None
    at: datetime | None = None  # UTC
    price_link: BarberService | None = None
    params: dict = field(default_factory=dict)

    def url(self, **override) -> str:
        params = {**self.params, **override}
        query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
        return reverse("bookings:start") + (f"?{query}" if query else "")


def bookable_services():
    return (
        Service.objects.active()
        .filter(barberservice__barber__is_active=True)
        .distinct()
        .order_by("sort", "id")
    )


def parse_selection(request: HttpRequest, rules: BookingRules) -> Selection:
    sel = Selection()
    data = request.GET
    service_id = _int(data.get("service"))
    sel.service = bookable_services().filter(pk=service_id).first() if service_id else None
    if not sel.service:
        return sel
    sel.params["service"] = sel.service.pk
    raw_barber = data.get("barber", "")
    if raw_barber == "any":
        sel.barber_param = "any"
    elif (barber_id := _int(raw_barber)) is not None:
        sel.barber = (
            Barber.objects.active().filter(pk=barber_id, barberservice__service=sel.service).first()
        )
        if sel.barber:
            sel.barber_param = str(sel.barber.pk)
            sel.price_link = BarberService.objects.select_related("service").get(
                barber=sel.barber, service=sel.service
            )
    if not sel.barber_param:
        return sel
    sel.params["barber"] = sel.barber_param
    today = timezone.localdate(timezone=rules.timezone)
    first_ok, last_ok = slots.bookable_days(today, rules.max_days_ahead)
    day = _date(data.get("date"))
    if day is None or not first_ok <= day <= last_ok:
        return sel
    sel.day = day
    sel.params["date"] = day.isoformat()
    raw_at = data.get("at", "")
    try:
        at = datetime.fromisoformat(raw_at) if 0 < len(raw_at) <= 40 else None
    except ValueError:
        at = None
    if at and at.tzinfo and timezone.localtime(at, rules.timezone).date() == day:
        sel.at = at.astimezone(UTC)
        sel.params["at"] = timezone.localtime(at, rules.timezone).isoformat()
    return sel


def _summary(sel: Selection, rules: BookingRules) -> list[dict]:
    """The "your booking" card, each line with a link to change it."""
    rows = []
    if sel.service:
        rows.append({"key": "service", "value": sel.service.name, "change": sel.url(
            service=None, barber=None, date=None, at=None)})  # fmt: skip
    if sel.barber_param:
        rows.append({"key": "barber", "value": sel.barber.display_name if sel.barber else None,
                     "change": sel.url(barber=None, date=None, at=None)})  # fmt: skip
    if sel.day:
        rows.append({"key": "date", "value": sel.day, "change": sel.url(date=None, at=None)})
    if sel.at:
        rows.append({"key": "time", "value": timezone.localtime(sel.at, rules.timezone),
                     "change": sel.url(at=None)})  # fmt: skip
    return rows


def _render(request, context: dict, status: int = 200) -> HttpResponse:
    return _private(render(request, "booking/book.html", context, status=status))


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def book(request: HttpRequest) -> HttpResponse:
    rules = BookingRules.from_settings()
    sel = parse_selection(request, rules)
    context = {
        "sel": sel,
        "summary": _summary(sel, rules),
        "steps": STEPS,
        "hold_min": settings.BOOKING_HOLD_MIN,
    }

    if not sel.service:
        context.update(
            step="service",
            services=[{"service": s, "url": sel.url(service=s.pk)} for s in bookable_services()],
        )
        return _render(request, context)

    if not sel.barber_param:
        links = (
            BarberService.objects.filter(service=sel.service, barber__is_active=True)
            .select_related("barber", "service")
            .order_by("barber__sort", "barber_id")
        )
        context.update(
            step="barber",
            choices=[{"link": link, "url": sel.url(barber=link.barber_id)} for link in links],
            any_url=sel.url(barber="any"),
        )
        return _render(request, context)

    if not sel.day:
        return _days_step(request, sel, rules, context)

    if not sel.at:
        return _times_step(request, sel, rules, context)

    if request.method == "POST":
        return _submit(request, sel, rules, context)
    context.update(step="details", form=ContactForm())
    return _render(request, context)


def _days_step(request, sel: Selection, rules: BookingRules, context: dict) -> HttpResponse:
    today = timezone.localdate(timezone=rules.timezone)
    first_ok, last_ok = slots.bookable_days(today, rules.max_days_ahead)
    start = _date(request.GET.get("from")) or first_ok
    start = min(max(start, first_ok), last_ok)
    days = [start + timedelta(days=i) for i in range(DAYS_PER_PAGE)]
    days = [d for d in days if d <= last_ok]
    found = available_slots(sel.service, days, sel.barber, rules=rules)
    earlier = start - timedelta(days=DAYS_PER_PAGE)
    later = start + timedelta(days=DAYS_PER_PAGE)
    context.update(
        step="date",
        days=[
            {"day": d, "available": bool(found[d]), "url": sel.url(date=d.isoformat())}
            for d in days
        ],
        any_available=any(found.values()),
        earlier_url=sel.url(**{"from": max(earlier, first_ok).isoformat()})
        if start > first_ok
        else "",
        later_url=sel.url(**{"from": later.isoformat()}) if later <= last_ok else "",
    )
    return _render(request, context)


def _times_step(
    request, sel: Selection, rules: BookingRules, context: dict, status: int = 200
) -> HttpResponse:
    found = available_slots(sel.service, [sel.day], sel.barber, rules=rules)[sel.day]
    context.update(
        step="time",
        times=[
            {
                "local": timezone.localtime(slot.start, rules.timezone),
                "url": sel.url(at=timezone.localtime(slot.start, rules.timezone).isoformat()),
            }
            for slot in found
        ],
    )
    return _render(request, context, status)


def _submit(request, sel: Selection, rules: BookingRules, context: dict) -> HttpResponse:
    form = ContactForm(request.POST)
    context.update(step="details", form=form)
    if not form.is_valid():
        return _render(request, context, status=400)
    data = form.cleaned_data
    ip_digest = services.ip_hash(services.client_ip(request))
    contact = services.Contact(
        first_name=data["first_name"],
        phone=data["phone"],
        email=data["email"],
        language=get_language() or "pl",
    )
    try:
        booking = services.create_hold(
            service=sel.service,
            barber=sel.barber,
            starts_at=sel.at,
            contact=contact,
            ip_digest=ip_digest,
        )
    except services.SlotTaken:
        sel.at = None
        sel.params.pop("at", None)
        context.update(summary=_summary(sel, rules), notice="slot_taken")
        return _times_step(request, sel, rules, context, status=409)
    except services.RateLimited:
        context.update(notice="rate_limited")
        return _render(request, context, status=429)
    try:
        services.send_first_code(booking, ip_digest)
    except services.BookingError:
        context.update(notice="sms_failed")
        return _render(request, context, status=503)
    return redirect("bookings:verify", public_id=booking.public_id)


STEPS = ("service", "barber", "date", "time", "details")


def _verify_context(booking: Booking, now: datetime) -> dict:
    verification = booking.verification
    wait = codes.resend_wait(verification, now)
    return {
        "booking": booking,
        "masked_phone": mask_phone(verification.phone),
        "local_start": timezone.localtime(booking.starts_at),
        "resend_wait": wait,
        "can_resend": wait == 0,
        "hold_until": timezone.localtime(booking.hold_expires_at)
        if booking.hold_expires_at
        else None,
        "attempts_left": codes.attempts_left(verification),
        "restart_url": reverse("bookings:start") + "?" + urlencode({"service": booking.service_id}),
    }


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def verify(request: HttpRequest, public_id) -> HttpResponse:
    booking = get_object_or_404(
        # Code records are deleted by retention after a while; the page goes with them.
        Booking.objects.select_related("service", "barber", "verification", "client"),
        public_id=public_id,
        verification__isnull=False,
    )
    now = timezone.now()
    if booking.status == Booking.Status.PENDING and booking.hold_expires_at <= now:
        services.expire_stale_holds(now, [booking.barber_id])
        booking.refresh_from_db(fields=["status"])
    form = CodeForm()
    notice = ""
    status = 200
    if request.method == "POST" and booking.status == Booking.Status.PENDING:
        if request.POST.get("action") == "resend":
            try:
                services.send_code(booking, services.ip_hash(services.client_ip(request)))
                notice = "resent"
            except services.ResendNotAllowed:
                notice, status = "resend_not_allowed", 429
            except services.RateLimited:
                notice, status = "rate_limited", 429
            except services.SmsFailed:
                notice, status = "sms_failed", 503
            booking.verification.refresh_from_db()
        else:
            form = CodeForm(request.POST)
            if form.is_valid():
                result = services.verify(booking, form.cleaned_data["code"])
                if result.outcome == "ok":
                    url = reverse("bookings:manage", kwargs={"token": result.manage_token})
                    return redirect(f"{url}?confirmed=1")
                notice = result.outcome
                status = 400
                booking.refresh_from_db(fields=["status"])
                booking.verification.refresh_from_db()
            else:
                status = 400
    context = _verify_context(booking, now)
    context.update(form=form, notice=notice)
    return _private(render(request, "booking/verify.html", context, status=status))


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def manage(request: HttpRequest, token: str) -> HttpResponse:
    booking = services.find_by_token(token)
    if booking is None:
        raise Http404
    notice = ""
    status = 200
    if request.method == "POST":
        try:
            booking = services.cancel(booking, token)
            notice = "cancelled"
        except services.NotCancellable:
            notice, status = "not_cancellable", 409
    elif request.GET.get("confirmed") == "1" and booking.status == Booking.Status.CONFIRMED:
        notice = "confirmed"
    context = {
        "booking": booking,
        "local_start": timezone.localtime(booking.starts_at),
        "local_end": timezone.localtime(booking.ends_at),
        "can_cancel": services.can_cancel(booking),
        "cancel_deadline": timezone.localtime(services.cancel_deadline(booking)),
        "notice": notice,
        "ics_url": reverse("bookings:ics", kwargs={"token": token}),
        "masked_phone": mask_phone(booking.client.phone),
    }
    return _private(render(request, "booking/manage.html", context, status=status))


@never_cache
@require_GET
def manage_ics(request: HttpRequest, token: str) -> HttpResponse:
    booking = services.find_by_token(token)
    if booking is None or booking.status not in (Booking.Status.CONFIRMED,
                                                  Booking.Status.CANCELLED):  # fmt: skip
        raise Http404
    body = notify.calendar_file(booking, cancelled=booking.status == Booking.Status.CANCELLED)
    response = HttpResponse(body, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="wizyta.ics"'
    return _private(response)
