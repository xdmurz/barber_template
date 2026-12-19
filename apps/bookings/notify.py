"""Messages about a booking: SMS and email, in the client's language.

A failed confirmation or cancellation message never undoes the booking change: it is
logged (``SmsMessage`` with status failed, and the error log) for staff to follow up.
"""

import logging
from smtplib import SMTPException

from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.core.models import SiteSettings
from apps.core.phone import mask_phone
from apps.notifications import ics
from apps.notifications.models import SmsMessage
from apps.notifications.sms import SmsError, send_sms

logger = logging.getLogger(__name__)


def absolute(path: str) -> str:
    return settings.SITE_URL.rstrip("/") + path


def manage_url(booking, token: str) -> str:
    with translation.override(booking.language):
        return absolute(reverse("bookings:manage", kwargs={"token": token}))


def when(booking) -> str:
    local = timezone.localtime(booking.starts_at)
    return f"{local:%d.%m.%Y %H:%M}"


def calendar_file(booking, *, cancelled: bool = False) -> str:
    site = SiteSettings.load()
    with translation.override(booking.language):
        return ics.event(
            uid=f"{booking.public_id}@barber-template",
            start=booking.starts_at,
            end=booking.ends_at,
            summary=f"{booking.service.name} – {site.name}",
            location=", ".join(p for p in (site.street, site.postal_code, site.city) if p),
            description=_("Barber: %(barber)s") % {"barber": booking.barber.display_name},
            cancelled=cancelled,
        )


def send_code(booking, phone: str, code: str, ip_digest: str) -> None:
    """Raises SmsError: the caller decides what a failed code means for the booking."""
    site = SiteSettings.load()
    with translation.override(booking.language):
        body = _("%(code)s is your code to confirm the booking at %(shop)s. Do not share it.") % {
            "code": code,
            "shop": site.name,
        }
    send_sms(
        phone, body, kind=SmsMessage.Kind.CODE, booking=booking, ip_hash=ip_digest, secret=code
    )


def _sms(booking, body: str, kind: str, secret: str | None = None) -> None:
    try:
        send_sms(booking.client.phone, body, kind=kind, booking=booking, secret=secret)
    except SmsError:
        logger.error("Booking %s: %s SMS not delivered", booking.public_id, kind)


def _email(subject: str, template: str, context: dict, to: list[str], attachment=None) -> None:
    if not to:
        return
    message = EmailMessage(
        subject=subject,
        body=render_to_string(template, context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=to,
    )
    if attachment:
        message.attach(*attachment)
    try:
        message.send()
    except (SMTPException, OSError) as exc:
        logger.error("Email %r not sent: %s", subject, exc.__class__.__name__)


def booking_confirmed(booking, token: str, *, notify_shop: bool = True) -> None:
    site = SiteSettings.load()
    client = booking.client
    url = manage_url(booking, token)
    with translation.override(booking.language):
        context = {"booking": booking, "site": site, "when": when(booking), "manage_url": url}
        _sms(
            booking,
            _(
                "%(shop)s: booking confirmed, %(service)s, %(when)s, %(barber)s. "
                "Details and cancellation: %(url)s"
            )
            % {
                "shop": site.name,
                "service": booking.service.name,
                "when": context["when"],
                "barber": booking.barber.display_name,
                "url": url,
            },
            SmsMessage.Kind.CONFIRMATION,
            secret=token,  # the manage link is a credential: never stored readable
        )
        if client.email:
            _email(
                _("Booking confirmed: %(when)s") % {"when": context["when"]},
                "emails/booking_confirmed.txt",
                context,
                [client.email],
                ("wizyta.ics", calendar_file(booking), "text/calendar"),
            )
    if notify_shop:
        _notify_staff(booking, "emails/staff_booking.txt", "Nowa rezerwacja / New booking")
    logger.info(
        "Confirmation sent for booking %s (%s)", booking.public_id, mask_phone(client.phone)
    )


def booking_cancelled(booking, token: str) -> None:
    site = SiteSettings.load()
    client = booking.client
    with translation.override(booking.language):
        context = {"booking": booking, "site": site, "when": when(booking)}
        _sms(
            booking,
            _("%(shop)s: your booking on %(when)s is cancelled.")
            % {"shop": site.name, "when": context["when"]},
            SmsMessage.Kind.CANCELLATION,
        )
        if client.email:
            _email(
                _("Booking cancelled: %(when)s") % {"when": context["when"]},
                "emails/booking_cancelled.txt",
                context,
                [client.email],
                ("wizyta.ics", calendar_file(booking, cancelled=True), "text/calendar"),
            )
    _notify_staff(booking, "emails/staff_booking.txt", "Odwołana rezerwacja / Booking cancelled")


def booking_cancelled_by_shop(booking) -> None:
    """The shop had to cancel: tell the client and ask them to rebook."""
    site = SiteSettings.load()
    with translation.override(booking.language):
        context = {"booking": booking, "site": site, "when": when(booking), "by_shop": True}
        _sms(
            booking,
            _(
                "%(shop)s: we are sorry, we had to cancel your visit on %(when)s. "
                "Please book another time."
            )
            % {"shop": site.name, "when": context["when"]},
            SmsMessage.Kind.CANCELLATION,
        )
        if booking.client.email:
            _email(
                _("Booking cancelled: %(when)s") % {"when": context["when"]},
                "emails/booking_cancelled.txt",
                context,
                [booking.client.email],
                ("wizyta.ics", calendar_file(booking, cancelled=True), "text/calendar"),
            )


def staff_recipients(booking) -> list[str]:
    """The shop (``BOOKING_NOTIFY_EMAILS``) and the barber's own account email."""
    recipients = list(settings.BOOKING_NOTIFY_EMAILS)
    user = booking.barber.user
    if user is not None and user.is_active and user.email and user.email not in recipients:
        recipients.append(user.email)
    return recipients


def _notify_staff(booking, template: str, subject: str, recipients=None) -> None:
    """Email the shop and the barber. Staff texts are in Polish.

    The client's phone is masked: emails leave the system, and the full number is
    available in the staff panel, where revealing it is logged.
    """
    with translation.override("pl"):
        local = timezone.localtime(booking.starts_at).date().isoformat()
        context = {
            "booking": booking,
            "when": when(booking),
            "site": SiteSettings.load(),
            "masked_phone": mask_phone(booking.client.phone),
            "panel_url": absolute(reverse("staff:day")) + f"?date={local}",
        }
        _email(
            f"{subject}: {when(booking)}",
            template,
            context,
            staff_recipients(booking) if recipients is None else recipients,
        )


def barber_informed_of_shop_change(booking, subject: str, actor) -> None:
    """Tell the barber when someone else (the owner) booked or cancelled their visit."""
    user = booking.barber.user
    if user is None or not user.is_active or not user.email or user == actor:
        return
    _notify_staff(booking, "emails/staff_booking.txt", subject, recipients=[user.email])
