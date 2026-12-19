from itertools import pairwise

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.catalog.models import Barber

from . import slots


class Weekday(models.IntegerChoices):
    MONDAY = 0, _("Monday")
    TUESDAY = 1, _("Tuesday")
    WEDNESDAY = 2, _("Wednesday")
    THURSDAY = 3, _("Thursday")
    FRIDAY = 4, _("Friday")
    SATURDAY = 5, _("Saturday")
    SUNDAY = 6, _("Sunday")


def overlapping(intervals: list[tuple]) -> bool:
    """True if any two (start, end) pairs overlap."""
    return any(prev[1] > cur[0] for prev, cur in pairwise(sorted(intervals)))


class WorkingHours(models.Model):
    """A barber's regular weekly hours. Several rows per day make a split shift."""

    barber = models.ForeignKey(
        Barber, on_delete=models.CASCADE, related_name="working_hours", verbose_name=_("barber")
    )
    weekday = models.PositiveSmallIntegerField(_("day of the week"), choices=Weekday.choices)
    start = models.TimeField(_("from"))
    end = models.TimeField(_("to"))

    class Meta:
        ordering = ["barber", "weekday", "start"]
        verbose_name = _("working hours")
        verbose_name_plural = _("working hours")
        constraints = [
            models.CheckConstraint(
                condition=Q(end__gt=F("start")), name="workinghours_end_after_start"
            ),
            models.CheckConstraint(
                condition=Q(weekday__gte=0, weekday__lte=6), name="workinghours_weekday_range"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.barber} {self.get_weekday_display()} {self.start:%H:%M}–{self.end:%H:%M}"

    # Set by the admin inline formset, which checks overlaps across the submitted rows
    # itself (the rows in the database may be about to change or be deleted).
    overlap_checked_elsewhere = False

    def clean(self) -> None:
        if self.start and self.end and self.end <= self.start:
            raise ValidationError({"end": _("The end time must be later than the start time.")})
        if self.overlap_checked_elsewhere:
            return
        if not (self.barber_id and self.start and self.end) or self.weekday is None:
            return
        others = WorkingHours.objects.filter(barber_id=self.barber_id, weekday=self.weekday)
        if self.pk:
            others = others.exclude(pk=self.pk)
        rows = [(o.start, o.end) for o in others] + [(self.start, self.end)]
        if overlapping(rows):
            raise ValidationError(_("These hours overlap other hours on the same day."))


class ScheduleException(models.Model):
    """A change for one date: for one barber, or for the whole shop when barber is empty."""

    class Kind(models.TextChoices):
        DAY_OFF = slots.DAY_OFF, _("Day off")
        CUSTOM_HOURS = slots.CUSTOM_HOURS, _("Different hours")
        BREAK = slots.BREAK, _("Break")

    barber = models.ForeignKey(
        Barber,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="schedule_exceptions",
        verbose_name=_("barber"),
        help_text=_("Leave empty for the whole shop (e.g. a public holiday)."),
    )
    date = models.DateField(_("date"))
    kind = models.CharField(_("type"), max_length=20, choices=Kind.choices)
    start = models.TimeField(_("from"), null=True, blank=True)
    end = models.TimeField(_("to"), null=True, blank=True)
    note = models.CharField(_("note"), max_length=200, blank=True)

    class Meta:
        ordering = ["date", "start"]
        verbose_name = _("schedule exception")
        verbose_name_plural = _("schedule exceptions")
        indexes = [models.Index(fields=["date", "barber"])]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(kind=slots.DAY_OFF, start__isnull=True, end__isnull=True)
                    | (
                        ~Q(kind=slots.DAY_OFF)
                        & Q(start__isnull=False, end__isnull=False, end__gt=F("start"))
                    )
                ),
                name="scheduleexception_times_match_kind",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=[slots.DAY_OFF, slots.CUSTOM_HOURS, slots.BREAK]),
                name="scheduleexception_kind_valid",
            ),
        ]

    def __str__(self) -> str:
        who = self.barber or _("Whole shop")
        return f"{self.date} {who}: {self.get_kind_display()}"

    def clean(self) -> None:
        if self.kind == self.Kind.DAY_OFF:
            if self.start or self.end:
                raise ValidationError(_("A day off has no hours: leave “from” and “to” empty."))
            return
        if not (self.start and self.end):
            raise ValidationError(_("Enter both “from” and “to”."))
        if self.end <= self.start:
            raise ValidationError({"end": _("The end time must be later than the start time.")})

    def as_rule(self) -> slots.DayRule:
        return slots.DayRule(self.kind, self.start, self.end, shop_wide=self.barber_id is None)
