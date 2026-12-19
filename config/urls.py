from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path

from apps.core.sitemaps import StaticViewSitemap
from apps.core.views import healthz, robots_txt
from apps.notifications.views import delivery_report, outbox_view
from apps.scheduling.views import days_view, slots_view
from apps.staff.throttle import ThrottledAdminAuthenticationForm

admin.site.login_form = ThrottledAdminAuthenticationForm

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("robots.txt", robots_txt, name="robots_txt"),
    path("api/slots", slots_view, name="api_slots"),
    path("api/days", days_view, name="api_days"),
    path("dev/outbox/", outbox_view, name="dev_outbox"),
    path("sms/delivery/<str:token>/", delivery_report, name="sms_delivery"),
    path("sitemap.xml", sitemap, {"sitemaps": {"pages": StaticViewSitemap}}, name="sitemap"),
    path(settings.ADMIN_URL, admin.site.urls),
]

urlpatterns += i18n_patterns(
    path("", include("apps.core.urls")),
    path("", include("apps.bookings.urls")),
    path("", include("apps.staff.urls")),
    prefix_default_language=True,
)

if settings.DEBUG:
    # Development only; in production the reverse proxy serves MEDIA_ROOT (stage 6).
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
