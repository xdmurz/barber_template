from django.contrib import admin
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet
from django.utils.translation import gettext_lazy as _

from apps.catalog.admin import BarberAdmin
from apps.catalog.models import Barber

from .models import ScheduleException, Weekday, WorkingHours, overlapping


class WorkingHoursFormSet(BaseInlineFormSet):
    """Reject overlapping hours on the same day, judged on the submitted rows as a whole."""

    def _construct_form(self, i, **kwargs):
        form = super()._construct_form(i, **kwargs)
        form.instance.overlap_checked_elsewhere = True
        return form

    def clean(self) -> None:
        super().clean()
        per_day: dict[int, list[tuple]] = {}
        for form in self.forms:
            data = getattr(form, "cleaned_data", None)
            if not data or data.get("DELETE") or form.errors:
                continue  # invalid rows already show their own errors
            if data.get("weekday") is None or not data.get("start") or not data.get("end"):
                continue
            per_day.setdefault(data["weekday"], []).append((data["start"], data["end"]))
        clashes = [Weekday(day).label for day, rows in per_day.items() if overlapping(rows)]
        if clashes:
            raise ValidationError(
                _("Hours overlap on: %(days)s.") % {"days": ", ".join(str(d) for d in clashes)}
            )


class WorkingHoursInline(admin.TabularInline):
    model = WorkingHours
    formset = WorkingHoursFormSet
    extra = 0
    ordering = ("weekday", "start")


class ScheduleExceptionInline(admin.TabularInline):
    model = ScheduleException
    extra = 0
    fields = ("date", "kind", "start", "end", "note")
    ordering = ("-date",)


admin.site.unregister(Barber)


@admin.register(Barber)
class BarberWithScheduleAdmin(BarberAdmin):
    inlines = (*BarberAdmin.inlines, WorkingHoursInline, ScheduleExceptionInline)


@admin.register(ScheduleException)
class ScheduleExceptionAdmin(admin.ModelAdmin):
    list_display = ("date", "who", "kind", "start", "end", "note")
    list_filter = ("kind", "barber")
    date_hierarchy = "date"
    ordering = ("-date",)

    @admin.display(description=_("for"), ordering="barber")
    def who(self, obj: ScheduleException) -> str:
        return str(obj.barber) if obj.barber else str(_("Whole shop"))
