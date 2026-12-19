from django.urls import path, register_converter
from django.utils.translation import gettext_lazy as _

from . import views


class TokenConverter:
    regex = r"[A-Za-z0-9_-]{20,100}"

    def to_python(self, value: str) -> str:
        return value

    def to_url(self, value: str) -> str:
        return value


register_converter(TokenConverter, "token")

app_name = "bookings"

urlpatterns = [
    path(_("booking/"), views.book, name="start"),
    path(_("booking/code/<uuid:public_id>/"), views.verify, name="verify"),
    path(_("booking/visit/<token:token>/"), views.manage, name="manage"),
    path(_("booking/visit/<token:token>/calendar.ics"), views.manage_ics, name="ics"),
]
