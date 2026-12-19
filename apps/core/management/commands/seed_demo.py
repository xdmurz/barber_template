"""Fill the site with demo content so the template can be seen working.

Images are generated with Pillow (no downloads, no third-party assets).
"""

from datetime import time
from decimal import Decimal
from io import BytesIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from PIL import Image, ImageDraw, ImageFont

from apps.catalog.models import Barber, BarberService, Service
from apps.core.models import GalleryImage, SiteSettings
from apps.scheduling.models import WorkingHours

SERVICES = [
    # name_pl, name_en, description_pl, description_en, minutes, price, from
    (
        "Strzyżenie męskie",
        "Men's haircut",
        "Konsultacja, strzyżenie, mycie i stylizacja.",
        "Consultation, haircut, wash and styling.",
        45,
        "90",
        False,
    ),
    (
        "Strzyżenie maszynką",
        "Clipper cut",
        "Jedna długość na całej głowie.",
        "One length all over.",
        30,
        "60",
        False,
    ),
    (
        "Strzyżenie + broda",
        "Haircut + beard",
        "Pełny pakiet: włosy i broda.",
        "The full package: hair and beard.",
        75,
        "140",
        False,
    ),
    (
        "Trymowanie brody",
        "Beard trim",
        "Modelowanie i konturowanie brody.",
        "Beard shaping and line-up.",
        30,
        "60",
        False,
    ),
    (
        "Golenie brzytwą",
        "Hot towel shave",
        "Tradycyjne golenie z gorącym ręcznikiem.",
        "Traditional shave with a hot towel.",
        40,
        "80",
        True,
    ),
    (
        "Strzyżenie dziecięce",
        "Kids' haircut",
        "Dla dzieci do 12 lat.",
        "For children up to 12.",
        30,
        "60",
        False,
    ),
]

BARBERS = [
    (
        "Kuba",
        "Specjalista od fade'ów i klasycznych cięć.",
        "Fade and classic cut specialist.",
        (29, 59, 52),
    ),
    ("Marek", "Broda to jego żywioł.", "Beards are his thing.", (86, 104, 95)),
    ("Ola", "Precyzja i nowoczesne fryzury.", "Precision and modern styles.", (200, 38, 29)),
]

# Weekly hours per barber (index matches BARBERS): weekday → list of (start, end).
HOURS = [
    {d: [("09:00", "17:00")] for d in range(5)},
    {**{d: [("10:00", "14:00"), ("14:30", "19:00")] for d in range(1, 5)}, 5: [("09:00", "15:00")]},
    {**{d: [("11:00", "19:00")] for d in (0, 2, 4)}, 5: [("09:00", "15:00")]},
]

GALLERY_COLORS = [
    ((20, 48, 42), (86, 104, 95)),
    ((29, 59, 52), (185, 201, 192)),
    ((200, 38, 29), (120, 24, 18)),
    ((86, 104, 95), (227, 236, 230)),
    ((20, 48, 42), (200, 38, 29)),
    ((185, 201, 192), (29, 59, 52)),
]


def _font(size: int) -> ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def _png(img: Image.Image) -> ContentFile:
    buffer = BytesIO()
    img.save(buffer, "PNG")
    return ContentFile(buffer.getvalue(), name="demo.png")


def portrait(initial: str, color: tuple[int, int, int]) -> ContentFile:
    img = Image.new("RGB", (600, 600), color)
    draw = ImageDraw.Draw(img)
    draw.text((300, 300), initial, fill=(255, 255, 255), font=_font(280), anchor="mm")
    return _png(img)


