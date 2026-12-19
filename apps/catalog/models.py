from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.images import RandomName, SanitizedImagesMixin, validate_image_size
from apps.core.translation import Translated

DURATION_VALIDATORS = [MinValueValidator(5), MaxValueValidator(480)]
PRICE_VALIDATORS = [MinValueValidator(Decimal("0"))]


class ActiveQuerySet(models.QuerySet):
    def active(self) -> "ActiveQuerySet":
        return self.filter(is_active=True)


class Service(models.Model):
    name_pl = models.CharField(_("name (Polish)"), max_length=100)
    name_en = models.CharField(_("name (English)"), max_length=100, blank=True)
    description_pl = models.CharField(_("description (Polish)"), max_length=300, blank=True)
    description_en = models.CharField(_("description (English)"), max_length=300, blank=True)
    duration_min = models.PositiveSmallIntegerField(
        _("duration (minutes)"), validators=DURATION_VALIDATORS
    )
    price_pln = models.DecimalField(
        _("price (PLN)"), max_digits=7, decimal_places=2, validators=PRICE_VALIDATORS
    )
    price_is_from = models.BooleanField(
        _("price “from”"), default=False, help_text=_("Show the price as a starting price.")
    )
    is_active = models.BooleanField(_("active"), default=True)
    sort = models.PositiveSmallIntegerField(_("order"), default=0)

    name = Translated("name")
    description = Translated("description")

    objects = ActiveQuerySet.as_manager()

    class Meta:
        ordering = ["sort", "id"]
        verbose_name = _("service")
        verbose_name_plural = _("services")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(duration_min__gte=5, duration_min__lte=480),
                name="service_duration_range",
            ),
            models.CheckConstraint(
                condition=models.Q(price_pln__gte=0), name="service_price_gte_0"
            ),
        ]

    def __str__(self) -> str:
        return self.name_pl


class Barber(SanitizedImagesMixin, models.Model):
    display_name = models.CharField(_("display name"), max_length=100)
    photo = models.ImageField(
        _("photo"), upload_to=RandomName("barbers"), blank=True, validators=[validate_image_size]
    )
    bio_pl = models.TextField(_("bio (Polish)"), blank=True)
    bio_en = models.TextField(_("bio (English)"), blank=True)
    is_active = models.BooleanField(_("active"), default=True)
    sort = models.PositiveSmallIntegerField(_("order"), default=0)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name=_("staff account"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="barber_profile",
    )
    services = models.ManyToManyField(
        Service, through="BarberService", related_name="barbers", verbose_name=_("services")
    )

    sanitized_image_fields = ("photo",)

    bio = Translated("bio")

    objects = ActiveQuerySet.as_manager()

    class Meta:
        ordering = ["sort", "id"]
        verbose_name = _("barber")
        verbose_name_plural = _("barbers")

    def __str__(self) -> str:
        return self.display_name


class BarberService(models.Model):
    """A service a barber performs, optionally with their own duration or price."""

    barber = models.ForeignKey(Barber, on_delete=models.CASCADE, verbose_name=_("barber"))
    service = models.ForeignKey(Service, on_delete=models.CASCADE, verbose_name=_("service"))
    duration_min_override = models.PositiveSmallIntegerField(
        _("own duration (minutes)"), null=True, blank=True, validators=DURATION_VALIDATORS
    )
    price_pln_override = models.DecimalField(
        _("own price (PLN)"),
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        validators=PRICE_VALIDATORS,
    )

    class Meta:
        verbose_name = _("barber's service")
        verbose_name_plural = _("barber's services")
        constraints = [
            models.UniqueConstraint(fields=["barber", "service"], name="unique_barber_service"),
            models.CheckConstraint(
                condition=models.Q(duration_min_override__isnull=True)
                | models.Q(duration_min_override__gte=5, duration_min_override__lte=480),
                name="barberservice_duration_range",
            ),
            models.CheckConstraint(
                condition=models.Q(price_pln_override__isnull=True)
                | models.Q(price_pln_override__gte=0),
                name="barberservice_price_gte_0",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.barber} – {self.service}"

    @property
    def duration_min(self) -> int:
        return self.duration_min_override or self.service.duration_min

    @property
    def price_pln(self) -> Decimal:
        if self.price_pln_override is not None:
            return self.price_pln_override
        return self.service.price_pln
