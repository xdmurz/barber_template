"""Staff panel: the day's visits, manual booking, visit outcomes, two-factor login."""

from datetime import date, timedelta

from django.contrib import auth
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import F
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.bookings import services
from apps.bookings.models import Booking
from apps.catalog.models import Barber
from apps.core.models import SiteSettings
from apps.core.phone import mask_phone
from apps.scheduling import slots
from apps.scheduling.rules import BookingRules
from apps.scheduling.services import day_bounds

from . import totp
from .forms import CodeForm, StaffBookingForm
from .middleware import SESSION_KEY, device_marker
from .models import AccessLog, TOTPDevice
from .roles import can_use_panel, is_owner, visible_barbers
from .throttle import ThrottledAuthenticationForm

MAX_2FA_ATTEMPTS = 5
LOCKOUT = timedelta(minutes=15)


def panel_view(view):
    """Logged in, allowed to use the panel; never cached; no robots."""

    @never_cache
    @login_required(login_url=reverse_lazy("staff:login"))
    def wrapper(request, *args, **kwargs):
        if not can_use_panel(request.user):
            raise PermissionDenied
        response = view(request, *args, **kwargs)
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    wrapper.__name__ = view.__name__
    return wrapper


class LoginView(auth_views.LoginView):
    template_name = "staff/login.html"
    authentication_form = ThrottledAuthenticationForm
    redirect_authenticated_user = True

    def get_default_redirect_url(self):
        return reverse("staff:day")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Django's LoginView sets "site" to the current domain; templates expect the shop.
        context["site"] = SiteSettings.load()
        return context


class LogoutView(auth_views.LogoutView):
    next_page = reverse_lazy("staff:login")


def _safe_next(request, fallback: str) -> str:
    target = request.POST.get("next") or request.GET.get("next") or ""
    if url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return target
    return fallback


@never_cache
@login_required(login_url=reverse_lazy("staff:login"))
def two_factor(request):
    """Verify the authenticator code; on first use, set the authenticator up.

    Wrong codes are counted on the device, not the session: after five, the account's
    second step is locked for ``LOCKOUT`` and the user is logged out, so logging in again
    does not give fresh attempts.
    """
    user = request.user
    device, _created = TOTPDevice.objects.get_or_create(
        user=user, defaults={"secret": totp.new_secret()}
    )
    next_url = _safe_next(request, reverse("staff:day"))
    form = CodeForm(request.POST or None)
    error = ""
    now = timezone.now()
    locked = device.locked_until is not None and device.locked_until > now
    if locked:
        error = "locked"
    elif request.method == "POST" and form.is_valid():
        step = totp.verify(device.secret, form.cleaned_data["code"], device.last_step)
        # Accept a step only once, even when two requests race with the same code.
        accepted = step is not None and TOTPDevice.objects.filter(
            pk=device.pk, last_step__lt=step
        ).update(last_step=step, confirmed=True, failures=0, locked_until=None)
        if accepted:
            request.session.cycle_key()
            request.session[SESSION_KEY] = device_marker(device)
            return redirect(next_url)
        # Count atomically, so parallel guesses cannot share one attempt.
        TOTPDevice.objects.filter(pk=device.pk).update(failures=F("failures") + 1)
        failures = TOTPDevice.objects.values_list("failures", flat=True).get(pk=device.pk)
        if failures >= MAX_2FA_ATTEMPTS:
            TOTPDevice.objects.filter(pk=device.pk).update(failures=0, locked_until=now + LOCKOUT)
            auth.logout(request)
            return redirect("staff:login")
        error = "wrong"
    site = SiteSettings.load()
    show_secret = not device.confirmed and not locked
    context = {
        "form": form,
        "error": error,
        "next": next_url,
        "setup": not device.confirmed,
        "secret": totp.grouped(device.secret) if show_secret else "",
        "uri": totp.provisioning_uri(device.secret, user.get_username(), site.name or "barber")
        if show_secret
        else "",
    }
    return render(request, "staff/two_factor.html", context, status=400 if error else 200)


def _day_param(request) -> date:
    raw = request.GET.get("date") or request.POST.get("date") or ""
    try:
        value = date.fromisoformat(raw) if len(raw) == 10 else None
    except ValueError:
        value = None
    today = timezone.localdate()
    if value is None or abs((value - today).days) > 366:
        return today
    return value


