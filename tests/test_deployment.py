"""Stage 6: health check, login throttling, scheduler, error emails, deployment files."""

import logging
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import Client as Browser
from django.utils import timezone

from apps.core import scheduler
from apps.staff.models import LoginFailure
from config import reporting

pytestmark = pytest.mark.django_db
ROOT = Path(__file__).resolve().parent.parent
WARSAW = ZoneInfo("Europe/Warsaw")


# --- Health check -------------------------------------------------------------------------


def test_healthz_ignores_host_and_https_redirect(settings):
    settings.ALLOWED_HOSTS = ["barber.example"]
    settings.SECURE_SSL_REDIRECT = True
    response = Browser().get("/healthz", HTTP_HOST="localhost:8000")
    assert response.status_code == 200 and response.content == b"ok"
    # Everything else still validates the host.
    assert Browser().get("/pl/", HTTP_HOST="localhost:8000").status_code == 400


# --- Login throttling ---------------------------------------------------------------------


@pytest.fixture
def staff_user():
    return User.objects.create_user("anna", password="pw-anna-123456", is_staff=True)


def login(browser, url, password, user="anna", ip="203.0.113.5"):
    return browser.post(url, {"username": user, "password": password}, REMOTE_ADDR=ip)


def test_staff_login_locks_after_failures(staff_user, settings):
    settings.STAFF_LOGIN_LIMIT_PER_USER = 3
    browser = Browser()
    for _ in range(3):
        assert login(browser, "/pl/personel/logowanie/", "wrong").status_code == 200
    assert LoginFailure.objects.count() == 3
    page = login(browser, "/pl/personel/logowanie/", "pw-anna-123456")
    assert page.status_code == 200 and "15 minut" in page.content.decode()
    assert "_auth_user_id" not in browser.session
    # The username is stored only as a keyed hash.
    assert "anna" not in LoginFailure.objects.first().user_key


def test_lock_is_per_ip_too(staff_user, settings):
    settings.STAFF_LOGIN_LIMIT_PER_IP = 2
    browser = Browser()
    login(browser, "/pl/personel/logowanie/", "x", user="a")
    login(browser, "/pl/personel/logowanie/", "x", user="b")
    page = login(browser, "/pl/personel/logowanie/", "pw-anna-123456")
    assert "_auth_user_id" not in browser.session and page.status_code == 200
    other_ip = login(Browser(), "/pl/personel/logowanie/", "pw-anna-123456", ip="198.51.100.7")
    assert other_ip.status_code == 302


def test_ipv6_counts_by_its_64_network(staff_user, settings):
    settings.STAFF_LOGIN_LIMIT_PER_IP = 2
    login(Browser(), "/pl/personel/logowanie/", "x", user="a", ip="2001:db8:1:2::a")
    login(Browser(), "/pl/personel/logowanie/", "x", user="b", ip="2001:db8:1:2::b")
    same_net = login(Browser(), "/pl/personel/logowanie/", "pw-anna-123456", ip="2001:db8:1:2::c")
    assert same_net.status_code == 200
    other_net = login(Browser(), "/pl/personel/logowanie/", "pw-anna-123456", ip="2001:db8:1:3::c")
    assert other_net.status_code == 302


def test_counted_address():
    from apps.staff.throttle import _network

    assert _network("203.0.113.5") == "203.0.113.5"
    assert _network("::ffff:203.0.113.5") == "203.0.113.5"
    assert _network("2001:db8:1:2:3:4:5:6") == "2001:db8:1:2::/64"
    assert _network("") == "-"


def test_success_clears_failures_and_old_failures_expire(staff_user, settings):
    settings.STAFF_LOGIN_LIMIT_PER_USER = 3
    browser = Browser()
    login(browser, "/pl/personel/logowanie/", "wrong")
    login(browser, "/pl/personel/logowanie/", "wrong")
    assert login(browser, "/pl/personel/logowanie/", "pw-anna-123456").status_code == 302
    assert not LoginFailure.objects.exists()
    for _ in range(3):
        LoginFailure.objects.create(
            user_key="k", ip_key="i", at=timezone.now() - timedelta(hours=1)
        )
    from apps.privacy.retention import apply_retention

    LoginFailure.objects.update(at=timezone.now() - timedelta(days=2))
    assert apply_retention()["login_failures_deleted"] == 3


def test_admin_login_is_throttled(staff_user, settings):
    settings.STAFF_LOGIN_LIMIT_PER_USER = 2
    browser = Browser()
    login(browser, "/admin/login/", "wrong")
    login(browser, "/admin/login/", "wrong")
    page = login(browser, "/admin/login/", "pw-anna-123456")
    assert page.status_code == 200 and "_auth_user_id" not in browser.session
    # Non-staff accounts are still refused by the admin form.
    User.objects.create_user("client", password="pw-client-12345")
    refused = login(Browser(), "/admin/login/", "pw-client-12345", user="client", ip="1.2.3.4")
    assert refused.status_code == 200 and "_auth_user_id" not in refused.wsgi_request.session


