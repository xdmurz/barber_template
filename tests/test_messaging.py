"""Phones, SMS backends, iCalendar, codes, the dev outbox and the test-send commands."""

import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from unittest import mock
from urllib.error import HTTPError, URLError

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.checks import run_checks
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import Client as Browser

from apps.core.phone import mask_phone, normalize_phone
from apps.notifications import ics, sms
from apps.notifications.models import SmsMessage
from apps.verification import codes

pytestmark = pytest.mark.django_db

FULLWIDTH = {ord(d): 0xFF10 + int(d) for d in "0123456789"}


@pytest.fixture(autouse=True)
def clean_outbox():
    sms.outbox.clear()
    yield
    sms.outbox.clear()


# --- Phones ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("500600700", "+48500600700"),
        ("500 600 700", "+48500600700"),
        ("+48 500-600-700", "+48500600700"),
        ("0048500600700", "+48500600700"),
        ("(+48) 500.600.700", "+48500600700"),
    ],
)
def test_normalize_polish_numbers(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "12345",
        "+48 500 600 70",
        "+48 500 600 7000",
        "phone",
        "500600700".translate(FULLWIDTH),  # non-ASCII digits
    ],
)
def test_invalid_numbers(raw):
    with pytest.raises(ValidationError) as exc:
        normalize_phone(raw)
    assert exc.value.code == "invalid"


def test_foreign_numbers_need_an_allowed_prefix(settings):
    with pytest.raises(ValidationError) as exc:
        normalize_phone("+447700900123")
    assert exc.value.code == "country"
    settings.BOOKING_PHONE_PREFIXES = ["+48", "+44"]
    assert normalize_phone("+447700900123") == "+447700900123"


def test_mask_phone():
    assert mask_phone("+48500600700") == "+48••••••700"
    assert mask_phone("123") == "•••"


# --- SMS --------------------------------------------------------------------------------


def test_sms_text_drops_polish_letters(settings):
    settings.SMS_ASCII_ONLY = True
    assert sms.sms_text("Zażółć gęślą jaźń – Łódź\n  ok ") == "Zazolc gesla jazn - Lodz ok"
    settings.SMS_ASCII_ONLY = False
    assert sms.sms_text("Łódź") == "Łódź"


def test_send_sms_logs_message():
    message = sms.send_sms("+48500600700", "Kod 123456", kind=SmsMessage.Kind.CODE, secret="123456")
    assert message.status == SmsMessage.Status.SENT
    assert message.body == "Kod 123456"  # development backends keep the code readable
    assert sms.outbox == [("+48500600700", "Kod 123456")]


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def smsapi_reply(payload):
    return mock.patch("apps.notifications.sms.urlopen", return_value=FakeResponse(
        json.dumps(payload).encode()))  # fmt: skip


@pytest.fixture
def smsapi(settings):
    settings.SMS_BACKEND = "smsapi"
    settings.SMSAPI_TOKEN = "secret-token"
    settings.SMSAPI_SENDER = "Barber"
    settings.SMSAPI_TEST = True
    return settings


def test_smsapi_request_and_masked_code(smsapi):
    with smsapi_reply({"count": 1, "list": [{"id": "abc123", "status": "QUEUE"}]}) as urlopen:
        message = sms.send_sms("+48500600700", "Kod 123456", kind="code", secret="123456")
    request = urlopen.call_args.args[0]
    assert request.full_url == "https://api.smsapi.pl/sms.do"
    assert request.get_header("Authorization") == "Bearer secret-token"
    body = request.data.decode()
    assert "to=48500600700" in body and "from=Barber" in body and "test=1" in body
    assert "format=json" in body
    assert urlopen.call_args.kwargs["timeout"] == 10
    assert message.provider_id == "abc123" and message.status == "sent"
    # With a real provider the code is not stored in the log.
    assert message.body == "Kod ••••••"


@pytest.mark.parametrize(
    "failure",
    [
        {"return_value": FakeResponse(b'{"error": 101, "message": "Authorization failed"}')},
        {"return_value": FakeResponse(b"not json")},
        {"return_value": FakeResponse(b'{"list": []}')},
        {"side_effect": HTTPError("u", 500, "err", {}, None)},
        {"side_effect": URLError("down")},
        {"side_effect": TimeoutError()},
    ],
)
def test_smsapi_failures_raise_and_are_logged(smsapi, failure):
    with mock.patch("apps.notifications.sms.urlopen", **failure), pytest.raises(sms.SmsError):
        sms.send_sms("+48500600700", "Hello", kind="test")
    message = SmsMessage.objects.get()
    assert message.status == SmsMessage.Status.FAILED and message.error


def test_smsapi_requires_token_and_https(smsapi):
    smsapi.SMSAPI_TOKEN = ""
    with pytest.raises(sms.SmsError, match="TOKEN"):
        sms.SmsapiBackend().send("+48500600700", "x")
    smsapi.SMSAPI_TOKEN = "t"
    smsapi.SMSAPI_URL = "http://api.smsapi.pl/sms.do"
    with pytest.raises(sms.SmsError, match="https"):
        sms.SmsapiBackend().send("+48500600700", "x")


def test_console_backend_logs_masked_phone(settings, caplog):
    settings.SMS_BACKEND = "console"
    sms.send_sms("+48500600700", "Kod 123456", kind="code")
    assert "+48••••••700" in caplog.text and "+48500600700" not in caplog.text


def _ids(messages):
    return {m.id for m in messages}


