import logging

from django.db import DatabaseError, connection
from django.http import HttpRequest, HttpResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django.views.generic import TemplateView

from apps.catalog.models import Barber, Service

from .models import GalleryImage, SiteSettings
from .seo import hair_salon_jsonld

logger = logging.getLogger(__name__)


class HomeView(TemplateView):
    template_name = "core/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        site = SiteSettings.for_request(self.request)
        services = list(Service.objects.active())
        barbers = Barber.objects.active()
        context.update(
            site=site,
            services=services,
            barbers=barbers,
            gallery=GalleryImage.objects.filter(is_active=True),
            jsonld_data=hair_salon_jsonld(
                self.request, site, services, home_url=reverse("core:home")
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
