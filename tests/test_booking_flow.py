"""The booking flow end to end: wizard → hold → SMS code → confirmed → manage → cancel."""

import re
import uuid
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client as Browser
from django.urls import reverse
from django.utils import timezone, translation

from apps.bookings import services
from apps.bookings.models import Booking, Client
from apps.catalog.models import Barber, BarberService, Service
from apps.notifications import sms
from apps.notifications.models import SmsMessage
from apps.privacy.models import Consent
from apps.scheduling.models import WorkingHours
from apps.verification.models import PhoneVerification

pytestmark = pytest.mark.django_db

WARSAW = ZoneInfo("Europe/Warsaw")
NOW = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)  # Sunday 13:00 in Warsaw
MONDAY_10 = datetime(2027, 1, 11, 10, 0, tzinfo=WARSAW)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, **delta):
        self.now += timedelta(**delta)


@pytest.fixture
def clock(monkeypatch):
    clock = Clock(NOW)
    monkeypatch.setattr(timezone, "now", clock)
    return clock


@pytest.fixture(autouse=True)
def clean_outbox():
    sms.outbox.clear()
    yield
    sms.outbox.clear()


@pytest.fixture
def shop(settings, clock, site):
    settings.BOOKING_SLOT_STEP_MIN = 30
    settings.BOOKING_MIN_LEAD_TIME_MIN = 60
    settings.BOOKING_MAX_DAYS_AHEAD = 30
    settings.BOOKING_BUFFER_MIN = 0
    cut = Service.objects.create(
        name_pl="Strzyżenie", name_en="Haircut", duration_min=60, price_pln=Decimal(90)
    )
    anna = Barber.objects.create(display_name="Anna", sort=1)
    piotr = Barber.objects.create(display_name="Piotr", sort=2)
    BarberService.objects.create(barber=anna, service=cut)
    BarberService.objects.create(barber=piotr, service=cut, price_pln_override=Decimal(100))
    for barber in (anna, piotr):
        for weekday in range(6):
            WorkingHours.objects.create(barber=barber, weekday=weekday, start=time(9), end=time(17))
    return {"cut": cut, "anna": anna, "piotr": piotr}


def wizard_url(lang="pl", **params) -> str:
    with translation.override(lang):
        path = reverse("bookings:start")
    return f"{path}?{urlencode(params)}" if params else path


def details_url(shop, barber="any", at=MONDAY_10, lang="pl") -> str:
    return wizard_url(
        lang,
        service=shop["cut"].pk,
        barber=barber,
        date=at.date().isoformat(),
        at=at.isoformat(),
    )


CONTACT = {
    "first_name": "Jan",
    "phone": "500 600 700",
    "email": "jan@example.pl",
    "consent": "on",
    "website": "",
}


def book(client, shop, barber="any", at=MONDAY_10, **overrides):
    return client.post(details_url(shop, barber, at), {**CONTACT, **overrides})


def last_code() -> str:
    _phone, body = sms.outbox[-1]
    return re.match(r"(\d{6})", body).group(1)


def confirm(client, booking=None):
    booking = booking or Booking.objects.latest("created_at")
    url = reverse("bookings:verify", kwargs={"public_id": booking.public_id})
    return client.post(url, {"action": "verify", "code": last_code()})


# --- Wizard steps ----------------------------------------------------------------------


def test_steps_render_without_javascript(client, shop):
    pages = [
        wizard_url(),
        wizard_url(service=shop["cut"].pk),
        wizard_url(service=shop["cut"].pk, barber="any"),
        wizard_url(service=shop["cut"].pk, barber="any", date="2027-01-11"),
        details_url(shop),
    ]
    markers = ['class="choice"', 'class="choice choice--any"', 'class="day"', 'class="time"',
               'name="first_name"']  # fmt: skip
    for url, marker in zip(pages, markers, strict=True):
        response = client.get(url)
        assert response.status_code == 200, url
        assert marker in response.content.decode(), url
        assert response["X-Robots-Tag"] == "noindex, nofollow"
        assert response["Referrer-Policy"] == "same-origin"
        assert "no-store" in response["Cache-Control"]