def test_system_checks(settings):
    settings.SMS_BACKEND = "nope.Backend"
    assert "notifications.E001" in _ids(run_checks())
    settings.SMS_BACKEND = "smsapi"
    settings.SMSAPI_TOKEN = ""
    assert "notifications.E002" in _ids(run_checks())
    settings.SMS_BACKEND = "outbox"
    settings.SITE_URL = "http://example.pl"
    deploy = _ids(run_checks(include_deployment_checks=True))
    assert {"notifications.W001", "notifications.W002", "notifications.W003"} <= deploy
    settings.SMS_ALLOW_FAKE_BACKEND = True
    assert "notifications.W001" not in _ids(run_checks(include_deployment_checks=True))


# --- iCalendar ---------------------------------------------------------------------------


def test_ics_event():
    start = datetime(2027, 1, 11, 9, 0, tzinfo=UTC)
    text = ics.event(
        uid="abc@x",
        start=start,
        end=start + timedelta(hours=1),
        summary="Strzyżenie, broda; " + "długi opis " * 10,
        location="ul. Testowa 5, Warszawa",
        stamp=start,
    )
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert "DTSTART:20270111T090000Z\r\n" in text
    assert "LOCATION:ul. Testowa 5\\, Warszawa" in text
    assert "Strzyżenie\\, broda\\;" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    unfolded = text.replace("\r\n ", "")
    assert "długi opis " * 10 in unfolded.replace("\\", "")
    cancelled = ics.event(uid="a", start=start, end=start, summary="x", cancelled=True)
    assert "METHOD:CANCEL" in cancelled and "STATUS:CANCELLED" in cancelled


# --- Codes -------------------------------------------------------------------------------


def make_verification():
    from apps.bookings.models import Booking
    from apps.verification.models import PhoneVerification

    verification = PhoneVerification(phone="+48500600700", code_hash="", expires_at=NOW)
    verification.booking = Booking(public_id=uuid.uuid4())
    return verification


NOW = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)


def test_codes_are_random_six_digits_and_hashed():
    verification = make_verification()
    seen = {codes.new_code(verification, NOW) for _ in range(20)}
    assert all(len(c) == 6 and c.isdigit() for c in seen) and len(seen) > 15
    code = codes.new_code(verification, NOW)
    assert code not in verification.code_hash and len(verification.code_hash) == 64


def test_code_check_outcomes():
    verification = make_verification()
    code = codes.new_code(verification, NOW)
    wrong = "000000" if code != "000000" else "111111"
    assert codes.check(verification, wrong, NOW) == codes.Check.WRONG
    assert codes.attempts_left(verification) == 4
    assert codes.check(verification, code, NOW + timedelta(minutes=5)) == codes.Check.EXPIRED
    assert codes.check(verification, code, NOW + timedelta(minutes=4)) == codes.Check.OK
    assert codes.check(verification, code, NOW) == codes.Check.ALREADY


def test_code_locks_after_five_wrong_attempts():
    verification = make_verification()
    code = codes.new_code(verification, NOW)
    wrong = "000000" if code != "000000" else "111111"
    results = [codes.check(verification, wrong, NOW) for _ in range(5)]
    assert results == [codes.Check.WRONG] * 4 + [codes.Check.LOCKED]
    assert codes.check(verification, code, NOW) == codes.Check.LOCKED


def test_resend_wait():
    verification = make_verification()
    assert codes.resend_wait(verification, NOW) == 0
    codes.new_code(verification, NOW)
    assert codes.resend_wait(verification, NOW + timedelta(seconds=30)) == 30
    assert codes.resend_wait(verification, NOW + timedelta(seconds=60)) == 0
    codes.new_code(verification, NOW)
    codes.new_code(verification, NOW)
    assert codes.resend_wait(verification, NOW + timedelta(hours=1)) == -1


# --- Dev outbox and commands ------------------------------------------------------------


def test_outbox_page_is_staff_only_and_only_with_outbox_backend(settings, site):
    settings.SMS_BACKEND = "outbox"
    sms.send_sms("+48500600700", "Kod 654321", kind="code", secret="654321")
    anonymous = Browser().get("/dev/outbox/")
    assert anonymous.status_code == 302 and "login" in anonymous["Location"]
    staff = Browser()
    staff.force_login(User.objects.create_user("staff", is_staff=True))
    page = staff.get("/dev/outbox/")
    assert page.status_code == 200 and "Kod 654321" in page.content.decode()
    settings.SMS_BACKEND = "smsapi"
    assert staff.get("/dev/outbox/").status_code == 404


def test_send_test_sms_command(capsys):
    call_command("send_test_sms", "500 600 700", "--text", "Próba")
    assert sms.outbox == [("+48500600700", "Proba")]
    assert "+48••••••700" in capsys.readouterr().out
    assert SmsMessage.objects.get().kind == SmsMessage.Kind.TEST
    with pytest.raises(CommandError):
        call_command("send_test_sms", "+447700900123")


def test_send_test_sms_command_reports_failure(settings):
    settings.SMS_BACKEND = "tests.test_booking_flow.FailingBackend"
    with pytest.raises(CommandError, match="provider down"):
        call_command("send_test_sms", "500600700")


def test_send_test_email_command():
    call_command("send_test_email", "owner@example.pl")
    message = mail.outbox[0]
    assert message.to == ["owner@example.pl"]
    assert message.attachments[0][2] == "text/calendar"
