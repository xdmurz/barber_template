"""Stage 5: reminders, retention, export and erasure, delivery reports, media cleanup."""

import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.test import Client as Browser
from django.utils import timezone

from apps.bookings.models import Booking, Client
from apps.bookings.reminders import send_reminders
from apps.bookings.services import RateLimited, check_sms_limits
from apps.catalog.models import Barber, BarberService, Service
from apps.notifications import sms
from apps.notifications.models import SmsMessage
from apps.privacy.models import Consent
from apps.privacy.retention import (
    HasUpcomingVisits,
    anonymize_client,
    apply_retention,
    export_client,
)
from apps.staff.models import AccessLog
from apps.verification.models import PhoneVerification

pytestmark = pytest.mark.django_db

NOW = timezone.now().replace(microsecond=0)


@pytest.fixture(autouse=True)
def clean_outbox():
    sms.outbox.clear()
    yield
    sms.outbox.clear()


@pytest.fixture
def shop(site):
    cut = Service.objects.create(name_pl="Strzyżenie", duration_min=60, price_pln=Decimal(90))
    anna = Barber.objects.create(display_name="Anna")
    BarberService.objects.create(barber=anna, service=cut)
    return {"cut": cut, "anna": anna}


def book(shop, start, *, phone="+48500600700", status=Booking.Status.CONFIRMED,
         confirmed_at=None, created_at=None, language="pl"):  # fmt: skip
    client, _ = Client.objects.get_or_create(
        phone=phone, defaults={"first_name": "Jan", "created_at": created_at or NOW}
    )
    return Booking.objects.create(
        client=client, barber=shop["anna"], service=shop["cut"], starts_at=start,
        ends_at=start + timedelta(hours=1), blocked_until=start + timedelta(hours=1),
        duration_min=60, price_pln=90, language=language, status=status,
        created_at=created_at or NOW - timedelta(days=3),
        confirmed_at=confirmed_at or (created_at or NOW - timedelta(days=3)),
    )  # fmt: skip


# --- Reminders ---------------------------------------------------------------------------


def test_24h_then_2h_reminder_each_once(shop):
    booking = book(shop, NOW + timedelta(hours=23))
    assert send_reminders(NOW)["sent"] == 1
    assert "przypomnienie" in sms.outbox[-1][1].lower()
    assert send_reminders(NOW + timedelta(minutes=5))["sent"] == 0  # not twice
    assert send_reminders(NOW + timedelta(hours=21, minutes=1))["sent"] == 1  # 2 h before
    assert send_reminders(NOW + timedelta(hours=22))["sent"] == 0
    booking.refresh_from_db()
    assert booking.last_reminder_min == 120
    assert SmsMessage.objects.filter(kind="reminder").count() == 2


def test_late_cron_sends_only_the_nearest_reminder(shop):
    book(shop, NOW + timedelta(minutes=90))
    assert send_reminders(NOW)["sent"] == 1
    assert send_reminders(NOW + timedelta(minutes=1))["sent"] == 0


def test_no_reminder_that_fell_due_before_booking(shop):
    # Booked 5 h ahead: the 24 h reminder is skipped, the 2 h one is sent.
    booking = book(shop, NOW + timedelta(hours=5), created_at=NOW - timedelta(minutes=1))
    result = send_reminders(NOW)
    assert result == {"sent": 0, "skipped": 1, "failed": 0} and not sms.outbox
    assert send_reminders(booking.starts_at - timedelta(minutes=119))["sent"] == 1


def test_no_reminders_for_cancelled_or_past_visits(shop):
    book(shop, NOW + timedelta(hours=2), status=Booking.Status.CANCELLED)
    book(shop, NOW - timedelta(minutes=10), phone="+48500600701")
    book(shop, NOW + timedelta(hours=1), status=Booking.Status.PENDING, phone="+48500600702")
    assert send_reminders(NOW)["sent"] == 0


def test_reminder_language_and_shop_phone(shop):
    book(shop, NOW + timedelta(hours=2), language="en", phone="+48500600703")
    send_reminders(NOW)
    text = sms.outbox[-1][1]
    assert "reminder of your visit" in text and "+48500600700" in text  # shop phone


def test_reminders_can_be_turned_off(shop, settings):
    settings.BOOKING_REMINDERS_MIN = []
    book(shop, NOW + timedelta(hours=2))
    assert send_reminders(NOW)["sent"] == 0


