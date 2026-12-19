"""Staff panel: roles, two-factor login, the day view, visit outcomes, manual booking."""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.checks import run_checks
from django.core.management import call_command
from django.test import Client as Browser
from django.urls import reverse
from django.utils import timezone, translation

from apps.bookings.models import Booking, Client
from apps.catalog.models import Barber, BarberService, Service
from apps.notifications import sms
from apps.notifications.models import SmsMessage
from apps.staff import totp
from apps.staff.models import AccessLog, TOTPDevice

pytestmark = pytest.mark.django_db

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890"


@pytest.fixture(autouse=True)
def clean_outbox():
    sms.outbox.clear()
    yield
    sms.outbox.clear()


@pytest.fixture
def team(site):
    cut = Service.objects.create(name_pl="Strzyżenie", duration_min=60, price_pln=Decimal(90))
    owner = User.objects.create_user(
        "owner", "owner@barber.example", "pw-owner-12345", is_staff=True
    )
    owner.groups.add(Group.objects.get(name="owner"))
    anna_user = User.objects.create_user("anna", "anna@barber.example", "pw-anna-123456")
    piotr_user = User.objects.create_user("piotr", "", "pw-piotr-12345")
    anna = Barber.objects.create(display_name="Anna", user=anna_user, sort=1)
    piotr = Barber.objects.create(display_name="Piotr", user=piotr_user, sort=2)
    for barber in (anna, piotr):
        BarberService.objects.create(barber=barber, service=cut)
    return {"cut": cut, "owner": owner, "anna": anna, "piotr": piotr,
            "anna_user": anna_user, "piotr_user": piotr_user}  # fmt: skip


def make_booking(team, barber, start, status=Booking.Status.CONFIRMED, phone="+48500600700"):
    client, _ = Client.objects.get_or_create(phone=phone, defaults={"first_name": "Jan"})
    return Booking.objects.create(
        client=client, barber=barber, service=team["cut"], starts_at=start,
        ends_at=start + timedelta(hours=1), blocked_until=start + timedelta(hours=1),
        duration_min=60, price_pln=90, language="pl", status=status,
    )  # fmt: skip


def logged_in(user) -> Browser:
    browser = Browser()
    browser.force_login(user)
    return browser


def url(name, lang="pl", **kwargs):
    with translation.override(lang):
        return reverse(name, kwargs=kwargs or None)


def tomorrow_at(hour):
    local = timezone.localtime() + timedelta(days=1)
    return local.replace(hour=hour, minute=0, second=0, microsecond=0)


# --- TOTP -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("unix", "code"), [(59, "287082"), (1111111109, "081804"), (1234567890, "005924")]
)
def test_totp_matches_rfc_6238_vectors(unix, code):
    assert totp.code_at(RFC_SECRET, unix // 30) == code
    assert totp.verify(RFC_SECRET, code, last_step=0, now=unix) == unix // 30


def test_totp_window_and_replay():
    now = 1_700_000_000
    step = now // 30
    previous = totp.code_at(RFC_SECRET, step - 1)
    assert totp.verify(RFC_SECRET, previous, 0, now) == step - 1
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step - 2), 0, now) is None
    # A code at or before the last used step is refused (no replay).
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step), step, now) is None
    assert totp.verify(RFC_SECRET, "12345", 0, now) is None


def test_provisioning_uri():
    uri = totp.provisioning_uri("ABC", "anna", "Barber Shop")
    assert uri.startswith("otpauth://totp/Barber%20Shop%3Aanna?secret=ABC&issuer=Barber")


# --- Two-factor login ------------------------------------------------------------------


def test_second_factor_required_for_panel_and_admin(team, settings):
    settings.STAFF_REQUIRE_2FA = True
    browser = logged_in(team["owner"])
    for path in (url("staff:day"), "/admin/", "/dev/outbox/"):
        response = browser.get(path)
        assert response.status_code == 302, path
        assert response["Location"].startswith(url("staff:two_factor") + "?next=")

    setup = browser.get(url("staff:two_factor") + "?next=/admin/")
    assert "otpauth://" in setup.content.decode()
    secret = TOTPDevice.objects.get(user=team["owner"]).secret
    code = totp.code_at(secret, totp.current_step())
    response = browser.post(url("staff:two_factor"), {"code": code, "next": "/admin/"})
    assert response["Location"] == "/admin/"
    assert TOTPDevice.objects.get(user=team["owner"]).confirmed
    assert browser.get(url("staff:day")).status_code == 200
    assert browser.get("/admin/").status_code == 200


