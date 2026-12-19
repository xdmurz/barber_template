import json
import re
from datetime import time
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.catalog.models import Barber, BarberService, Service
from apps.scheduling.models import WorkingHours

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client):
    user = get_user_model().objects.create_superuser("owner", "o@example.pl", "pass-12345678")
    client.force_login(user)
    return client


def inline_post(barber, hours):
    data = {
        "display_name": barber.display_name,
        "is_active": "on",
        "sort": "0",
        "barberservice_set-TOTAL_FORMS": "0",
        "barberservice_set-INITIAL_FORMS": "0",
        "working_hours-TOTAL_FORMS": str(len(hours)),
        "working_hours-INITIAL_FORMS": "0",
        "schedule_exceptions-TOTAL_FORMS": "0",
        "schedule_exceptions-INITIAL_FORMS": "0",
    }
    for i, (weekday, start, end) in enumerate(hours):
        data[f"working_hours-{i}-weekday"] = str(weekday)
        data[f"working_hours-{i}-start"] = start
        data[f"working_hours-{i}-end"] = end
    return data


def test_barber_admin_has_schedule_inlines(admin_client):
    barber = Barber.objects.create(display_name="Kuba")
    html = admin_client.get(reverse("admin:catalog_barber_change", args=[barber.pk])).content
    assert b"working_hours-TOTAL_FORMS" in html
    assert b"schedule_exceptions-TOTAL_FORMS" in html


def test_admin_saves_split_shift(admin_client):
    barber = Barber.objects.create(display_name="Kuba")
    url = reverse("admin:catalog_barber_change", args=[barber.pk])
    response = admin_client.post(
        url, inline_post(barber, [(0, "09:00", "13:00"), (0, "14:00", "18:00")])
    )
    assert response.status_code == 302
    assert WorkingHours.objects.filter(barber=barber).count() == 2


def test_admin_rejects_overlapping_new_rows(admin_client):
    barber = Barber.objects.create(display_name="Kuba")
    url = reverse("admin:catalog_barber_change", args=[barber.pk])
    response = admin_client.post(
        url, inline_post(barber, [(0, "09:00", "13:00"), (0, "12:00", "18:00")])
    )
    assert response.status_code == 200
    assert not WorkingHours.objects.exists()


def edit_post(barber, rows, new=(), delete=()):
    """Admin form data editing existing rows (and optionally deleting/adding)."""
    data = inline_post(barber, [])
    existing = list(rows)
    data["working_hours-INITIAL_FORMS"] = str(len(existing))
    data["working_hours-TOTAL_FORMS"] = str(len(existing) + len(new))
    for i, (row, (start, end)) in enumerate(existing):
        data[f"working_hours-{i}-id"] = str(row.pk)
        data[f"working_hours-{i}-barber"] = str(barber.pk)
        data[f"working_hours-{i}-weekday"] = str(row.weekday)
        data[f"working_hours-{i}-start"] = start
        data[f"working_hours-{i}-end"] = end
        if row.pk in delete:
            data[f"working_hours-{i}-DELETE"] = "on"
    for j, (weekday, start, end) in enumerate(new, start=len(existing)):
        data[f"working_hours-{j}-weekday"] = str(weekday)
        data[f"working_hours-{j}-start"] = start
        data[f"working_hours-{j}-end"] = end
    return data


def test_admin_moves_shift_boundary_in_one_save(admin_client):
    barber = Barber.objects.create(display_name="Kuba")
    a = WorkingHours.objects.create(barber=barber, weekday=0, start=time(9), end=time(12))
    b = WorkingHours.objects.create(barber=barber, weekday=0, start=time(13), end=time(17))
    url = reverse("admin:catalog_barber_change", args=[barber.pk])
    response = admin_client.post(
        url, edit_post(barber, [(a, ("09:00", "14:00")), (b, ("14:00", "17:00"))])
    )
    assert response.status_code == 302
    assert sorted((r.start, r.end) for r in WorkingHours.objects.all()) == [
        (time(9), time(14)), (time(14), time(17)),
    ]  # fmt: skip


def test_admin_replaces_row_by_delete_and_add(admin_client):
    barber = Barber.objects.create(display_name="Kuba")
    old = WorkingHours.objects.create(barber=barber, weekday=0, start=time(9), end=time(17))
    url = reverse("admin:catalog_barber_change", args=[barber.pk])
    data = edit_post(
        barber, [(old, ("09:00", "17:00"))], new=[(0, "10:00", "18:00")], delete={old.pk}
    )
    assert admin_client.post(url, data).status_code == 302
    assert [(r.start, r.end) for r in WorkingHours.objects.all()] == [(time(10), time(18))]


def test_admin_rejects_edit_that_creates_overlap(admin_client):
    barber = Barber.objects.create(display_name="Kuba")
    a = WorkingHours.objects.create(barber=barber, weekday=0, start=time(9), end=time(12))
    b = WorkingHours.objects.create(barber=barber, weekday=0, start=time(13), end=time(17))
    url = reverse("admin:catalog_barber_change", args=[barber.pk])
    data = edit_post(barber, [(a, ("09:00", "15:00")), (b, ("13:00", "17:00"))])
    assert admin_client.post(url, data).status_code == 200
    assert WorkingHours.objects.get(pk=a.pk).end == time(12)


@pytest.mark.parametrize("weekday", ["", "9", "x"])
def test_admin_invalid_weekday_is_a_form_error(admin_client, weekday):
    barber = Barber.objects.create(display_name="Kuba")
    url = reverse("admin:catalog_barber_change", args=[barber.pk])
    data = inline_post(barber, [(0, "09:00", "12:00")])
    data["working_hours-0-weekday"] = weekday
    response = admin_client.post(url, data)
    assert response.status_code == 200
    assert response.context["inline_admin_formsets"]
    assert not WorkingHours.objects.exists()


def test_landing_jsonld_skips_computed_hours_when_free_text_set(client):
    from apps.core.models import SiteSettings

    barber = Barber.objects.create(display_name="Kuba")
    WorkingHours.objects.create(barber=barber, weekday=0, start=time(9), end=time(17))
    SiteSettings(name="S", opening_hours_pl="Pn 8–20").save()
    html = client.get("/pl/").content.decode()
    assert "Pn 8–20" in html
    assert "openingHoursSpecification" not in html


@pytest.mark.parametrize(
    "name",
    [
        "admin:scheduling_scheduleexception_changelist",
        "admin:scheduling_scheduleexception_add",
    ],
)
def test_exception_admin_pages(admin_client, name):
    assert admin_client.get(reverse(name)).status_code == 200


def test_landing_shows_computed_hours_and_jsonld(client):
    barber = Barber.objects.create(display_name="Kuba")
    service = Service.objects.create(name_pl="Cięcie", duration_min=30, price_pln=Decimal(50))
    BarberService.objects.create(barber=barber, service=service)
    WorkingHours.objects.create(barber=barber, weekday=0, start=time(9), end=time(17))
    html = client.get("/pl/").content.decode()
    assert "Poniedziałek" in html
    assert "09:00–17:00" in html
    assert "nieczynne" in html  # the other days
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
    spec = json.loads(block)["openingHoursSpecification"]
    assert spec == [
        {
            "@type": "OpeningHoursSpecification",
            "dayOfWeek": "https://schema.org/Monday",
            "opens": "09:00",
            "closes": "17:00",
        }
    ]
