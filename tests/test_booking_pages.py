"""Legal pages, the landing booking button, privacy of booking pages and the admin."""

from datetime import time

import pytest
from django.contrib.auth.models import User
from django.test import Client as Browser
from django.urls import reverse
from django.utils import translation

from apps.catalog.models import Barber, BarberService, Service
from apps.scheduling.models import WorkingHours

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("lang", "name", "path", "text"),
    [
        ("pl", "core:privacy", "/pl/polityka-prywatnosci/", "Administratorem"),
        ("en", "core:privacy", "/en/privacy-policy/", "controller"),
        ("pl", "core:terms", "/pl/regulamin/", "Regulamin"),
        ("en", "core:terms", "/en/terms/", "Online booking terms"),
    ],
)
def test_legal_pages(client, site, lang, name, path, text, settings):
    with translation.override(lang):
        assert reverse(name) == path
    response = client.get(path)
    html = response.content.decode()
    assert response.status_code == 200
    assert text in html and site.name in html and settings.LEGAL_TEXT_VERSION in html
    assert not response.cookies


def test_terms_show_configured_rules(client, site, settings):
    settings.BOOKING_CANCEL_NOTICE_MIN = 180
    settings.BOOKING_HOLD_MIN = 7
    html = client.get("/pl/regulamin/").content.decode()
    assert "3 godz." in html and "7 minut" in html
    settings.BOOKING_CANCEL_NOTICE_MIN = 90
    assert "90 min" in client.get("/en/terms/").content.decode()


def test_footer_links_to_legal_pages(client, site):
    html = client.get("/pl/").content.decode()
    assert 'href="/pl/polityka-prywatnosci/"' in html and 'href="/pl/regulamin/"' in html


def test_language_switch_keeps_translated_booking_path(client, site):
    html = client.get("/pl/rezerwacja/").content.decode()
    assert 'href="/en/booking/"' in html


def test_landing_book_button_only_when_bookable(client, site, catalog):
    html = client.get("/pl/").content.decode()
    assert 'href="/pl/rezerwacja/"' in html  # catalog links Kuba to the haircut
    BarberService.objects.all().delete()
    html = client.get("/pl/").content.decode()
    assert 'href="/pl/rezerwacja/"' not in html


def test_first_wizard_steps_set_no_cookies(client, site, catalog):
    cut = catalog["cut"]
    WorkingHours.objects.create(barber=catalog["kuba"], weekday=0, start=time(9), end=time(17))
    for url in ("/pl/rezerwacja/", f"/pl/rezerwacja/?service={cut.pk}",
                f"/pl/rezerwacja/?service={cut.pk}&barber=any"):  # fmt: skip
        response = client.get(url)
        assert response.status_code == 200
        assert not response.cookies, url


def test_wizard_loads_nothing_from_third_parties(client, site, catalog):
    from tests.test_privacy_defaults import is_first_party, loaded_resources

    html = client.get("/pl/rezerwacja/").content.decode()
    assert all(is_first_party(url) for url in loaded_resources(html))


def test_no_bookable_services_message(client, site):
    Service.objects.create(name_pl="Sama usługa", duration_min=30, price_pln=10)
    Barber.objects.create(display_name="Bez usług")
    html = client.get("/pl/rezerwacja/").content.decode()
    assert "niedostępna" in html and site.phone in html


@pytest.mark.parametrize(
    "url",
    [
        "/admin/bookings/booking/",
        "/admin/bookings/client/",
        "/admin/notifications/smsmessage/",
        "/admin/privacy/consent/",
    ],
)
def test_admin_pages_render(site, url):
    browser = Browser()
    browser.force_login(User.objects.create_superuser("root", "root@example.pl", "x" * 12))
    assert browser.get(url).status_code == 200


def test_admin_cannot_add_bookings_or_edit_consents(site):
    browser = Browser()
    browser.force_login(User.objects.create_superuser("root", "root@example.pl", "x" * 12))
    assert browser.get("/admin/bookings/booking/add/").status_code == 403
    assert browser.get("/admin/privacy/consent/add/").status_code == 403
    assert browser.get("/admin/notifications/smsmessage/add/").status_code == 403


def test_sms_log_detail_masks_the_phone(site):
    from apps.notifications.sms import send_sms

    message = send_sms("+48501234567", "Test", kind="test")
    browser = Browser()
    browser.force_login(User.objects.create_superuser("root", "root@example.pl", "x" * 12))
    html = browser.get(f"/admin/notifications/smsmessage/{message.pk}/change/").content.decode()
    assert "+48••••••567" in html and "501234567" not in html