def _day_context(request, day: date, revealed: Booking | None = None) -> dict:
    rules = BookingRules.from_settings()
    barbers = visible_barbers(request.user)
    start, end = day_bounds(day, rules)
    if is_owner(request.user):
        # Visits still assigned to a deactivated barber stay visible to the owner.
        inactive = Barber.objects.filter(
            is_active=False, bookings__starts_at__gte=start, bookings__starts_at__lt=end
        ).distinct()
        barbers = barbers + [b for b in inactive if b not in barbers]
    bookings = (
        Booking.objects.filter(barber__in=barbers, starts_at__gte=start, starts_at__lt=end)
        .exclude(status=Booking.Status.EXPIRED)
        .select_related("client", "service", "barber")
        .order_by("starts_at")
    )
    now = timezone.now()
    columns = {barber.pk: {"barber": barber, "visits": []} for barber in barbers}
    for booking in bookings:
        columns[booking.barber_id]["visits"].append(
            {
                "booking": booking,
                "local_start": timezone.localtime(booking.starts_at),
                "local_end": timezone.localtime(booking.ends_at),
                "phone": ""
                if booking.client.anonymized_at
                else booking.client.phone
                if revealed and revealed.pk == booking.pk
                else mask_phone(booking.client.phone),
                "revealed": bool(revealed and revealed.pk == booking.pk),
                "can_mark": booking.starts_at <= now
                and booking.status
                in (Booking.Status.CONFIRMED, Booking.Status.COMPLETED, Booking.Status.NO_SHOW),
                "can_cancel": booking.status == Booking.Status.CONFIRMED
                and booking.starts_at > now,
            }
        )
    return {
        "day": day,
        "today": timezone.localdate(),
        "prev_day": (day - timedelta(days=1)).isoformat(),
        "next_day": (day + timedelta(days=1)).isoformat(),
        "columns": list(columns.values()),
        "is_owner": is_owner(request.user),
        "count": sum(
            1 for b in bookings if b.status in (Booking.Status.CONFIRMED, Booking.Status.COMPLETED)
        ),
    }


@panel_view
def day_view(request):
    return render(request, "staff/day.html", _day_context(request, _day_param(request)))


def _visible_booking(request, public_id) -> Booking:
    bookings = Booking.objects.select_related("client", "barber", "service")
    if not is_owner(request.user):  # the owner may act on any barber, even a former one
        bookings = bookings.filter(barber__in=visible_barbers(request.user))
    return get_object_or_404(bookings, public_id=public_id)


@panel_view
@require_POST
def booking_action(request, public_id):
    booking = _visible_booking(request, public_id)
    action = request.POST.get("action")
    day = timezone.localtime(booking.starts_at).date()
    if action == "reveal":
        if booking.client.anonymized_at:
            raise Http404  # nothing left to reveal
        AccessLog.objects.create(
            user=request.user,
            client=booking.client,
            booking=booking,
            action=AccessLog.Action.REVEAL_PHONE,
        )
        return render(request, "staff/day.html", _day_context(request, day, revealed=booking))
    try:
        if action in ("completed", "no_show"):
            services.mark_visit(booking, action)
        elif action == "cancel":
            services.cancel_by_shop(
                booking, notify_client=request.POST.get("notify") == "on", actor=request.user
            )
        else:
            raise Http404
    except services.NotCancellable:
        context = _day_context(request, day)
        context["error"] = "not_allowed"
        return render(request, "staff/day.html", context, status=409)
    return redirect(f"{reverse('staff:day')}?date={day.isoformat()}#b-{booking.public_id}")


@panel_view
def new_booking(request):
    barbers = Barber.objects.filter(pk__in=[b.pk for b in visible_barbers(request.user)])
    initial = {"date": _day_param(request), "barber": barbers.first()}
    form = StaffBookingForm(request.POST or None, barbers=barbers, initial=initial)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            rules = BookingRules.from_settings()
            starts_at = slots.localize(data["date"], data["time"], rules.timezone)
            try:
                booking = services.create_staff_booking(
                    barber=data["barber"],
                    service=data["service"],
                    starts_at=starts_at,
                    first_name=data["first_name"],
                    phone=data["phone"],
                    email=data["email"],
                    language=data["language"],  # for new clients; existing keep theirs
                    user=request.user,
                    # No messages about visits that already took place.
                    notify_client=data["notify"] and starts_at > timezone.now(),
                )
            except services.Overlaps:
                form.add_error(None, gettext("This time overlaps another visit of this barber."))
                status = 409
            except services.BookingError:
                form.add_error(None, gettext("The visit could not be saved. Please try again."))
                status = 409
            else:
                day = timezone.localtime(booking.starts_at).date().isoformat()
                return redirect(f"{reverse('staff:day')}?date={day}#b-{booking.public_id}")
        else:
            status = 400
    return render(request, "staff/new_booking.html", {"form": form}, status=status)
