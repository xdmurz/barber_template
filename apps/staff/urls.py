from django.urls import path
from django.utils.translation import gettext_lazy as _

from . import views

app_name = "staff"

urlpatterns = [
    path(_("staff/"), views.day_view, name="day"),
    path(_("staff/login/"), views.LoginView.as_view(), name="login"),
    path(_("staff/logout/"), views.LogoutView.as_view(), name="logout"),
    path(_("staff/two-factor/"), views.two_factor, name="two_factor"),
    path(_("staff/new/"), views.new_booking, name="new_booking"),
    path(_("staff/visit/<uuid:public_id>/"), views.booking_action, name="booking_action"),
]
