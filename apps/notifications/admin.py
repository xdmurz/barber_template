from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from apps.core.phone import mask_phone

from .models import SmsMessage


@admin.register(SmsMessage)
class SmsMessageAdmin(admin.ModelAdmin):
    """SMS log: read-only. Shows whether messages really went out."""

    list_display = ("created_at", "kind", "masked_phone", "status", "backend", "booking")
    list_filter = ("status", "kind", "backend")
    list_select_related = ("booking",)
    # The full number is not shown (staff phone access is logged from stage 4).
    fields = readonly_fields = [
        "masked_phone" if f.name == "phone" else f.name
        for f in SmsMessage._meta.fields
        if f.name != "id"
    ]
    search_fields = ("provider_id",)
    date_hierarchy = "created_at"

    @admin.display(description=_("phone"))
    def masked_phone(self, obj):
        return mask_phone(obj.phone)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
