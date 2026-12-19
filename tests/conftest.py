from decimal import Decimal
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from PIL import Image

from apps.catalog.models import Barber, BarberService, Service
from apps.core.models import GalleryImage, SiteSettings

OSM_EMBED = (
    "https://www.openstreetmap.org/export/embed.html?bbox=21.0%2C52.2%2C21.1%2C52.3&layer=mapnik"
)


def make_image(fmt: str = "JPEG", size=(64, 48), exif: bytes | None = None, mode="RGB"):
    img = Image.new(mode, size, (200, 100, 50) if mode == "RGB" else (200, 100, 50, 128))
    buffer = BytesIO()
    kwargs = {"exif": exif} if exif else {}
    img.save(buffer, fmt, **kwargs)
    ext = fmt.lower().replace("jpeg", "jpg")
    return SimpleUploadedFile(f"IMG_1234 Jan Kowalski.{ext}", buffer.getvalue())


@pytest.fixture
def client() -> Client:
    return Client()


@pytest.fixture
def site(db) -> SiteSettings:
    obj = SiteSettings(
        name="Test Barber",
        tagline_pl="Najlepsze cięcia",
        tagline_en="Best cuts",
        about_pl="O nas po polsku",
        street="ul. Testowa 5",
        postal_code="00-950",
        city="Warszawa",
        phone="+48500600700",
        email="hello@example.pl",
        opening_hours_pl="Pn–Pt 9–19\n\nSb 9–14",
        facebook_url="https://www.facebook.com/testbarber",
        instagram_url="https://www.instagram.com/testbarber",
        latitude=Decimal("52.229700"),
        longitude=Decimal("21.012200"),
        map_link_url="https://www.openstreetmap.org/?mlat=52.2297&mlon=21.0122",
        map_embed_url=OSM_EMBED,
    )
    obj.hero_image = make_image()
    obj.map_image = make_image("PNG")
    obj.full_clean()
    obj.save()
    return obj


@pytest.fixture
def catalog(db) -> dict:
    cut = Service.objects.create(
        name_pl="Strzyżenie", name_en="Haircut", duration_min=45, price_pln=Decimal("90"), sort=1
    )
    shave = Service.objects.create(
        name_pl="Golenie",
        duration_min=30,
        price_pln=Decimal("70.50"),
        price_is_from=True,
        sort=2,
    )
    hidden = Service.objects.create(
        name_pl="Ukryta usługa", duration_min=30, price_pln=Decimal("10"), is_active=False
    )
    kuba = Barber.objects.create(display_name="Kuba", bio_pl="Fade", bio_en="Fades", sort=1)
    gone = Barber.objects.create(display_name="Były barber", is_active=False)
    BarberService.objects.create(barber=kuba, service=cut)
    item = GalleryImage(alt_pl="Fryzura", alt_en="Haircut photo")
    item.image = make_image()
    item.save()
    return {"cut": cut, "shave": shave, "hidden": hidden, "kuba": kuba, "gone": gone}
