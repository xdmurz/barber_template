import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.urls import reverse

from apps.catalog.models import Barber, BarberService, Service
from apps.core.models import GalleryImage, SiteSettings

from .conftest import make_image

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client):
    user = get_user_model().objects.create_superuser("owner", "o@example.pl", "pass-12345678")
    client.force_login(user)
    return client


@pytest.mark.parametrize(
    "name",
    [
        "admin:catalog_service_changelist",
        "admin:catalog_service_add",
        "admin:catalog_barber_changelist",
        "admin:catalog_barber_add",
        "admin:core_galleryimage_changelist",
        "admin:core_galleryimage_add",
    ],
)
def test_admin_pages_load(admin_client, name):
    assert admin_client.get(reverse(name)).status_code == 200


def test_site_settings_admin_is_single_row(admin_client):
    changelist = reverse("admin:core_sitesettings_changelist")
    response = admin_client.get(changelist)
    assert response["Location"] == reverse("admin:core_sitesettings_add")

    SiteSettings(name="Shop").save()
    response = admin_client.get(changelist)
    assert response["Location"] == reverse("admin:core_sitesettings_change", args=[1])
    assert admin_client.get(response["Location"]).status_code == 200
    assert admin_client.get(reverse("admin:core_sitesettings_add")).status_code == 403
    assert admin_client.get(reverse("admin:core_sitesettings_delete", args=[1])).status_code == 403


def test_admin_bulk_delete_removes_image_files(admin_client, django_capture_on_commit_callbacks):
    items = []
    for _ in range(2):
        item = GalleryImage(alt_pl="x")
        item.image = make_image()
        item.save()
        items.append(item)
    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(
            reverse("admin:core_galleryimage_changelist"),
            {"action": "delete_selected", "_selected_action": [i.pk for i in items], "post": "yes"},
        )
    assert response.status_code == 302
    assert not GalleryImage.objects.exists()
    assert not any(i.image.storage.exists(i.image.name) for i in items)


def test_admin_pages_do_not_load_site_settings(admin_client, monkeypatch):
    """The ``site`` context variable is lazy: the admin never evaluates it."""
    calls = []
    original = SiteSettings.for_request.__func__
    monkeypatch.setattr(
        SiteSettings, "for_request", classmethod(lambda cls, r: calls.append(r) or original(cls, r))
    )
    assert admin_client.get(reverse("admin:catalog_service_changelist")).status_code == 200
    assert calls == []
    admin_client.get("/pl/")
    assert len(calls) == 1  # once per request, shared by the view and the templates


def test_admin_requires_login(client):
    response = client.get(reverse("admin:catalog_service_changelist"))
    assert response.status_code == 302
    assert "login" in response["Location"]


def test_seed_demo_creates_content_and_is_idempotent(settings, django_capture_on_commit_callbacks):
    settings.DEBUG = True
    call_command("seed_demo")
    counts = (Service.objects.count(), Barber.objects.count(), GalleryImage.objects.count())
    assert counts == (6, 3, 6)
    assert BarberService.objects.count() == 18
    site = SiteSettings.load()
    assert site.pk and site.hero_image and site.map_embed_origin
    assert all(b.photo.name.endswith(".webp") for b in Barber.objects.all())

    call_command("seed_demo")  # second run: no duplicates
    assert Service.objects.count() == 6

    old_photo = Barber.objects.first().photo
    old_hero, old_map = site.hero_image.name, site.map_image.name
    with django_capture_on_commit_callbacks(execute=True):
        call_command("seed_demo", reset=True)
    assert Service.objects.count() == 6
    assert not old_photo.storage.exists(old_photo.name)
    site = SiteSettings.load()
    assert site.hero_image.name != old_hero and site.map_image.name != old_map
    assert not site.hero_image.storage.exists(old_hero)
    assert not site.map_image.storage.exists(old_map)


def test_seed_demo_does_not_duplicate_existing_gallery(settings):
    settings.DEBUG = True
    item = GalleryImage(alt_pl="x")
    item.image = make_image()
    item.save()
    call_command("seed_demo")
    assert GalleryImage.objects.count() == 1
    assert not Service.objects.exists()


def test_seed_demo_keeps_real_site_settings(settings):
    settings.DEBUG = True
    SiteSettings(name="Prawdziwy Salon", phone="+48500600700").save()
    call_command("seed_demo")
    site = SiteSettings.load()
    assert (site.name, site.phone) == ("Prawdziwy Salon", "+48500600700")
    assert Service.objects.count() == 6


def test_seed_demo_refuses_without_debug(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError):
        call_command("seed_demo")
    assert not Service.objects.exists()
