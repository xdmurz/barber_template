import re

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.core.phone import normalize_phone
from apps.verification.codes import CODE_LENGTH

# Letters (any alphabet) with single spaces, hyphens or apostrophes between them.
NAME_RE = re.compile(r"[^\W\d_]+(?:[ '\-\u2019][^\W\d_]+)*")


class ContactForm(forms.Form):
    first_name = forms.CharField(
        label=_("First name"),
        max_length=50,
        widget=forms.TextInput(attrs={"autocomplete": "given-name"}),
    )
    phone = forms.CharField(
        label=_("Mobile phone"),
        max_length=20,
        help_text=_("We will text you a code to confirm the booking."),
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel", "inputmode": "tel"}),
    )
    email = forms.EmailField(
        label=_("Email (optional)"),
        required=False,
        max_length=254,
        help_text=_("For a confirmation with a calendar file."),
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    consent = forms.BooleanField(
        required=True,
        error_messages={"required": _("Accept the terms and privacy policy to book.")},
    )
    # Honeypot: hidden from people by CSS, bots tend to fill it in.
    website = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )

    def clean_first_name(self) -> str:
        value = " ".join(self.cleaned_data["first_name"].split())
        if not NAME_RE.fullmatch(value):
            raise ValidationError(_("Enter your first name using letters only."), code="invalid")
        return value

    def clean_phone(self) -> str:
        return normalize_phone(self.cleaned_data["phone"])

    def clean_website(self) -> str:
        if self.cleaned_data["website"]:
            raise ValidationError(_("Leave this field empty."), code="honeypot")
        return ""


class CodeForm(forms.Form):
    code = forms.CharField(
        label=_("Code from the SMS"),
        max_length=CODE_LENGTH + 4,
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "autocomplete": "one-time-code",
                "pattern": r"[0-9 ]*",
                "autofocus": True,
            }
        ),
    )

    def clean_code(self) -> str:
        value = self.cleaned_data["code"].replace(" ", "")
        if not (value.isascii() and value.isdigit() and len(value) == CODE_LENGTH):
            raise ValidationError(
                _("The code has %(n)s digits.") % {"n": CODE_LENGTH}, code="format"
            )
        return value