# --- Scheduler ------------------------------------------------------------------------------


def at(hour, minute=0, day=20):
    return datetime(2026, 12, day, hour, minute, tzinfo=WARSAW)


def test_scheduler_runs_frequent_jobs_every_five_minutes():
    state = scheduler.State(started=at(10))
    assert scheduler.due(at(10), state) == ["expire_holds", "send_reminders"]
    assert scheduler.due(at(10, 4), state) == []
    assert scheduler.due(at(10, 5), state) == ["expire_holds", "send_reminders"]


def test_scheduler_daily_jobs_once_a_day(settings):
    settings.SCHEDULER_DAILY_AT = "03:30"
    state = scheduler.State(started=at(1))
    assert "apply_retention" not in scheduler.due(at(3, 29), state)
    assert scheduler.due(at(3, 31), state)[-3:] == [
        "apply_retention", "cleanup_media", "check_backups"]  # fmt: skip
    assert "apply_retention" not in scheduler.due(at(9), state)
    assert "apply_retention" in scheduler.due(at(3, 30, day=21), state)


def test_scheduler_started_after_daily_time_waits_for_tomorrow(settings):
    settings.SCHEDULER_DAILY_AT = "03:30"
    state = scheduler.State(started=at(12))
    assert "apply_retention" not in scheduler.due(at(12), state)
    assert "apply_retention" in scheduler.due(at(3, 30, day=21), state)


def test_failing_job_does_not_stop_the_others(monkeypatch, caplog):
    ran = []

    def fake(job):
        ran.append(job)
        if job == "expire_holds":
            raise RuntimeError("boom")

    monkeypatch.setattr(scheduler, "call_command", fake)
    with caplog.at_level(logging.ERROR):
        scheduler.run(["expire_holds", "send_reminders"])
    assert ran == ["expire_holds", "send_reminders"]
    assert "Scheduled job expire_holds failed" in caplog.text


def test_run_scheduler_once(site, monkeypatch):
    ran = []
    monkeypatch.setattr(scheduler, "call_command", ran.append)
    call_command("run_scheduler", "--once", stdout=StringIO())
    assert ran == [*scheduler.FREQUENT, *scheduler.DAILY]


# --- Error emails ---------------------------------------------------------------------------


def test_error_email_masks_tokens_and_skips_repeats(settings):
    settings.ADMINS = [("", "dev@example.pl")]
    reporting._last_sent.clear()
    logger = logging.getLogger("django.request")
    token = "Qk_fSEUF-GPwXk-YH8o8oI5_Tsw252NHoWN0tULQ6s"
    try:
        raise ValueError("bad")
    except ValueError:
        logger.exception("Internal Server Error: /pl/rezerwacja/wizyta/%s/", token)
        logger.exception("Internal Server Error: /pl/rezerwacja/wizyta/%s/", token)
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert token not in message.subject and token not in message.body
    assert "/wizyta/…/" in message.subject and "ValueError: bad" in message.body
    assert message.to == ["dev@example.pl"]


def test_error_email_with_a_multi_line_message(settings, capsys):
    settings.ADMINS = [("", "dev@example.pl")]
    reporting._last_sent.clear()
    logging.getLogger("apps.x").error("line one\nline two")
    assert len(mail.outbox) == 1
    assert mail.outbox[0].subject.endswith("ERROR: line one line two")
    assert "Logging error" not in capsys.readouterr().err


def test_no_error_email_without_admins(settings):
    settings.ADMINS = []
    reporting._last_sent.clear()
    logging.getLogger("apps.test").error("something")
    assert not mail.outbox


def test_uuid_paths_are_not_masked():
    path = "/pl/rezerwacja/kod/8aad93cd-a2f2-42ee-b266-5b2b3fb7896e/"
    assert reporting.mask(path) == path


# --- Deployment files -----------------------------------------------------------------------


def test_production_env_example_lists_required_settings():
    text = (ROOT / "deploy" / "env.production.example").read_text(encoding="utf-8")
    for name in ("SITE_DOMAIN", "ACME_EMAIL", "SITE_URL", "DJANGO_ALLOWED_HOSTS",
                 "DJANGO_SECRET_KEY", "DJANGO_ADMIN_URL", "POSTGRES_PASSWORD", "SMSAPI_TOKEN",
                 "EMAIL_URL", "BACKUP_AGE_RECIPIENT"):  # fmt: skip
        assert f"\n{name}=" in text, name


