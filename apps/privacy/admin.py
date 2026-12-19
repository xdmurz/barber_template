from django.contrib import admin

from .models import Consent


@admin.register(Consent)
class ConsentAdmin(admin.ModelAdmin):
    """Proof of consent: read-only, it must not be edited after the fact."""

    list_display = ("client", "kind", "text_version", "given_at", "withdrawn_at")
    list_filter = ("kind", "text_version")
    list_select_related = ("client",)
    readonly_fields = ("client", "booking", "kind", "text_version", "given_at", "withdrawn_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