def test_failed_reminder_is_not_retried(shop, settings):
    settings.SMS_BACKEND = "tests.test_booking_flow.FailingBackend"
    book(shop, NOW + timedelta(hours=2))
    assert send_reminders(NOW)["failed"] == 1
    assert send_reminders(NOW + timedelta(minutes=5))["failed"] == 0


def test_reminders_do_not_use_up_the_daily_cap(shop, settings):
    settings.SMS_DAILY_CAP = 2
    for i in range(3):
        SmsMessage.objects.create(phone=f"+4850060071{i}", body="x", kind="reminder",
                                  backend="locmem", created_at=NOW)  # fmt: skip
    check_sms_limits("+48500600799", NOW)  # still allowed
    SmsMessage.objects.create(phone="+48500600720", body="x", kind="code", backend="locmem",
                              created_at=NOW)  # fmt: skip
    SmsMessage.objects.create(phone="+48500600721", body="x", kind="code", backend="locmem",
                              created_at=NOW)  # fmt: skip
    with pytest.raises(RateLimited):
        check_sms_limits("+48500600799", NOW)


def test_send_reminders_command(shop):
    book(shop, NOW + timedelta(hours=2))
    out = StringIO()
    call_command("send_reminders", stdout=out)
    assert "sent: 1" in out.getvalue()


# --- Retention and erasure ---------------------------------------------------------------


def old(days):
    return NOW - timedelta(days=days)


def test_retention_anonymizes_inactive_clients_only(shop):
    gone = book(shop, old(800), created_at=old(810))
    PhoneVerification.objects.create(booking=gone, phone=gone.client.phone, code_hash="x",
                                     expires_at=old(810))  # fmt: skip
    Consent.objects.create(client=gone.client, booking=gone, kind="booking", text_version="v1")
    SmsMessage.objects.create(phone=gone.client.phone, body="hi Jan", kind="confirmation",
                              backend="locmem", created_at=old(1))  # fmt: skip
    gone.manage_token_hash = "a" * 64
    gone.ip_hash = "b" * 64
    gone.save()
    recent = book(shop, old(30), phone="+48500600701", created_at=old(900))

    result = apply_retention(NOW)
    assert result["clients_anonymized"] == 1

    client = Client.objects.get(pk=gone.client_id)
    assert client.anonymized_at and client.first_name == "" and client.email == ""
    assert client.phone == f"anon-{client.pk}"
    assert str(client).endswith(str(client.pk)) and "Jan" not in str(client)
    gone.refresh_from_db()
    assert gone.manage_token_hash is None and gone.ip_hash == ""
    assert gone.status == "confirmed" and gone.price_pln == 90  # statistics stay
    assert not PhoneVerification.objects.exists()
    assert not Consent.objects.exists()
    assert not SmsMessage.objects.exists()
    assert Client.objects.get(pk=recent.client_id).anonymized_at is None
    assert apply_retention(NOW)["clients_anonymized"] == 0  # idempotent


def test_retention_keeps_clients_with_upcoming_visits(shop):
    book(shop, NOW + timedelta(days=3), created_at=old(900))
    assert apply_retention(NOW)["clients_anonymized"] == 0


def test_retention_deletes_old_logs(shop):
    booking = book(shop, old(40), created_at=old(41))
    PhoneVerification.objects.create(booking=booking, phone=booking.client.phone,
                                     code_hash="x", expires_at=old(41))  # fmt: skip
    pending = book(shop, NOW + timedelta(hours=5), phone="+48500600701",
                   status=Booking.Status.PENDING, created_at=old(40))  # fmt: skip
    PhoneVerification.objects.create(booking=pending, phone=pending.client.phone,
                                     code_hash="x", expires_at=old(40))  # fmt: skip
    SmsMessage.objects.create(phone="+48500600700", body="x", kind="code", backend="locmem",
                              created_at=old(91))  # fmt: skip
    SmsMessage.objects.create(phone="+48500600700", body="y", kind="code", backend="locmem",
                              created_at=old(89))  # fmt: skip
    staff = User.objects.create_user("s")
    AccessLog.objects.create(user=staff, action="view_client", at=old(800))
    AccessLog.objects.create(user=staff, action="view_client", at=old(10))

    assert apply_retention(NOW, dry_run=True) == {
        "clients_anonymized": 0, "sms_deleted": 1, "verifications_deleted": 1,
        "access_log_deleted": 1, "login_failures_deleted": 0}  # fmt: skip
    assert SmsMessage.objects.count() == 2  # dry run changed nothing
    apply_retention(NOW)
    assert list(SmsMessage.objects.values_list("body", flat=True)) == ["y"]
    assert list(PhoneVerification.objects.values_list("booking", flat=True)) == [pending.pk]
    assert AccessLog.objects.count() == 1