def gradient(size: tuple[int, int], start: tuple, end: tuple, label: str = "") -> ContentFile:
    width, height = size
    img = Image.new("RGB", size)
    draw = ImageDraw.Draw(img)
    for y in range(height):
        t = y / max(height - 1, 1)
        draw.line(
            [(0, y), (width, y)],
            fill=tuple(int(s + (e - s) * t) for s, e in zip(start, end, strict=True)),
        )
    if label:
        draw.text(
            (width // 2, height // 2), label, fill=(255, 255, 255), font=_font(48), anchor="mm"
        )
    return _png(img)


def neon_sign() -> ContentFile:
    """A vertical "FRYZJER" neon sign on a dark tiled wall: the demo hero image."""
    from PIL import ImageFilter

    width, height = 1200, 1500
    img = Image.new("RGB", (width, height), (20, 48, 42))
    draw = ImageDraw.Draw(img)
    for x in range(0, width, 75):
        draw.line([(x, 0), (x, height)], fill=(29, 59, 52), width=3)
    for y in range(0, height, 75):
        draw.line([(0, y), (width, y)], fill=(29, 59, 52), width=3)
    glow = Image.new("RGB", (width, height), (0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    letters = "FRYZJER"
    step = height // (len(letters) + 1)
    for i, letter in enumerate(letters, start=1):
        for target, colour in ((glow_draw, (230, 60, 45)), (draw, (255, 120, 100))):
            target.text((width // 2, i * step), letter, fill=colour, font=_font(170), anchor="mm")
    glow = glow.filter(ImageFilter.GaussianBlur(28))
    img = Image.blend(img, Image.composite(glow, img, glow.convert("L")), 0.85)
    draw = ImageDraw.Draw(img)
    for i, letter in enumerate(letters, start=1):
        draw.text(
            (width // 2, i * step), letter, fill=(255, 214, 205), font=_font(150), anchor="mm"
        )
    return _png(img)


def street_map() -> ContentFile:
    img = Image.new("RGB", (800, 600), (232, 228, 218))
    draw = ImageDraw.Draw(img)
    for x in range(0, 800, 120):
        draw.line([(x, 0), (x + 60, 600)], fill=(255, 255, 255), width=14)
    for y in range(40, 600, 140):
        draw.line([(0, y), (800, y - 30)], fill=(255, 255, 255), width=18)
    draw.ellipse([380, 270, 420, 310], fill=(200, 60, 50), outline=(255, 255, 255), width=4)
    return _png(img)


class Command(BaseCommand):
    help = "Create demo site settings, services, barbers and gallery images."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset", action="store_true", help="Delete existing catalog and gallery first."
        )
        parser.add_argument("--force", action="store_true", help="Allow running when DEBUG is off.")

    @transaction.atomic
    def handle(self, *args, reset: bool, force: bool, **options):
        if not settings.DEBUG and not force:
            raise CommandError("Demo data is meant for development. Use --force to run anyway.")
        if reset:
            for model in (WorkingHours, BarberService, Barber, Service, GalleryImage):
                model.objects.all().delete()  # image files go via the post_delete signal
        elif any(m.objects.exists() for m in (Service, Barber, GalleryImage)):
            self.stdout.write("Catalog already has data; use --reset to replace it.")
            return

        if reset or not SiteSettings.objects.exists():
            self._site(
                replace_images=reset
            )  # never overwrite a shop's real details without --reset
        else:
            self.stdout.write("Site settings already exist; kept (use --reset to replace).")
        services = [
            Service.objects.create(
                name_pl=pl,
                name_en=en,
                description_pl=dpl,
                description_en=den,
                duration_min=minutes,
                price_pln=Decimal(price),
                price_is_from=is_from,
                sort=i,
            )
            for i, (pl, en, dpl, den, minutes, price, is_from) in enumerate(SERVICES)
        ]
        for i, (name, bio_pl, bio_en, color) in enumerate(BARBERS):
            barber = Barber(display_name=name, bio_pl=bio_pl, bio_en=bio_en, sort=i)
            barber.photo = portrait(name[0], color)
            barber.save()
            for service in services:
                BarberService.objects.create(barber=barber, service=service)
            for weekday, shifts in HOURS[i].items():
                for start, end in shifts:
                    WorkingHours.objects.create(
                        barber=barber,
                        weekday=weekday,
                        start=time.fromisoformat(start),
                        end=time.fromisoformat(end),
                    )
        for i, (start, end) in enumerate(GALLERY_COLORS, start=1):
            item = GalleryImage(alt_pl=f"Fryzura {i}", alt_en=f"Haircut {i}", sort=i)
            item.image = gradient((600, 600), start, end)
            item.save()
        self.stdout.write(self.style.SUCCESS("Demo data created."))

    def _site(self, replace_images: bool = False) -> None:
        site = SiteSettings.load()
        site.name = "Barber Demo"
        site.tagline_pl = "Klasyczne strzyżenie i broda w centrum miasta."
        site.tagline_en = "Classic haircuts and beards in the city centre."
        site.about_pl = (
            "Jesteśmy zespołem barberów z pasją. Stawiamy na precyzję, "
            "dobrą atmosferę i punktualność."
        )
        site.about_en = (
            "We are a team of passionate barbers. We care about precision, "
            "a good atmosphere and being on time."
        )
        site.street = "ul. Przykładowa 1"
        site.postal_code = "00-001"
        site.city = "Warszawa"
        site.phone = "+48000000000"
        site.email = "kontakt@example.pl"
        # Opening hours are left empty: the page computes them from the barbers' schedules.
        site.opening_hours_pl = ""
        site.opening_hours_en = ""
        site.facebook_url = "https://www.facebook.com/"
        site.latitude = Decimal("52.229700")
        site.longitude = Decimal("21.012200")
        site.map_link_url = (
            "https://www.openstreetmap.org/?mlat=52.2297&mlon=21.0122#map=17/52.2297/21.0122"
        )
        site.map_embed_url = (
            "https://www.openstreetmap.org/export/embed.html"
            "?bbox=21.0072%2C52.2277%2C21.0172%2C52.2317&layer=mapnik&marker=52.2297%2C21.0122"
        )
        if replace_images or not site.hero_image:
            site.hero_image = neon_sign()
        if replace_images or not site.map_image:
            site.map_image = street_map()
        site.full_clean()
        site.save()