def test_forms_pass_csrf_like_a_real_browser(shop):
    """A browser sends Origin with every POST; the CSRF check must accept it."""
    browser = Browser(enforce_csrf_checks=True)
    page = browser.get(details_url(shop))
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode())[1]
    response = browser.post(
        details_url(shop),
        {**CONTACT, "csrfmiddlewaretoken": token},
        HTTP_ORIGIN="http://testserver",
    )
    assert response.status_code == 302
    verify_url = response["Location"]
    page = browser.get(verify_url)
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode())[1]
    response = browser.post(
        verify_url,
        {"action": "verify", "code": last_code(), "csrfmiddlewaretoken": token},
        HTTP_ORIGIN="http://testserver",
    )
    assert response.status_code == 302
    # Without the token the same POST is refused.
    assert Browser(enforce_csrf_checks=True).post(details_url(shop), CONTACT).status_code == 403


def test_booking_urls_are_translated(client):
    with translation.override("pl"):
        assert reverse("bookings:start") == "/pl/rezerwacja/"
    with translation.override("en"):
        assert reverse("bookings:start") == "/en/booking/"


def test_times_step_lists_free_times(client, shop):
    response = client.get(wizard_url(service=shop["cut"].pk, barber=shop["anna"].pk,
                                     date="2027-01-11"))  # fmt: skip
    html = response.content.decode()
    times = re.findall(r'class="time" href="[^"]+">(\d\d:\d\d)<', html)
    assert times[0] == "09:00" and times[-1] == "16:00"


def test_invalid_selection_falls_back_to_earlier_step(client, shop):
    for params in (
        {"service": "999"},
        {"service": "abc"},
        {"service": shop["cut"].pk, "barber": "999"},
    ):
        response = client.get(wizard_url(**params))
        assert response.status_code == 200
    # A date outside the bookable window shows the day list again.
    response = client.get(wizard_url(service=shop["cut"].pk, barber="any", date="2030-01-01"))
    assert 'class="day"' in response.content.decode()
    # A time on another day than the chosen date shows the times again.
    response = client.get(
        wizard_url(
            service=shop["cut"].pk, barber="any", date="2027-01-12", at=MONDAY_10.isoformat()
        )
    )
    assert 'class="time"' in response.content.decode()


def test_inactive_service_or_barber_without_link_is_not_offered(client, shop):
    hidden = Service.objects.create(name_pl="Bez barbera", duration_min=30, price_pln=10)
    html = client.get(wizard_url()).content.decode()
    assert "Strzyżenie" in html and "Bez barbera" not in html
    assert client.get(wizard_url(service=hidden.pk)).content.decode().count('class="choice"') >= 1


# --- Hold and SMS code ----------------------------------------------------------------


def test_contact_form_creates_hold_and_sends_code(client, shop):
    response = book(client, shop, barber=shop["anna"].pk)
    booking = Booking.objects.get()
    assert response.status_code == 302
    assert response["Location"] == reverse(
        "bookings:verify", kwargs={"public_id": booking.public_id}
    )
    assert booking.status == Booking.Status.PENDING
    assert booking.starts_at == MONDAY_10
    assert booking.ends_at == MONDAY_10 + timedelta(minutes=60)
    assert booking.hold_expires_at == NOW + timedelta(minutes=10)
    assert booking.price_pln == Decimal(90) and booking.duration_min == 60
    assert booking.language == "pl"
    assert booking.client.phone == "+48500600700"
    assert booking.ip_hash and "127.0.0.1" not in booking.ip_hash
    consent = Consent.objects.get()
    assert (consent.client, consent.booking, consent.kind) == (booking.client, booking, "booking")
    assert consent.text_version
    phone, body = sms.outbox[0]
    assert phone == "+48500600700"
    assert re.match(r"\d{6} ", body)
    # Only a hash of the code is stored.
    verification = PhoneVerification.objects.get()
    assert last_code() not in verification.code_hash
    assert verification.sent_count == 1