def test_verify_page_is_gone_with_its_code_record(shop):
    booking = book(shop, old(40))
    assert Browser().get(f"/pl/rezerwacja/kod/{booking.public_id}/").status_code == 404


def test_erasure_refused_with_upcoming_visit(shop):
    booking = book(shop, NOW + timedelta(days=1))
    with pytest.raises(HasUpcomingVisits):
        anonymize_client(booking.client)


def test_export_contains_everything_stored(shop):
    booking = book(shop, old(5))
    Consent.objects.create(client=booking.client, booking=booking, kind="booking",
                           text_version="v1")  # fmt: skip
    SmsMessage.objects.create(phone=booking.client.phone, body="hello", kind="confirmation",
                              backend="locmem")  # fmt: skip
    data = export_client(booking.client)
    assert data["client"]["phone"] == "+48500600700"
    assert data["bookings"][0]["id"] == str(booking.public_id)
    assert data["consents"][0]["text_version"] == "v1"
    assert data["sms"][0]["text"] == "hello"
    json.dumps(data)


def test_admin_export_and_erase_are_logged(shop):
    booking = book(shop, old(5))
    client = booking.client
    root = User.objects.create_superuser("root", "root@example.pl", "x" * 12)
    browser = Browser()
    browser.force_login(root)
    url = "/admin/bookings/client/"
    response = browser.post(url, {"action": "export_data", "_selected_action": [client.pk]})
    assert response["Content-Disposition"] == f'attachment; filename="client-{client.pk}.json"'
    assert json.loads(response.content)["client"]["first_name"] == "Jan"

    confirm = browser.post(url, {"action": "erase_data", "_selected_action": [client.pk]})
    assert confirm.status_code == 200 and "Jan" in confirm.content.decode()
    client.refresh_from_db()
    assert client.anonymized_at is None  # nothing happens before confirming
    browser.post(url, {"action": "erase_data", "_selected_action": [client.pk],
                       "confirm": "yes"})  # fmt: skip
    client.refresh_from_db()
    assert client.anonymized_at is not None
    actions = list(AccessLog.objects.order_by("at", "id").values_list("action", flat=True))
    assert actions == ["export", "erase"]
    # The erased record is read-only and opening it is not logged as personal data access.
    page = browser.get(f"{url}{client.pk}/change/")
    assert page.status_code == 200
    assert AccessLog.objects.count() == 2


def test_staff_day_shows_erased_clients_without_reveal(shop):
    booking = book(shop, old(1), created_at=old(2))
    anonymize_client(booking.client)
    root = User.objects.create_superuser("root", "root@example.pl", "x" * 12)
    browser = Browser()
    browser.force_login(root)
    day = timezone.localtime(booking.starts_at).date().isoformat()
    page = browser.get(f"/pl/personel/?date={day}").content.decode()
    assert "dane usunięte" in page and "Pokaż telefon" not in page
    assert "anon-" not in page and "•-" not in page
    response = browser.post(f"/pl/personel/wizyta/{booking.public_id}/", {"action": "reveal"})
    assert response.status_code == 404


# --- Delivery reports ---------------------------------------------------------------------

TOKEN = "t" * 32


def test_delivery_report_updates_status(settings):
    settings.SMSAPI_CALLBACK_TOKEN = TOKEN
    a = SmsMessage.objects.create(phone="+48500600700", body="a", kind="code", backend="smsapi",
                                  status="sent", provider_id="ID1")  # fmt: skip
    b = SmsMessage.objects.create(phone="+48500600701", body="b", kind="code", backend="smsapi",
                                  status="sent", provider_id="ID2")  # fmt: skip
    response = Browser().get(
        f"/sms/delivery/{TOKEN}/",
        {"MsgId": "ID1,ID2,NOPE", "status": "404,406,404", "donedate": "1631525653,,x"},
    )
    assert response.status_code == 200 and response.content == b"OK"
    a.refresh_from_db()
    b.refresh_from_db()
    assert (a.status, a.delivery_code) == ("delivered", 404)
    assert a.delivery_at.year == 2021
    assert (b.status, b.delivery_code, b.delivery_at) == ("undelivered", 406, None)
    # A late interim report does not undo a final one.
    Browser().get(f"/sms/delivery/{TOKEN}/", {"MsgId": "ID1", "status": "403"})
    a.refresh_from_db()
    assert (a.status, a.delivery_code) == ("delivered", 404)