def test_confirmed_device_hides_the_secret_and_rejects_replay(team, settings):
    settings.STAFF_REQUIRE_2FA = True
    secret = totp.new_secret()
    step = totp.current_step()
    TOTPDevice.objects.create(user=team["owner"], secret=secret, confirmed=True, last_step=step)
    browser = logged_in(team["owner"])
    page = browser.get(url("staff:two_factor")).content.decode()
    assert secret not in page.replace(" ", "") and "otpauth" not in page
    response = browser.post(url("staff:two_factor"), {"code": totp.code_at(secret, step)})
    assert response.status_code == 400


def test_wrong_codes_log_out(team, settings):
    settings.STAFF_REQUIRE_2FA = True
    TOTPDevice.objects.create(user=team["owner"], secret=RFC_SECRET, confirmed=True)
    browser = logged_in(team["owner"])
    for _ in range(4):
        assert browser.post(url("staff:two_factor"), {"code": "000000"}).status_code == 400
    response = browser.post(url("staff:two_factor"), {"code": "000000"})
    assert response["Location"] == url("staff:login")
    assert "_auth_user_id" not in browser.session


def test_external_next_is_ignored(team, settings):
    settings.STAFF_REQUIRE_2FA = True
    browser = logged_in(team["owner"])
    browser.get(url("staff:two_factor"))
    secret = TOTPDevice.objects.get(user=team["owner"]).secret
    code = totp.code_at(secret, totp.current_step())
    response = browser.post(
        url("staff:two_factor"), {"code": code, "next": "https://evil.example/"}
    )
    assert response["Location"] == url("staff:day")


def test_reset_2fa_command(team, capsys):
    TOTPDevice.objects.create(user=team["owner"], secret="X", confirmed=True)
    call_command("reset_2fa", "owner")
    assert not TOTPDevice.objects.exists()
    assert "removed" in capsys.readouterr().out


def test_deploy_check_warns_without_2fa(settings):
    settings.STAFF_REQUIRE_2FA = False
    assert "staff.W001" in {m.id for m in run_checks(include_deployment_checks=True)}


def test_login_page(team):
    response = Browser().get(url("staff:day"))
    assert response.status_code == 302 and response["Location"].startswith(url("staff:login"))
    page = Browser().post(url("staff:login"), {"username": "anna", "password": "pw-anna-123456"})
    assert page["Location"] == url("staff:day")


# --- Roles and the day view ------------------------------------------------------------


def test_owner_sees_all_barbers_barber_only_self(team):
    make_booking(team, team["anna"], tomorrow_at(10), phone="+48500600701")
    make_booking(team, team["piotr"], tomorrow_at(11), phone="+48500600702")
    day = tomorrow_at(10).date().isoformat()
    owner_page = logged_in(team["owner"]).get(url("staff:day") + f"?date={day}").content.decode()
    assert "Anna" in owner_page and "Piotr" in owner_page
    anna_page = logged_in(team["anna_user"]).get(url("staff:day") + f"?date={day}")
    html = anna_page.content.decode()
    assert anna_page["X-Robots-Tag"] == "noindex, nofollow"
    assert "+48••••••701" in html and "••••••702" not in html and "Piotr" not in html
    assert "+48500600701" not in html and "+48500600702" not in html


def test_users_without_a_role_are_refused(team):
    nobody = User.objects.create_user("nobody", password="pw-nobody-1234")
    assert logged_in(nobody).get(url("staff:day")).status_code == 403
    team["anna"].is_active = False
    team["anna"].save()
    assert logged_in(team["anna_user"]).get(url("staff:day")).status_code == 403


def test_barber_cannot_touch_other_barbers_visits(team):
    booking = make_booking(team, team["piotr"], tomorrow_at(11))
    browser = logged_in(team["anna_user"])
    action = url("staff:booking_action", public_id=booking.public_id)
    for name in ("reveal", "cancel", "completed"):
        assert browser.post(action, {"action": name}).status_code == 404
    assert not AccessLog.objects.exists()