def test_price_snapshot_uses_barber_override_and_survives_price_change(client, shop):
    book(client, shop, barber=shop["piotr"].pk)
    shop["cut"].price_pln = Decimal(200)
    shop["cut"].save()
    assert Booking.objects.get().price_pln == Decimal(100)


def test_full_flow_confirm_manage_cancel(client, shop):
    book(client, shop, barber=shop["anna"].pk)
    response = confirm(client)
    booking = Booking.objects.get()
    assert booking.status == Booking.Status.CONFIRMED
    assert PhoneVerification.objects.filter(booking=booking, first_name="", email="").exists()
    assert booking.hold_expires_at is None and booking.confirmed_at == NOW
    manage = response["Location"]
    assert manage.startswith("/pl/rezerwacja/wizyta/") and manage.endswith("?confirmed=1")
    token = manage.split("/")[-2]
    assert booking.manage_token_hash == Booking.hash_token(token)
    assert token not in booking.manage_token_hash

    # Confirmation SMS with the manage link, email to the client with .ics, email to staff.
    _phone, body = sms.outbox[-1]
    assert f"https://barber.example{manage.split('?')[0]}" in body
    assert "11.01.2027 10:00" in body
    client_mail = next(m for m in mail.outbox if m.to == ["jan@example.pl"])
    staff_mail = next(m for m in mail.outbox if m.to == ["owner@barber.example"])
    assert client_mail.to == ["jan@example.pl"]
    _name, ics_body, mimetype = client_mail.attachments[0]
    assert mimetype == "text/calendar" and "DTSTART:20270111T090000Z" in ics_body
    assert staff_mail.to == ["owner@barber.example"]
    assert "+48••••••700" in staff_mail.body and "+48500600700" not in staff_mail.body

    page = client.get(manage)
    html = page.content.decode()
    assert page.status_code == 200
    assert "Anna" in html and "+48••••••700" in html and "+48500600700" not in html
    assert page["Referrer-Policy"] == "same-origin"

    ics = client.get(reverse("bookings:ics", kwargs={"token": token}))
    assert ics.status_code == 200 and ics["Content-Type"].startswith("text/calendar")

    response = client.post(manage.split("?")[0])
    booking.refresh_from_db()
    assert response.status_code == 200
    assert booking.status == Booking.Status.CANCELLED and booking.cancelled_at == NOW
    assert SmsMessage.objects.filter(kind="cancellation", booking=booking).exists()
    assert any("cancel" in m.subject.lower() or "odwoł" in m.subject.lower() for m in mail.outbox)
    # The time is free again.
    assert not services.busy_intervals([shop["anna"].pk], MONDAY_10, MONDAY_10 + timedelta(hours=1))


def test_english_booking_gets_english_messages(client, shop):
    client.post(details_url(shop, lang="en"), CONTACT)
    assert "is your code" in sms.outbox[-1][1]
    confirm(client)
    assert "booking confirmed" in sms.outbox[-1][1]
    assert "/en/booking/visit/" in sms.outbox[-1][1]


def test_polish_sms_without_diacritics(client, shop):
    book(client, shop)
    confirm(client)
    body = sms.outbox[-1][1]
    assert "Strzyzenie" in body and "ż" not in body


def test_wrong_code_counts_attempts_and_locks(client, shop):
    book(client, shop)
    booking = Booking.objects.get()
    url = reverse("bookings:verify", kwargs={"public_id": booking.public_id})
    good = last_code()
    wrong = "000000" if good != "000000" else "111111"
    for left in (4, 3, 2, 1):
        response = client.post(url, {"action": "verify", "code": wrong})
        assert response.status_code == 400
        assert str(left) in response.content.decode()
    client.post(url, {"action": "verify", "code": wrong})
    booking.refresh_from_db()
    assert booking.status == Booking.Status.EXPIRED
    # Even the right code no longer works, and the slot is free.
    client.post(url, {"action": "verify", "code": good})
    booking.refresh_from_db()
    assert booking.status == Booking.Status.EXPIRED
    assert book(client, shop).status_code == 302


