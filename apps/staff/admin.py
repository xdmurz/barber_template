from django.contrib import admin

from .models import AccessLog, TOTPDevice


@admin.register(AccessLog)
class AccessLogAdmin(admin.ModelAdmin):
    list_display = ("at", "user", "action", "client", "booking")
    list_filter = ("action", "user")
    list_select_related = ("user", "client", "booking")
    date_hierarchy = "at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TOTPDevice)
class TOTPDeviceAdmin(admin.ModelAdmin):
    """Delete a device to let its user set up the authenticator again (lost phone)."""

    list_display = ("user", "confirmed", "created_at")
    fields = ("user", "confirmed", "created_at")
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
