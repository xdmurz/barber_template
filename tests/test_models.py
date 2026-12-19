from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import translation

from apps.catalog.models import Barber, BarberService, Service
from apps.core.models import SiteSettings, map_embed_origin

pytestmark = pytest.mark.django_db


def test_translated_field_follows_active_language_with_polish_fallback(catalog):
    cut, shave = catalog["cut"], catalog["shave"]
    with translation.override("en"):
        assert cut.name == "Haircut"
        assert shave.name == "Golenie"  # no English name: falls back to Polish
    with translation.override("pl"):
        assert cut.name == "Strzyżenie"


def test_active_manager_hides_inactive(catalog):
    assert list(Service.objects.active()) == [catalog["cut"], catalog["shave"]]
    assert list(Barber.objects.active()) == [catalog["kuba"]]


def test_site_settings_is_a_singleton():
    SiteSettings(name="A").save()
    SiteSettings(name="B").save()
    assert SiteSettings.objects.count() == 1
    assert SiteSettings.load().name == "B"


def test_site_settings_singleton_enforced_in_database():
    SiteSettings(name="A").save()
    with transaction.atomic(), pytest.raises(IntegrityError):
        SiteSettings.objects.bulk_create([SiteSettings(pk=2, name="B")])


def test_site_settings_load_does_not_write():
    site = SiteSettings.load()
    assert site.name == "Barbershop"
    assert not SiteSettings.objects.exists()


def test_opening_hours_lines_skip_blank_lines(site):
    with translation.override("pl"):
        assert site.opening_hours_lines == ["Pn–Pt 9–19", "Sb 9–14"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("phone", "500600700"),
        ("phone", "+48 500 600 700"),
        ("postal_code", "00950"),
        ("map_embed_url", "https://evil.example/export/embed.html"),
        ("map_embed_url", "https://www.openstreetmap.org/somewhere-else"),
        ("map_embed_url", "http://www.openstreetmap.org/export/embed.html"),
    ],
)
def test_site_settings_validation(field, value):
    site = SiteSettings(**{field: value})
    with pytest.raises(ValidationError) as excinfo:
        site.full_clean()
    assert field in excinfo.value.message_dict


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://www.openstreetmap.org/export/embed.html?bbox=1", "https://www.openstreetmap.org"),
        ("https://www.google.com/maps/embed?pb=xyz", "https://www.google.com"),
        ("https://www.google.com/search?q=x", None),
        ("https://www.openstreetmap.org.evil.com/export/embed.html", None),
        ("javascript:alert(1)", None),
    ],
)
def test_map_embed_origin_allowlist(url, origin):
    assert map_embed_origin(url) == origin


def test_service_constraints_enforced_in_database():
    with transaction.atomic(), pytest.raises(IntegrityError):
        Service.objects.create(name_pl="X", duration_min=0, price_pln=Decimal("10"))
    with transaction.atomic(), pytest.raises(IntegrityError):
        Service.objects.create(name_pl="X", duration_min=30, price_pln=Decimal("-1"))


def test_barber_service_is_unique_and_overrides_apply(catalog):
    kuba, cut = catalog["kuba"], catalog["cut"]
    link = BarberService.objects.get(barber=kuba, service=cut)
    assert (link.duration_min, link.price_pln) == (45, Decimal("90"))
    link.duration_min_override = 60
    link.price_pln_override = Decimal("0")
    assert (link.duration_min, link.price_pln) == (60, Decimal("0"))
    with transaction.atomic(), pytest.raises(IntegrityError):
        BarberService.objects.create(barber=kuba, service=cut)