def test_interim_report_keeps_status(settings):
    settings.SMSAPI_CALLBACK_TOKEN = TOKEN
    m = SmsMessage.objects.create(phone="+48500600700", body="a", kind="code", backend="smsapi",
                                  status="sent", provider_id="ID1")  # fmt: skip
    Browser().get(f"/sms/delivery/{TOKEN}/", {"MsgId": "ID1", "status": "410"})
    m.refresh_from_db()
    assert (m.status, m.delivery_code) == ("sent", 410)


def test_delivery_report_needs_the_token(settings):
    settings.SMSAPI_CALLBACK_TOKEN = ""
    assert Browser().get("/sms/delivery/anything/").status_code == 404
    settings.SMSAPI_CALLBACK_TOKEN = TOKEN
    assert Browser().get("/sms/delivery/wrong-token-wrong-token-wrong/").status_code == 404
    assert Browser().post(f"/sms/delivery/{TOKEN}/").status_code == 405


def test_smsapi_request_carries_notify_url(settings, monkeypatch):
    from urllib.parse import parse_qs

    settings.SMSAPI_TOKEN = "secret"
    settings.SMSAPI_CALLBACK_TOKEN = TOKEN
    sent = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"list": [{"id": "X1"}]}'

    def fake_urlopen(request, timeout):
        sent.update(parse_qs(request.data.decode()))
        return Response()

    monkeypatch.setattr(sms, "urlopen", fake_urlopen)
    assert sms.SmsapiBackend().send("+48500600700", "hi") == "X1"
    assert sent["notify_url"] == [f"https://barber.example/sms/delivery/{TOKEN}/"]


def test_short_callback_token_is_an_error(settings):
    from django.core.checks import run_checks

    settings.SMSAPI_CALLBACK_TOKEN = "short"
    assert "notifications.E003" in {m.id for m in run_checks()}


# --- Media cleanup ------------------------------------------------------------------------


def test_cleanup_media_deletes_only_orphans(site):
    kept = site.hero_image.name
    orphan = default_storage.save("gallery/orphan.webp", ContentFile(b"x"))
    outside = default_storage.save("other/keep.webp", ContentFile(b"x"))
    out = StringIO()
    call_command("cleanup_media", "--min-age", "0", "--dry-run", stdout=out)
    assert f"would delete {orphan}" in out.getvalue()
    assert default_storage.exists(orphan)
    call_command("cleanup_media", "--min-age", "0", stdout=StringIO())
    assert not default_storage.exists(orphan)
    assert default_storage.exists(kept) and default_storage.exists(outside)
    young = default_storage.save("gallery/young.webp", ContentFile(b"x"))
    call_command("cleanup_media", stdout=StringIO())  # default: older than 24 h only
    assert default_storage.exists(young)


def test_client_can_opt_out_of_reminders(shop):
    booking = book(shop, NOW + timedelta(hours=2))
    Client.objects.filter(pk=booking.client_id).update(no_reminders=True)
    assert send_reminders(NOW)["sent"] == 0


# --- Review round 1 fixes -----------------------------------------------------------------


def test_anonymization_cleans_admin_history_and_old_number_sms(shop):
    from django.contrib.admin.models import CHANGE, LogEntry
    from django.contrib.contenttypes.models import ContentType

    booking = book(shop, old(5))
    client = booking.client
    staff = User.objects.create_user("s")
    LogEntry.objects.log_actions(staff.pk, [client], CHANGE, change_message="[]")
    assert "Jan" in LogEntry.objects.get().object_repr
    SmsMessage.objects.create(phone="+48600000001", body="old number", kind="confirmation",
                              backend="locmem", booking=booking)  # fmt: skip
    anonymize_client(client)
    entry = LogEntry.objects.get(content_type=ContentType.objects.get_for_model(Client))
    assert "Jan" not in entry.object_repr and "•" not in entry.object_repr
    assert not SmsMessage.objects.exists()