def test_malformed_code_is_a_form_error_not_an_attempt(client, shop):
    book(client, shop)
    booking = Booking.objects.get()
    url = reverse("bookings:verify", kwargs={"public_id": booking.public_id})
    for code in ("", "12345", "abcdef", "١٢٣٤٥٦"):
        assert client.post(url, {"action": "verify", "code": code}).status_code == 400
    assert booking.verification.attempts == 0


def test_code_expires_after_five_minutes(client, shop, clock):
    book(client, shop)
    code = last_code()
    clock.advance(minutes=5, seconds=1)
    booking = Booking.objects.get()
    url = reverse("bookings:verify", kwargs={"public_id": booking.public_id})
    response = client.post(url, {"action": "verify", "code": code})
    assert response.status_code == 400
    booking.refresh_from_db()
    assert booking.status == Booking.Status.PENDING  # can ask for a new code


def test_resend_cooldown_and_limit(client, shop, clock):
    book(client, shop)
    booking = Booking.objects.get()
    url = reverse("bookings:verify", kwargs={"public_id": booking.public_id})
    assert client.post(url, {"action": "resend"}).status_code == 429  # within 60 s
    assert len(sms.outbox) == 1
    for sent in (2, 3):
        clock.advance(seconds=61)
        assert client.post(url, {"action": "resend"}).status_code == 200
        assert len(sms.outbox) == sent
    clock.advance(seconds=61)
    response = client.post(url, {"action": "resend"})
    assert response.status_code == 429 and len(sms.outbox) == 3
    # The latest code works.
    assert confirm(client).status_code == 302


def test_hold_expires_after_ten_minutes(client, shop, clock):
    book(client, shop, barber=shop["anna"].pk)
    code = last_code()
    clock.advance(minutes=10)
    booking = Booking.objects.get()
    url = reverse("bookings:verify", kwargs={"public_id": booking.public_id})
    response = client.get(url)
    booking.refresh_from_db()
    assert booking.status == Booking.Status.EXPIRED
    assert "Book again" in response.content.decode() or "ponownie" in response.content.decode()
    client.post(url, {"action": "verify", "code": code})
    booking.refresh_from_db()
    assert booking.status == Booking.Status.EXPIRED


def test_verify_page_for_unknown_booking_is_404(client, shop):
    url = reverse("bookings:verify", kwargs={"public_id": "00000000-0000-0000-0000-000000000000"})
    assert client.get(url).status_code == 404


# --- No double booking --------------------------------------------------------------


def test_held_slot_is_not_offered_and_cannot_be_booked(client, shop):
    book(client, shop, barber=shop["anna"].pk)
    found = services.free_barbers(shop["cut"], shop["anna"], MONDAY_10, NOW)
    assert found == []
    other = Browser()
    response = other.post(details_url(shop, shop["anna"].pk), {**CONTACT, "phone": "501000001"})
    assert response.status_code == 409
    assert Booking.objects.count() == 1
    # The API no longer offers the time either.
    api = client.get("/api/slots", {"service": shop["cut"].pk, "date": "2027-01-11",
                                    "barber": shop["anna"].pk}).json()  # fmt: skip
    assert "10:00" not in [slot["time"] for slot in api["slots"]]
    assert "09:00" in [slot["time"] for slot in api["slots"]]


def test_any_barber_goes_to_least_busy_then_to_the_other(client, shop):
    # Piotr already has a visit that day, so "any barber" goes to Anna first.
    services.create_hold(
        service=shop["cut"],
        barber=shop["piotr"],
        starts_at=MONDAY_10 + timedelta(hours=3),
        contact=services.Contact("Ola", "+48501000002", "", "pl"),
        ip_digest="x",
    )
    book(client, shop)
    assert Booking.objects.latest("created_at").barber == shop["anna"]
    Browser().post(details_url(shop), {**CONTACT, "phone": "501000003"})
    assert Booking.objects.latest("created_at").barber == shop["piotr"]
    # Both busy now: a third client gets "taken".
    response = Browser().post(details_url(shop), {**CONTACT, "phone": "501000004"})
    assert response.status_code == 409