def test_reveal_phone_is_logged(team):
    booking = make_booking(team, team["anna"], tomorrow_at(10))
    browser = logged_in(team["anna_user"])
    response = browser.post(url("staff:booking_action", public_id=booking.public_id),
                            {"action": "reveal"})  # fmt: skip
    assert 'href="tel:+48500600700"' in response.content.decode()
    entry = AccessLog.objects.get()
    assert (entry.user, entry.client, entry.booking, entry.action) == (
        team["anna_user"], booking.client, booking, "reveal_phone")  # fmt: skip
    # Reloading the day does not show the number again.
    day = browser.get(url("staff:day") + f"?date={tomorrow_at(10).date().isoformat()}")
    assert "+48500600700" not in day.content.decode()


def test_mark_visit_only_after_it_started(team):
    future = make_booking(team, team["anna"], tomorrow_at(10))
    browser = logged_in(team["anna_user"])
    action = url("staff:booking_action", public_id=future.public_id)
    assert browser.post(action, {"action": "completed"}).status_code == 409
    past_start = timezone.now().replace(microsecond=0) - timedelta(hours=3)
    past = make_booking(team, team["anna"], past_start, phone="+48500600703")
    response = browser.post(url("staff:booking_action", public_id=past.public_id),
                            {"action": "completed"})  # fmt: skip
    assert response.status_code == 302
    past.refresh_from_db()
    assert past.status == "completed" and past.client.last_visit_at == past_start
    browser.post(url("staff:booking_action", public_id=past.public_id), {"action": "no_show"})
    past.refresh_from_db()
    assert past.status == "no_show"


def test_shop_cancels_and_tells_the_client(team):
    booking = make_booking(team, team["anna"], tomorrow_at(10))
    browser = logged_in(team["owner"])
    action = url("staff:booking_action", public_id=booking.public_id)
    assert browser.post(action, {"action": "cancel", "notify": "on"}).status_code == 302
    booking.refresh_from_db()
    assert booking.status == "cancelled" and booking.cancelled_by == "staff"
    assert "we had to cancel" in sms.outbox[-1][1] or "musielismy odwolac" in sms.outbox[-1][1]
    other = make_booking(team, team["anna"], tomorrow_at(12), phone="+48500600704")
    browser.post(url("staff:booking_action", public_id=other.public_id), {"action": "cancel"})
    assert len(sms.outbox) == 1  # not told when unticked


# --- Manual booking ----------------------------------------------------------------------


def staff_form(team, **overrides):
    start = tomorrow_at(10)
    data = {
        "barber": team["anna"].pk,
        "service": team["cut"].pk,
        "date": start.date().isoformat(),
        "time": "10:00",
        "first_name": "Ola",
        "phone": "501 222 333",
        "email": "",
        "language": "pl",
        "notify": "on",
    }
    return {**data, **overrides}


def test_staff_books_by_phone(team):
    browser = logged_in(team["owner"])
    response = browser.post(url("staff:new_booking"), staff_form(team))
    assert response.status_code == 302
    booking = Booking.objects.get()
    assert booking.status == "confirmed" and booking.source == "staff"
    assert booking.created_by == team["owner"] and booking.manage_token_hash
    assert timezone.localtime(booking.starts_at).hour == 10
    assert "/pl/rezerwacja/wizyta/" in sms.outbox[-1][1]
    # The shop is not emailed about its own entry; only Anna hears the owner booked for her.
    assert [m.to for m in mail.outbox] == [["anna@barber.example"]]
    assert "+48••••••333" in mail.outbox[0].body and "501222333" not in mail.outbox[0].body
    # Overlap is refused; another barber at the same time is fine.
    again = browser.post(url("staff:new_booking"), staff_form(team, phone="501222334"))
    assert again.status_code == 409
    assert browser.post(url("staff:new_booking"), staff_form(
        team, barber=team["piotr"].pk, phone="501222334")).status_code == 302  # fmt: skip


def test_staff_may_enter_foreign_numbers_and_skip_sms(team):
    browser = logged_in(team["owner"])
    response = browser.post(url("staff:new_booking"),
                            staff_form(team, phone="+44 7700 900123", notify=""))  # fmt: skip
    assert response.status_code == 302
    assert Booking.objects.get().client.phone == "+447700900123"
    assert not sms.outbox


