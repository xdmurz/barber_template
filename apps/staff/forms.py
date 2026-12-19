from datetime import timedelta

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.bookings.forms import NAME_RE
from apps.catalog.models import BarberService, Service
from apps.core.phone import E164_RE, SEPARATORS_RE, normalize_phone


class CodeForm(forms.Form):
    code = forms.CharField(
        label=_("Code from the authenticator app"),
        max_length=8,
        widget=forms.TextInput(
            attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "autofocus": True}
        ),
    )


class StaffBookingForm(forms.Form):
    barber = forms.ModelChoiceField(label=_("Barber"), queryset=None, empty_label=None)
    service = forms.ModelChoiceField(
        label=_("Service"), queryset=Service.objects.active(), empty_label=None
    )
    date = forms.DateField(
        label=_("Day"), widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    time = forms.TimeField(
        label=_("Time"), widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M")
    )
    first_name = forms.CharField(label=_("Client's first name"), max_length=50)
    phone = forms.CharField(label=_("Client's phone"), max_length=20)
    email = forms.EmailField(label=_("Client's email (optional)"), required=False)
    language = forms.ChoiceField(
        label=_("Language of messages to the client"),
        choices=settings.LANGUAGES,
        initial=settings.LANGUAGE_CODE,
    )
    notify = forms.BooleanField(
        label=_("Send the client a confirmation (SMS, email)"), required=False, initial=True
    )

    def __init__(self, *args, barbers, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["barber"].queryset = barbers

    def clean_first_name(self) -> str:
        value = " ".join(self.cleaned_data["first_name"].split())
        if not NAME_RE.fullmatch(value):
            raise ValidationError(_("Enter your first name using letters only."), code="invalid")
        return value

    def clean_phone(self) -> str:
        raw = self.cleaned_data["phone"]
        try:
            return normalize_phone(raw)
        except ValidationError as exc:
            # Staff may enter foreign numbers: only the international format is checked.
            value = SEPARATORS_RE.sub("", raw)
            if value.startswith("00"):
                value = "+" + value[2:]
            if exc.code != "country" and value.startswith(tuple(settings.BOOKING_PHONE_PREFIXES)):
                raise  # a home-country number with a mistake keeps the precise message
            if not value.isascii() or not E164_RE.fullmatch(value):
                raise ValidationError(
                    _("Enter the number with its country code, e.g. +44 20 7946 0958."),
                    code="invalid",
                ) from None
            return value

    def clean_date(self):
        value = self.cleaned_data["date"]
        today = timezone.localdate()
        if not today - timedelta(days=31) <= value <= today + timedelta(days=366):
            raise ValidationError(_("Choose a day from a month ago to a year ahead."), code="range")
        return value

    def clean(self):
        data = super().clean()
        barber, service = data.get("barber"), data.get("service")
        if (
            barber
            and service
            and not BarberService.objects.filter(barber=barber, service=service).exists()
        ):
            self.add_error("service", _("This barber does not offer this service."))
        return data