def test_database_rejects_overlapping_bookings(shop):
    first = services.create_hold(
        service=shop["cut"], barber=shop["anna"], starts_at=MONDAY_10,
        contact=services.Contact("A", "+48501000005", "", "pl"), ip_digest="x",
    )  # fmt: skip
    overlapping = Booking(
        client=first.client, barber=shop["anna"], service=shop["cut"],
        starts_at=MONDAY_10 + timedelta(minutes=30), ends_at=MONDAY_10 + timedelta(minutes=90),
        blocked_until=MONDAY_10 + timedelta(minutes=90), duration_min=60, price_pln=1,
        language="pl", hold_expires_at=NOW + timedelta(minutes=10),
    )  # fmt: skip
    with pytest.raises(IntegrityError), transaction.atomic():
        overlapping.save()
    # Another barber, or a cancelled booking, may overlap.
    overlapping.barber = shop["piotr"]
    overlapping.save()
    first.status = Booking.Status.CANCELLED
    first.save()
    overlapping.pk = None
    overlapping.barber = shop["anna"]
    overlapping.public_id = uuid.uuid4()
    overlapping.save()


def test_expired_hold_frees_the_slot_for_the_next_client(client, shop, clock):
    book(client, shop, barber=shop["anna"].pk)
    clock.advance(minutes=11)
    response = Browser().post(details_url(shop, shop["anna"].pk), {**CONTACT, "phone": "501000006"})
    assert response.status_code == 302
    statuses = sorted(Booking.objects.values_list("status", flat=True))
    assert statuses == ["expired", "pending_verification"]


def test_buffer_is_kept_between_bookings(client, shop, settings):
    settings.BOOKING_BUFFER_MIN = 15
    book(client, shop, barber=shop["anna"].pk)
    booking = Booking.objects.get()
    assert booking.blocked_until == booking.ends_at + timedelta(minutes=15)
    # 11:00 starts right at the end of the 10:00 visit: not allowed with a buffer.
    found = services.free_barbers(shop["cut"], shop["anna"], MONDAY_10 + timedelta(hours=1), NOW)
    assert found == []


# --- Form validation and abuse protection -------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("phone", "+44 7700 900123"),  # foreign number: SMS pumping protection
        ("phone", "12345"),
        ("phone", "+48 500 600 70"),
        ("first_name", "Jan123"),
        ("first_name", "<script>"),
        ("first_name", "http://spam"),
        ("email", "not-an-email"),
        ("consent", ""),
        ("website", "http://bot.example"),  # honeypot
    ],
)
def test_invalid_contact_is_rejected_without_sms(client, shop, field, value):
    response = book(client, shop, **{field: value})
    assert response.status_code == 400
    assert Booking.objects.count() == 0 and not sms.outbox


def test_allowed_prefixes_are_configurable(client, shop, settings):
    settings.BOOKING_PHONE_PREFIXES = ["+48", "+420"]
    assert book(client, shop, phone="+420 601 123 456").status_code == 302


def test_rate_limit_per_phone(client, shop, settings, clock):
    settings.SMS_LIMIT_PER_PHONE_HOUR = 2
    for i in range(2):
        at = MONDAY_10 + timedelta(hours=i)
        assert book(client, shop, at=at).status_code == 302
    response = book(client, shop, at=MONDAY_10 + timedelta(hours=3))
    assert response.status_code == 429
    clock.advance(hours=1, minutes=1)
    assert book(client, shop, at=MONDAY_10 + timedelta(hours=3)).status_code == 302