def test_barber_can_only_book_for_themselves(team):
    browser = logged_in(team["anna_user"])
    form = browser.get(url("staff:new_booking")).content.decode()
    assert "Piotr" not in form
    response = browser.post(url("staff:new_booking"), staff_form(team, barber=team["piotr"].pk))
    assert response.status_code == 400 and not Booking.objects.exists()


def test_existing_client_keeps_their_details(team):
    Client.objects.create(phone="+48501222333", first_name="Aleksandra", email="ola@example.pl")
    form = staff_form(team, first_name="Ola", email="x@example.pl")
    logged_in(team["owner"]).post(url("staff:new_booking"), form)
    client = Client.objects.get()
    assert (client.first_name, client.email) == ("Aleksandra", "ola@example.pl")


# --- Notifications and admin ---------------------------------------------------------


def test_barber_gets_email_about_own_online_booking(team):
    from apps.bookings.notify import staff_recipients

    booking = make_booking(team, team["anna"], tomorrow_at(10))
    assert staff_recipients(booking) == ["owner@barber.example", "anna@barber.example"]
    other = make_booking(team, team["piotr"], tomorrow_at(10), phone="+48500600709")
    assert staff_recipients(other) == ["owner@barber.example"]  # Piotr has no email


def test_client_admin_logs_access_and_masks_list(team):
    client = Client.objects.create(phone="+48500600711", first_name="Jan")
    root = User.objects.create_superuser("root", "root@example.pl", "x" * 12)
    browser = logged_in(root)
    listing = browser.get("/admin/bookings/client/").content.decode()
    assert "+48••••••711" in listing and "+48500600711" not in listing
    assert not AccessLog.objects.exists()
    browser.get(f"/admin/bookings/client/{client.pk}/change/")
    assert AccessLog.objects.get().action == "view_client"


def test_bookings_cannot_be_deleted_in_admin(team):
    booking = make_booking(team, team["anna"], tomorrow_at(10))
    root = User.objects.create_superuser("root", "root@example.pl", "x" * 12)
    response = logged_in(root).get(f"/admin/bookings/booking/{booking.pk}/delete/")
    assert response.status_code == 403


def test_staff_pages_are_translated(team):
    assert url("staff:day") == "/pl/personel/"
    assert url("staff:day", "en") == "/en/staff/"
    page = logged_in(team["owner"]).get(url("staff:day")).content.decode()
    assert re.search(r"Nowa wizyta", page)


def test_sms_log_counts_staff_messages(team):
    logged_in(team["owner"]).post(url("staff:new_booking"), staff_form(team))
    assert SmsMessage.objects.get().kind == "confirmation"


def test_new_visit_form_prefills_the_day_in_iso_format(team):
    page = logged_in(team["owner"]).get(url("staff:new_booking") + "?date=2027-03-05")
    assert 'value="2027-03-05"' in page.content.decode()


# --- Review fixes ----------------------------------------------------------------------


def test_lockout_survives_logging_in_again(team, settings):
    settings.STAFF_REQUIRE_2FA = True
    TOTPDevice.objects.create(user=team["owner"], secret=RFC_SECRET, confirmed=True)
    browser = logged_in(team["owner"])
    for _ in range(5):
        browser.post(url("staff:two_factor"), {"code": "000000"})
    device = TOTPDevice.objects.get()
    assert device.locked_until and device.locked_until > timezone.now()
    browser = logged_in(team["owner"])
    good = totp.code_at(RFC_SECRET, totp.current_step())
    response = browser.post(url("staff:two_factor"), {"code": good})
    assert response.status_code == 400 and "15" in response.content.decode()
    assert browser.get(url("staff:day")).status_code == 302


def test_removing_the_device_ends_open_sessions(team, settings):
    settings.STAFF_REQUIRE_2FA = True
    browser = logged_in(team["owner"])
    browser.get(url("staff:two_factor"))
    secret = TOTPDevice.objects.get().secret
    browser.post(url("staff:two_factor"), {"code": totp.code_at(secret, totp.current_step())})
    assert browser.get(url("staff:day")).status_code == 200
    call_command("reset_2fa", "owner")
    response = browser.get(url("staff:day"))
    assert response.status_code == 302
    assert response["Location"].startswith(url("staff:two_factor"))


