from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class SchedulingConfig(AppConfig):
    name = "apps.scheduling"
    label = "scheduling"
    verbose_name = _("Schedule")

    def ready(self) -> None:
        from .rules import BookingRules

        BookingRules.from_settings()  # fail at startup, not on the first request