def test_rate_limit_per_ip(client, shop, settings):
    settings.BOOKING_LIMIT_PER_IP_HOUR = 2
    for i in range(2):
        response = book(client, shop, at=MONDAY_10 + timedelta(hours=i), phone=f"50100001{i}")
        assert response.status_code == 302
    response = book(client, shop, at=MONDAY_10 + timedelta(hours=3), phone="501000019")
    assert response.status_code == 429
    # Another address is not affected.
    other = book(Browser(REMOTE_ADDR="10.0.0.9"), shop, at=MONDAY_10 + timedelta(hours=3),
                 phone="501000019")  # fmt: skip
    assert other.status_code == 302


def test_daily_sms_cap(client, shop, settings):
    settings.SMS_DAILY_CAP = 1
    assert book(client, shop).status_code == 302
    assert (
        book(client, shop, at=MONDAY_10 + timedelta(hours=2), phone="501000020").status_code == 429
    )


def test_failed_sms_releases_the_hold(client, shop, settings):
    settings.SMS_BACKEND = "tests.test_booking_flow.FailingBackend"
    response = book(client, shop, barber=shop["anna"].pk)
    assert response.status_code == 503
    booking = Booking.objects.get()
    assert booking.status == Booking.Status.EXPIRED
    assert SmsMessage.objects.get().status == SmsMessage.Status.FAILED


class FailingBackend(sms.BaseBackend):
    def send(self, phone, body):
        raise sms.SmsError("provider down")


def test_client_ip_behind_proxies(rf, settings):
    request = rf.get("/", HTTP_X_FORWARDED_FOR="1.1.1.1, 2.2.2.2", REMOTE_ADDR="10.0.0.1")
    settings.NUM_PROXIES = 0
    assert services.client_ip(request) == "10.0.0.1"  # the header is ignored without proxies
    settings.NUM_PROXIES = 1
    assert services.client_ip(request) == "2.2.2.2"  # the address our proxy saw


# --- Manage page ----------------------------------------------------------------------


def _confirmed(client, shop, at=MONDAY_10):
    book(client, shop, at=at)
    response = confirm(client)
    return response["Location"].split("?")[0]


def test_cancel_not_possible_close_to_the_visit(client, shop, clock, settings):
    settings.BOOKING_CANCEL_NOTICE_MIN = 120
    manage = _confirmed(client, shop)
    clock.now = MONDAY_10.astimezone(UTC) - timedelta(minutes=119)
    page = client.get(manage).content.decode()
    assert "button--danger" not in page
    response = client.post(manage)
    assert response.status_code == 409
    assert Booking.objects.get().status == Booking.Status.CONFIRMED


def test_unknown_or_malformed_token_is_404(client, shop):
    with translation.override("pl"):
        assert client.get(reverse("bookings:manage", kwargs={"token": "x" * 43})).status_code == 404
    assert client.get("/pl/rezerwacja/wizyta/short/").status_code == 404


def test_pending_booking_has_no_manage_link_or_calendar(client, shop):
    book(client, shop)
    assert Booking.objects.get().manage_token_hash is None


# --- Housekeeping -------------------------------------------------------------------


def test_expire_holds_command(client, shop, clock, capsys):
    book(client, shop, barber=shop["anna"].pk)
    _confirmed(client, shop, at=MONDAY_10 + timedelta(hours=2))
    clock.advance(minutes=11)
    call_command("expire_holds")
    assert "expired: 1" in capsys.readouterr().out
    assert Booking.objects.filter(status="expired").count() == 1
    clock.advance(days=1, minutes=1)
    call_command("expire_holds")
    out = capsys.readouterr().out
    assert "deleted: 1" in out
    # The client also has a confirmed booking, so they stay.
    assert Client.objects.count() == 1 and Booking.objects.count() == 1


def test_expire_holds_deletes_clients_who_never_confirmed(client, shop, clock):
    book(client, shop, phone="501000030")
    clock.advance(days=1, minutes=11)
    result = services.expire_holds()
    assert result == {"expired": 1, "deleted": 1, "clients_deleted": 1}
    assert not Client.objects.exists() and not Consent.objects.exists()
    assert not PhoneVerification.objects.exists()
    # The SMS log stays for rate limits, without the booking link.
    assert SmsMessage.objects.get().booking is None