def test_interrupted_post_returns_to_the_day(team, settings):
    settings.STAFF_REQUIRE_2FA = True
    response = logged_in(team["owner"]).post(url("staff:new_booking"), staff_form(team))
    assert response["Location"] == url("staff:two_factor") + "?next=" + url("staff:day")


def test_booking_admin_audit_fields_are_read_only(team):
    from apps.bookings.admin import BookingAdmin

    for name in ("source", "created_by", "cancelled_by"):
        assert name in BookingAdmin.readonly_fields


def test_barber_hears_when_owner_cancels(team):
    booking = make_booking(team, team["anna"], tomorrow_at(10))
    logged_in(team["owner"]).post(
        url("staff:booking_action", public_id=booking.public_id), {"action": "cancel"}
    )
    assert [m.to for m in mail.outbox] == [["anna@barber.example"]]
    mail.outbox.clear()
    other = make_booking(team, team["anna"], tomorrow_at(12), phone="+48500600704")
    logged_in(team["anna_user"]).post(
        url("staff:booking_action", public_id=other.public_id), {"action": "cancel"}
    )
    assert not mail.outbox  # her own action


def test_foreign_number_with_brackets_and_bad_number_message(team):
    browser = logged_in(team["owner"])
    ok = browser.post(url("staff:new_booking"), staff_form(team, phone="+44 (20) 7946-0958"))
    assert ok.status_code == 302
    assert Booking.objects.get().client.phone == "+442079460958"
    bad = browser.post(url("staff:new_booking"), staff_form(team, phone="12", time="12:00"))
    assert bad.status_code == 400 and "+44" in bad.content.decode()


def test_staff_booking_uses_chosen_language(team):
    logged_in(team["owner"]).post(
        url("staff:new_booking"), staff_form(team, language="en", phone="+44 7700 900123")
    )
    booking = Booking.objects.get()
    assert booking.language == "en" and booking.client.language == "en"
    assert "/en/" in sms.outbox[-1][1]


def test_staff_booking_date_limits_and_past_visits(team):
    browser = logged_in(team["owner"])
    far = (timezone.localdate() + timedelta(days=400)).isoformat()
    assert browser.post(url("staff:new_booking"), staff_form(team, date=far)).status_code == 400
    past = (timezone.localdate() - timedelta(days=3)).isoformat()
    response = browser.post(url("staff:new_booking"), staff_form(team, date=past))
    assert response.status_code == 302
    assert not sms.outbox  # no message about a visit that already happened


def test_owner_sees_visits_of_a_deactivated_barber(team):
    booking = make_booking(team, team["anna"], tomorrow_at(10))
    team["anna"].is_active = False
    team["anna"].save()
    browser = logged_in(team["owner"])
    day = browser.get(url("staff:day") + f"?date={tomorrow_at(10).date().isoformat()}")
    assert "Anna" in day.content.decode()
    action = url("staff:booking_action", public_id=booking.public_id)
    assert browser.post(action, {"action": "cancel"}).status_code == 302


def test_day_links_work_after_revealing_a_phone(team):
    booking = make_booking(team, team["anna"], tomorrow_at(10))
    browser = logged_in(team["anna_user"])
    page = browser.post(url("staff:booking_action", public_id=booking.public_id),
                        {"action": "reveal"}).content.decode()  # fmt: skip
    day = url("staff:day")
    assert f'href="{day}?date=' in page and f'action="{day}"' in page
    assert 'href="?' not in page


def test_no_show_after_completed_resets_last_visit(team):
    start = timezone.now().replace(microsecond=0) - timedelta(hours=3)
    booking = make_booking(team, team["anna"], start)
    browser = logged_in(team["anna_user"])
    action = url("staff:booking_action", public_id=booking.public_id)
    browser.post(action, {"action": "completed"})
    browser.post(action, {"action": "no_show"})
    assert Client.objects.get().last_visit_at is None


def test_login_page_shows_the_shop_name(team):
    page = Browser().get(url("staff:login")).content.decode()
    assert "Test Barber" in page and ">testserver<" not in page
