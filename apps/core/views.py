import logging

from django.conf import settings
from django.db import DatabaseError, connection
from django.db.models import Exists, OuterRef
from django.http import HttpRequest, HttpResponse
from django.urls import reverse
from django.utils.translation import get_language
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django.views.generic import TemplateView

from apps.catalog.models import Barber, BarberService, Service
from apps.scheduling.models import Weekday
from apps.scheduling.services import shop_opening_hours

from .models import GalleryImage, SiteSettings
from .seo import hair_salon_jsonld

logger = logging.getLogger(__name__)


class LegalView(TemplateView):
    """Privacy policy and booking terms. Long legal texts are kept per language in
    templates (``core/legal/<page>_<lang>.html``) instead of translation catalogs."""

    page = ""

    def get_template_names(self) -> list[str]:
        lang = get_language() or "pl"
        return [f"core/legal/{self.page}_{lang}.html", f"core/legal/{self.page}_pl.html"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            site=SiteSettings.for_request(self.request),
            text_version=settings.LEGAL_TEXT_VERSION,
            hold_min=settings.BOOKING_HOLD_MIN,
            cancel_notice_hours=settings.BOOKING_CANCEL_NOTICE_MIN // 60
            if settings.BOOKING_CANCEL_NOTICE_MIN % 60 == 0
            else 0,
            cancel_notice_min=settings.BOOKING_CANCEL_NOTICE_MIN,
            retention_months=settings.DATA_RETENTION_MONTHS,
            sms_log_days=settings.SMS_LOG_RETENTION_DAYS,
            verification_days=settings.VERIFICATION_RETENTION_DAYS,
            reminders=bool(settings.BOOKING_REMINDERS_MIN),
        )
        return context


class HomeView(TemplateView):
    template_name = "core/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        site = SiteSettings.for_request(self.request)
        # One query: services plus whether each can be booked online.
        services = list(
            Service.objects.active().annotate(
                bookable=Exists(
                    BarberService.objects.filter(service=OuterRef("pk"), barber__is_active=True)
                )
            )
        )
        barbers = Barber.objects.active()
        weekly = shop_opening_hours()
        weekly_hours = []
        if any(hours for _, hours in weekly):
            weekly_hours = [
                (Weekday(day).label, ", ".join(f"{s:%H:%M}–{e:%H:%M}" for s, e in hours))
                for day, hours in weekly
            ]
        context.update(
            site=site,
            services=services,
            barbers=barbers,
            gallery=GalleryImage.objects.filter(is_active=True),
            weekly_hours=weekly_hours,
            can_book=any(service.bookable for service in services),
            jsonld_data=hair_salon_jsonld(
                self.request,
                site,
                services,
                home_url=reverse("core:home"),
                # Free-text hours win on the page, so don't publish different computed ones.
                weekly=() if site.opening_hours_lines else weekly,
            ),
        )
        return context

    def render_to_response(self, context, **response_kwargs):
        response = super().render_to_response(context, **response_kwargs)
        origin = context["site"].map_embed_origin
        if origin:
            # The interactive map is inserted only after a click; allow just its origin.
            response.csp_update = {"frame-src": [origin]}
        return response


@require_GET
def robots_txt(request: HttpRequest) -> HttpResponse:
    # The admin path is deliberately not listed: robots.txt is public.
    lines = [
        "User-agent: *",
        "Allow: /",
        f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")


@never_cache
@require_GET
def healthz(request: HttpRequest) -> HttpResponse:
    """Liveness/readiness probe for the container: checks the database connection."""
    try:
        connection.ensure_connection()
    except DatabaseError:
        logger.exception("Health check failed: database unavailable")
        return HttpResponse("db unavailable", status=503, content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")
