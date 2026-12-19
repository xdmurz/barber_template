from django.contrib import admin
from django.db import models
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from .models import GalleryImage, SiteSettings


@admin.register(SiteSettings)
class SiteSettingsAdmin(admin.ModelAdmin):
    """Single-row settings: the list view goes straight to the edit form."""

    formfield_overrides = {models.URLField: {"assume_scheme": "https"}}

    fieldsets = (
        (None, {"fields": ("name", "hero_image")}),
        (_("Polish"), {"fields": ("tagline_pl", "about_pl", "opening_hours_pl")}),
        (_("English"), {"fields": ("tagline_en", "about_en", "opening_hours_en")}),
        (_("Contact"), {"fields": ("street", "postal_code", "city", "phone", "email")}),
        (_("Social media"), {"fields": ("facebook_url", "instagram_url")}),
        (
            _("Map"),
            {"fields": ("latitude", "longitude", "map_image", "map_link_url", "map_embed_url")},
        ),
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return not SiteSettings.objects.exists()

    def has_delete_permission(self, request: HttpRequest, obj: SiteSettings | None = None) -> bool:
        return False

    def changelist_view(self, request: HttpRequest, extra_context: dict | None = None):
        obj = SiteSettings.objects.filter(pk=SiteSettings.SINGLETON_PK).first()
        if obj is None:
            return HttpResponseRedirect(reverse("admin:core_sitesettings_add"))
        return HttpResponseRedirect(reverse("admin:core_sitesettings_change", args=[obj.pk]))


@admin.register(GalleryImage)
class GalleryImageAdmin(admin.ModelAdmin):
    list_display = ("alt_pl", "is_active", "sort")
    list_editable = ("is_active", "sort")
    list_filter = ("is_active",)
