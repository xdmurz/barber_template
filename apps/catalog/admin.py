from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from .models import Barber, BarberService, Service


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ("name_pl", "duration_min", "price_pln", "price_is_from", "is_active", "sort")
    list_editable = ("is_active", "sort")
    list_filter = ("is_active",)
    search_fields = ("name_pl", "name_en")
    fieldsets = (
        (_("Polish"), {"fields": ("name_pl", "description_pl")}),
        (_("English"), {"fields": ("name_en", "description_en")}),
        (None, {"fields": ("duration_min", "price_pln", "price_is_from", "is_active", "sort")}),
    )


class BarberServiceInline(admin.TabularInline):
    model = BarberService
    extra = 0
    autocomplete_fields = ("service",)


@admin.register(Barber)
class BarberAdmin(admin.ModelAdmin):
    list_display = ("display_name", "is_active", "sort")
    list_editable = ("is_active", "sort")
    list_filter = ("is_active",)
    search_fields = ("display_name",)
    inlines = (BarberServiceInline,)
    fieldsets = (
        (None, {"fields": ("display_name", "photo", "is_active", "sort", "user")}),
        (_("Polish"), {"fields": ("bio_pl",)}),
        (_("English"), {"fields": ("bio_en",)}),
    )
    raw_id_fields = ("user",)