# --- Review fixes ---------------------------------------------------------------------


def test_unverified_form_cannot_change_an_existing_client(client, shop):
    """An attacker using someone else's phone must not redirect their messages."""
    book(client, shop, at=MONDAY_10, first_name="Jan", email="jan@example.pl")
    confirm(client)
    victim = Client.objects.get()
    assert (victim.first_name, victim.email) == ("Jan", "jan@example.pl")

    # The attacker never gets the code, so nothing about the client changes.
    attacker = Browser(REMOTE_ADDR="10.0.0.66")
    book(attacker, shop, at=MONDAY_10 + timedelta(hours=2), first_name="Haker",
         email="evil@example.com")  # fmt: skip
    victim.refresh_from_db()
    assert (victim.first_name, victim.email) == ("Jan", "jan@example.pl")

    # The victim books again without an email: messages still go to the victim only.
    mail.outbox.clear()
    book(client, shop, at=MONDAY_10 + timedelta(hours=4), email="")
    confirm(client)
    assert all("evil@example.com" not in m.to for m in mail.outbox)
    assert ["jan@example.pl"] in [m.to for m in mail.outbox]


def test_details_are_applied_once_the_phone_is_verified(client, shop):
    book(client, shop, first_name="Jan", email="")
    confirm(client)
    book(client, shop, at=MONDAY_10 + timedelta(hours=2), first_name="Janek",
         email="janek@example.pl")  # fmt: skip
    person = Client.objects.get()
    assert (person.first_name, person.email) == ("Jan", "")
    confirm(client)
    person.refresh_from_db()
    assert (person.first_name, person.email) == ("Janek", "janek@example.pl")


class ProviderBackend(sms.BaseBackend):
    """Behaves like a real provider: the log must not keep secrets."""

    def send(self, phone, body):
        sms.outbox.append((phone, body))
        return "id-1"


def test_manage_token_is_not_stored_in_the_sms_log(client, shop, settings):
    settings.SMS_BACKEND = "tests.test_booking_flow.ProviderBackend"
    book(client, shop)
    code = last_code()
    response = confirm(client)
    token = response["Location"].split("/")[-2]
    assert token in sms.outbox[-1][1]  # the client receives the link
    logged = SmsMessage.objects.get(kind="confirmation").body
    assert token not in logged and "••••" in logged
    assert not SmsMessage.objects.filter(body__contains=code).exists()


def test_any_failure_of_the_first_code_releases_the_hold(client, shop, monkeypatch):
    def refuse(booking, ip_digest, now=None):
        raise services.RateLimited("daily_cap")

    monkeypatch.setattr(services, "send_code", refuse)
    response = book(client, shop, barber=shop["anna"].pk)
    assert response.status_code == 503
    assert Booking.objects.get().status == Booking.Status.EXPIRED


def test_at_keeps_the_offset_on_the_fall_back_day(client, shop, settings):
    """On 31 Oct 2027 the 02:00 hour happens twice; each offset books its own instant."""
    settings.BOOKING_MAX_DAYS_AHEAD = 365
    for barber in (shop["anna"], shop["piotr"]):
        WorkingHours.objects.create(barber=barber, weekday=6, start=time(1), end=time(5))
    first = datetime.fromisoformat("2027-10-31T02:00:00+02:00")
    second = datetime.fromisoformat("2027-10-31T02:00:00+01:00")
    assert book(client, shop, barber=shop["anna"].pk, at=first).status_code == 302
    assert book(Browser(), shop, barber=shop["anna"].pk, at=second,
                phone="501000040").status_code == 302  # fmt: skip
    starts = sorted(Booking.objects.values_list("starts_at", flat=True))
    assert starts == [datetime(2027, 10, 31, 0, 0, tzinfo=UTC),
                      datetime(2027, 10, 31, 1, 0, tzinfo=UTC)]  # fmt: skip
