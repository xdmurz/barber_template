from django.urls import path
from django.utils.translation import gettext_lazy as _

from .views import HomeView, LegalView

app_name = "core"

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path(_("privacy-policy/"), LegalView.as_view(page="privacy"), name="privacy"),
    path(_("terms/"), LegalView.as_view(page="terms"), name="terms"),
]
