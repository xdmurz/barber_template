import json

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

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


def _log(request, client, action) -> None:
    from apps.staff.models import AccessLog

    AccessLog.objects.create(user=request.user, client=client, action=action)


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    """The full phone is visible only on the client's page, and each opening is logged.

    Data requests (RODO): "Export data" downloads everything stored about one client as
    JSON; "Erase data" anonymizes the selected clients. Both are logged.
    """

    list_display = ("first_name", "masked_phone", "language", "created_at", "anonymized_at")
    list_filter = (("anonymized_at", admin.EmptyFieldListFilter),)
    search_fields = ("first_name", "phone")
    readonly_fields = ("created_at", "last_visit_at", "anonymized_at")
    inlines = [BookingInline]
    actions = ["export_data", "erase_data"]

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.anonymized_at:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        # Clients are erased (anonymized), never deleted: a deletion would leave the name in
        # the admin history. The permission still gates the "Erase data" action.
        if obj is not None:
            return False
        return super().has_delete_permission(request, obj)

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    @admin.action(description=_("Export data (JSON, one client)"), permissions=["change"])
    def export_data(self, request, queryset):
        from apps.privacy.retention import export_client
        from apps.staff.models import AccessLog

        if queryset.count() != 1:
            self.message_user(request, _("Select exactly one client."), messages.WARNING)
            return None
        client = queryset.get()
        if client.anonymized_at:
            self.message_user(request, _("This client's data was erased."), messages.WARNING)
            return None
        _log(request, client, AccessLog.Action.EXPORT)
        response = HttpResponse(
            json.dumps(export_client(client), ensure_ascii=False, indent=2),
            content_type="application/json; charset=utf-8",
        )
        response["Content-Disposition"] = f'attachment; filename="client-{client.pk}.json"'
        return response

    @admin.action(description=_("Erase data (anonymize)"), permissions=["delete"])
    def erase_data(self, request, queryset):
        from apps.privacy.retention import HasUpcomingVisits, anonymize_client
        from apps.staff.models import AccessLog

        if not self.has_delete_permission(request):
            raise PermissionDenied
        clients = list(queryset.filter(anonymized_at__isnull=True))
        if request.POST.get("confirm") != "yes":
            return TemplateResponse(
                request,
                "admin/bookings/client/erase_confirm.html",
                {
                    **self.admin_site.each_context(request),
                    "title": _("Erase client data"),
                    "clients": clients,
                    "opts": self.model._meta,
                    "action_checkbox_name": admin.helpers.ACTION_CHECKBOX_NAME,
                },
            )
        erased, refused = 0, []
        for client in clients:
            label = str(client)
            try:
                anonymize_client(client)
            except HasUpcomingVisits:
                refused.append(label)
                continue
            _log(request, client, AccessLog.Action.ERASE)
            erased += 1
        if erased:
            self.message_user(
                request,
                ngettext(
                    "Erased the data of %(n)d client.", "Erased the data of %(n)d clients.", erased
                )
                % {"n": erased},
                messages.SUCCESS,
            )
        if refused:
            self.message_user(
                request,
                _("Not erased, upcoming visits must be cancelled first: %(names)s")
                % {"names": ", ".join(refused)},
                messages.ERROR,
            )
        return None

    @admin.display(description=_("phone"))
    def masked_phone(self, obj):
        return mask_phone(obj.phone)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        from apps.staff.models import AccessLog

        client = self.get_object(request, object_id)
        if client is not None and not client.anonymized_at and request.method == "GET":
            AccessLog.objects.create(
                user=request.user, client=client, action=AccessLog.Action.VIEW_CLIENT
            )
        return super().change_view(request, object_id, form_url, extra_context)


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
        "cancelled_by",
        "source",
        "created_by",
    )

    @admin.display(description=_("starts at"), ordering="starts_at")
    def local_start(self, obj):
        return timezone.localtime(obj.starts_at).strftime("%Y-%m-%d %H:%M")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        # Bookings are cancelled, not deleted; old data is anonymized by retention (stage 5).
        return False
