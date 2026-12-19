from django.contrib import admin
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.phone import mask_phone

from .models import Booking, Client


class BookingInline(admin.TabularInline):
    model = Booking
    extra = 0
    fields = ("starts_at", "service", "barber", "status")
    readonly_fields = fields
    show_change_link = True
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ("first_name", "masked_phone", "language", "created_at")
    search_fields = ("first_name", "phone")
    readonly_fields = ("created_at", "last_visit_at")
    inlines = [BookingInline]

    @admin.display(description=_("phone"))
    def masked_phone(self, obj):
        return mask_phone(obj.phone)


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    """Bookings are created by clients online; staff tools for manual booking come later."""

    list_display = ("local_start", "service", "barber", "client", "status")
    list_filter = ("status", "barber", "service")
    search_fields = ("public_id", "client__phone", "client__first_name")
    list_select_related = ("service", "barber", "client")
    date_hierarchy = "starts_at"
    # Read-only: status changes go through the booking lifecycle (staff tools in stage 4).
    readonly_fields = (
        "status",
        "public_id",
        "client",
        "barber",
        "service",
        "starts_at",
        "ends_at",
        "blocked_until",
        "duration_min",
        "price_pln",
        "price_is_from",
        "language",
        "hold_expires_at",
        "created_at",
        "confirmed_at",
        "cancelled_at",
    )

    @admin.display(description=_("starts at"), ordering="starts_at")
    def local_start(self, obj):
        return timezone.localtime(obj.starts_at).strftime("%Y-%m-%d %H:%M")

    def has_add_permission(self, request):
        return False