def test_no_access_logs_with_tokens_or_ips():
    assert "access-logfile" not in (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "access-logfile" not in (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    caddy = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    # Only the global error log, with addresses and paths dropped; no access log.
    directives = [
        line.strip()
        for line in caddy.splitlines()
        if "log" in line and not line.strip().startswith("#")
    ]
    assert directives == ["log default {"]
    assert "request>remote_ip delete" in caddy and "request>uri delete" in caddy


# --- Review round 1 fixes -------------------------------------------------------------------


def test_attacker_elsewhere_cannot_lock_the_owner_out(staff_user, settings):
    settings.STAFF_LOGIN_LIMIT_PER_USER = 3
    attacker = Browser()
    for _ in range(5):
        login(attacker, "/pl/personel/logowanie/", "wrong", ip="203.0.113.66")
    assert (
        "_auth_user_id"
        not in login(
            attacker, "/pl/personel/logowanie/", "pw-anna-123456", ip="203.0.113.66"
        ).wsgi_request.session
    )
    owner = login(Browser(), "/pl/personel/logowanie/", "pw-anna-123456", ip="198.51.100.1")
    assert owner.status_code == 302


def test_unlock_logins_command(staff_user, settings):
    settings.STAFF_LOGIN_LIMIT_PER_USER = 2
    browser = Browser()
    login(browser, "/pl/personel/logowanie/", "wrong")
    login(browser, "/pl/personel/logowanie/", "wrong")
    login(browser, "/pl/personel/logowanie/", "wrong", user="other")
    out = StringIO()
    call_command("unlock_logins", "Anna", stdout=out)
    assert "cleared: 2" in out.getvalue() and LoginFailure.objects.count() == 1
    assert login(browser, "/pl/personel/logowanie/", "pw-anna-123456").status_code == 302
    call_command("unlock_logins", stdout=StringIO())
    assert not LoginFailure.objects.exists()


def test_logged_paths_are_masked(caplog):
    token = "Qk_fSEUF-GPwXk-YH8o8oI5_Tsw252NHoWN0tULQ6s"
    Browser().get(f"/pl/rezerwacja/wizyta/{token}/kalendarz.ics")
    Browser().get("/sms/delivery/short/")
    record_filter = reporting.MaskSecretsFilter()
    lines = []
    for record in caplog.records:
        record_filter.filter(record)
        lines.append(record.getMessage())
    text = "\n".join(lines)
    assert "Not Found" in text and token not in text and "/sms/delivery/short" not in text


def test_console_handler_has_the_mask_filter(settings):
    assert settings.LOGGING["handlers"]["console"]["filters"] == ["mask_secrets"]


def test_check_backups(settings, tmp_path, caplog):
    import time

    settings.BACKUP_DIR = ""
    out = StringIO()
    call_command("check_backups", stdout=out)
    assert "skipped" in out.getvalue()
    settings.BACKUP_DIR = str(tmp_path)
    with caplog.at_level(logging.ERROR):
        call_command("check_backups", stdout=StringIO())
    assert "no successful backup" in caplog.text
    caplog.clear()
    (tmp_path / ".last-success").write_text(str(int(time.time()) - 30 * 3600))
    with caplog.at_level(logging.ERROR):
        call_command("check_backups", stdout=StringIO())
    assert "30 hours ago" in caplog.text
    caplog.clear()
    (tmp_path / ".last-success").write_text(str(int(time.time()) - 3600))
    out = StringIO()
    call_command("check_backups", stdout=out)
    assert "1.0 hours ago" in out.getvalue() and not caplog.records
    # A failed run after the last good one is reported at once.
    (tmp_path / ".last-failure").write_text(str(int(time.time()) - 600))
    with caplog.at_level(logging.ERROR):
        call_command("check_backups", stdout=StringIO())
    assert "the last backup failed" in caplog.text
    caplog.clear()
    # An older failure is not.
    (tmp_path / ".last-failure").write_text(str(int(time.time()) - 7200))
    call_command("check_backups", stdout=StringIO())
    assert not caplog.records
    # An unreadable marker is an error, not silence.
    (tmp_path / ".last-success").write_text("garbage")
    with caplog.at_level(logging.ERROR):
        call_command("check_backups", stdout=StringIO())
    assert "cannot read the markers" in caplog.text


def test_backup_script_fails_loudly():
    script = (ROOT / "deploy" / "backup" / "backup.sh").read_text(encoding="utf-8")
    assert "set -o pipefail" in script
    assert '"$0" now' in script  # set -e stays active in the daily run
    # Rotation comes after the success marker.
    assert script.index("mark .last-success") < script.index("-mmin")
    # The markers are readable by the scheduler (another uid), a failure is recorded.
    assert 'chmod 644 "$DIR/$1"' in script and "mark .last-failure" in script
    # Exactly KEEP_DAYS backups stay despite run time jitter and clock changes.
    assert '-mmin "+$((KEEP_DAYS * 1440 - 180))"' in script
    assert "| 0*)" in script  # no leading zero (octal in shell arithmetic)


def test_restore_script_replaces_everything_safely():
    script = (ROOT / "deploy" / "backup" / "restore.sh").read_text(encoding="utf-8")
    assert "DROP SCHEMA public CASCADE; CREATE SCHEMA public;" in script
    assert "ON_ERROR_STOP=1 --single-transaction" in script
    # The SQL is written in full before psql starts (no partial input committed).
    assert script.index('>> "$sql"') < script.index("psql")
    assert "chown -R 1000:1000 /restore" in script
