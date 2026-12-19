from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from .images import RandomName, SanitizedImagesMixin, validate_image_size
from .translation import Translated

phone_validator = RegexValidator(
    r"^\+[1-9]\d{6,14}$",
    _("Enter the phone number in international format, e.g. +48123456789."),
)
postal_code_validator = RegexValidator(r"^\d{2}-\d{3}$", _("Use the format 00-000."))

# Interactive maps that may be embedded (loaded only after a click). Each entry is
# (origin, required path prefix); the origin is added to the page's CSP frame-src.
MAP_EMBED_PROVIDERS = (
    ("https://www.openstreetmap.org", "/export/embed.html"),
    ("https://www.google.com", "/maps/embed"),
)


def map_embed_origin(url: str) -> str | None:
    """Return the allowed origin of a map embed URL, or None if it is not allowed."""
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    for allowed_origin, path_prefix in MAP_EMBED_PROVIDERS:
        if origin == allowed_origin and parts.path.startswith(path_prefix):
            return origin
    return None


def validate_map_embed_url(url: str) -> None:
    if map_embed_origin(url) is None:
        raise ValidationError(
            _("Use an embed link from OpenStreetMap (Share → HTML) or Google Maps (Embed a map).")
        )


class SiteSettings(SanitizedImagesMixin, models.Model):
    """The shop's public details. A single row (pk=1), edited in the admin."""

    SINGLETON_PK = 1

    name = models.CharField(_("shop name"), max_length=100, default="Barbershop")
    tagline_pl = models.CharField(_("tagline (Polish)"), max_length=200, blank=True)
    tagline_en = models.CharField(_("tagline (English)"), max_length=200, blank=True)
    about_pl = models.TextField(_("about (Polish)"), blank=True)
    about_en = models.TextField(_("about (English)"), blank=True)

    street = models.CharField(_("street and number"), max_length=200, blank=True)
    postal_code = models.CharField(
        _("postal code"), max_length=6, blank=True, validators=[postal_code_validator]
    )
    city = models.CharField(_("city"), max_length=100, blank=True)
    phone = models.CharField(_("phone"), max_length=16, blank=True, validators=[phone_validator])
    email = models.EmailField(_("email"), blank=True)
    opening_hours_pl = models.TextField(
        _("opening hours (Polish)"), blank=True, help_text=_("One line per row, e.g. Mon–Fri 9–19.")
    )
    opening_hours_en = models.TextField(_("opening hours (English)"), blank=True)

    facebook_url = models.URLField(_("Facebook page"), blank=True)
    instagram_url = models.URLField(_("Instagram profile"), blank=True)

    hero_image = models.ImageField(
        _("hero image"),
        upload_to=RandomName("site"),
        blank=True,
        validators=[validate_image_size],
    )
    latitude = models.DecimalField(
        _("latitude"), max_digits=9, decimal_places=6, null=True, blank=True
    )
    longitude = models.DecimalField(
        _("longitude"), max_digits=9, decimal_places=6, null=True, blank=True
    )
    map_image = models.ImageField(
        _("static map image"),
        upload_to=RandomName("site"),
        blank=True,
        validators=[validate_image_size],
        help_text=_("Shown by default instead of an interactive map: no third-party requests."),
    )
    map_link_url = models.URLField(
        _("link to the map"), blank=True, help_text=_("Opens the shop's location in a new tab.")
    )
    map_embed_url = models.URLField(
        _("interactive map embed link"),
        blank=True,
        max_length=1000,
        validators=[validate_map_embed_url],
        help_text=_("Loaded only after the visitor clicks “Show interactive map”."),
    )

    sanitized_image_fields = ("hero_image", "map_image")

    tagline = Translated("tagline")
    about = Translated("about")
    opening_hours = Translated("opening_hours")

    class Meta:
        verbose_name = _("site settings")
        verbose_name_plural = _("site settings")
        constraints = [
            models.CheckConstraint(condition=models.Q(pk=1), name="sitesettings_singleton"),
        ]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        self.pk = self.SINGLETON_PK
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> "SiteSettings":
        """Return the saved settings, or unsaved defaults (no write on a read)."""
        return cls.objects.filter(pk=cls.SINGLETON_PK).first() or cls(pk=cls.SINGLETON_PK)

    @classmethod
    def for_request(cls, request) -> "SiteSettings":
        """Load once per request and reuse (context processor and views share it)."""
        if not hasattr(request, "_site_settings"):
            request._site_settings = cls.load()
        return request._site_settings

    @property
    def has_contact_details(self) -> bool:
        fields = (self.street, self.city, self.phone, self.email, self.facebook_url,
                  self.instagram_url, self.opening_hours, self.map_image, self.map_embed_url,
                  self.map_link_url)  # fmt: skip
        return any(fields)

    @property
    def opening_hours_lines(self) -> list[str]:
        """Free-text hours; when empty, the page shows hours computed from the schedule."""
        return [line.strip() for line in self.opening_hours.splitlines() if line.strip()]

    @property
    def map_embed_origin(self) -> str | None:
        return map_embed_origin(self.map_embed_url) if self.map_embed_url else None


class GalleryImage(SanitizedImagesMixin, models.Model):
    image = models.ImageField(
        _("image"), upload_to=RandomName("gallery"), validators=[validate_image_size]
    )
    alt_pl = models.CharField(
        _("description (Polish)"),
        max_length=200,
        help_text=_("Short description for screen readers and search engines."),
    )
    alt_en = models.CharField(_("description (English)"), max_length=200, blank=True)
    is_active = models.BooleanField(_("visible"), default=True)
    sort = models.PositiveSmallIntegerField(_("order"), default=0)

    sanitized_image_fields = ("image",)

    alt = Translated("alt")

    class Meta:
        ordering = ["sort", "id"]
        verbose_name = _("gallery image")
        verbose_name_plural = _("gallery")

    def __str__(self) -> str:
        return self.alt_pl
