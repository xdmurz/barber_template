import logging

from django.db import DatabaseError, connection
from django.http import HttpRequest, HttpResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django.views.generic import TemplateView

logger = logging.getLogger(__name__)


class HomeView(TemplateView):
    template_name = "core/home.html"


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