def test_export_is_complete_and_in_client_language(shop):
    shop["cut"].name_en = "Haircut"
    shop["cut"].save()
    booking = book(shop, old(5))
    Client.objects.filter(pk=booking.client_id).update(language="en", no_reminders=True)
    PhoneVerification.objects.create(booking=booking, phone="+48500600700", code_hash="x",
                                     expires_at=old(5), first_name="Jan")  # fmt: skip
    staff = User.objects.create_user("s")
    AccessLog.objects.create(user=staff, client=booking.client, action="reveal_phone")
    SmsMessage.objects.create(phone="+48600000001", body="old", kind="confirmation",
                              backend="locmem", booking=booking)  # fmt: skip
    data = export_client(Client.objects.get())
    assert data["bookings"][0]["service"] == "Haircut"
    assert data["client"]["no_sms_reminders"] is True
    assert data["phone_verifications"][0]["first_name"] == "Jan"
    assert data["staff_access"] == [{"action": "reveal_phone", "at": data["staff_access"][0]["at"]}]
    assert "s" not in {str(v) for v in data["staff_access"][0].values()}
    assert data["sms"][0]["phone"] == "+48600000001"


def test_export_needs_change_permission(shop):
    from django.contrib.auth.models import Permission

    book(shop, old(5))
    viewer = User.objects.create_user("viewer", password="x" * 12, is_staff=True)
    viewer.user_permissions.add(Permission.objects.get(codename="view_client"))
    browser = Browser()
    browser.force_login(viewer)
    page = browser.get("/admin/bookings/client/").content.decode()
    assert "export_data" not in page and "erase_data" not in page
    response = browser.post("/admin/bookings/client/", {
        "action": "export_data", "_selected_action": [Client.objects.get().pk]})  # fmt: skip
    assert response.get("Content-Disposition") is None


def test_anonymized_client_page_is_read_only(shop):
    booking = book(shop, old(5))
    anonymize_client(booking.client)
    root = User.objects.create_superuser("root", "root@example.pl", "x" * 12)
    browser = Browser()
    browser.force_login(root)
    url = f"/admin/bookings/client/{booking.client_id}/change/"
    assert 'name="first_name"' not in browser.get(url).content.decode()
    browser.post(url, {"first_name": "Jan", "phone": "+48500600700", "language": "pl"})
    assert Client.objects.get().first_name == ""


def test_new_booking_after_anonymization_gets_a_new_client(shop):
    from apps.bookings.services import client_for_booking

    booking = book(shop, old(5))
    anonymize_client(booking.client)
    client, created = client_for_booking("+48500600700", {"first_name": "Jan"})
    assert created and client.pk != booking.client_id and client.anonymized_at is None


def test_reminder_claim_lost_to_another_run(shop, monkeypatch):
    from apps.bookings import reminders

    booking = book(shop, NOW + timedelta(hours=2))
    original = reminders.due_offset

    def racing(b, offsets, now):
        Booking.objects.filter(pk=b.pk).update(last_reminder_min=120)  # the other run won
        return original(b, offsets, now)

    monkeypatch.setattr(reminders, "due_offset", racing)
    assert send_reminders(NOW)["sent"] == 0 and not sms.outbox
    booking.refresh_from_db()
    assert booking.last_reminder_min == 120


def test_delivery_report_with_uneven_lists(settings):
    settings.SMSAPI_CALLBACK_TOKEN = TOKEN
    for i in (1, 2):
        SmsMessage.objects.create(phone="+48500600700", body="a", kind="code", backend="smsapi",
                                  status="sent", provider_id=f"ID{i}")  # fmt: skip
    response = Browser().get(f"/sms/delivery/{TOKEN}/", {"MsgId": "ID1,ID2", "status": "404"})
    assert response.content == b"OK"
    statuses = dict(SmsMessage.objects.values_list("provider_id", "status"))
    assert statuses == {"ID1": "delivered", "ID2": "sent"}


def test_clients_cannot_be_deleted_in_admin(shop):
    client = Client.objects.create(phone="+48500600799", first_name="Ewa")
    root = User.objects.create_superuser("root", "root@example.pl", "x" * 12)
    browser = Browser()
    browser.force_login(root)
    assert browser.get(f"/admin/bookings/client/{client.pk}/delete/").status_code == 403
    page = browser.get("/admin/bookings/client/").content.decode()
    assert "delete_selected" not in page and "erase_data" in page


def test_client_deleted_meanwhile_is_recreated(shop, monkeypatch):
    from apps.bookings import services

    real = Client.objects.get_or_create
    calls = []

    def flaky(**kwargs):
        client, created = real(**kwargs)
        if not calls:
            calls.append(1)
            Client.objects.filter(pk=client.pk).delete()  # expire_holds won the race
        return client, created

    monkeypatch.setattr(Client.objects, "get_or_create", flaky)
    client, _created = services.client_for_booking("+48500600798", {"first_name": "Ola"})
    assert Client.objects.filter(pk=client.pk).exists()
