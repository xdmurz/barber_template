import json
from decimal import Decimal, InvalidOperation

from django import template
from django.core.serializers.json import DjangoJSONEncoder
from django.utils.formats import number_format
from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe

register = template.Library()

# Same escaping as Django's json_script: makes the JSON safe inside <script>.
_JSON_SCRIPT_ESCAPES = {ord(">"): "\\u003E", ord("<"): "\\u003C", ord("&"): "\\u0026"}


@register.filter
def pln(value: object) -> str:
    """Format an amount in złoty for the active locale: 80 zł, 80,50 zł / 80.50 zł."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return ""
    places = 0 if amount == amount.to_integral_value() else 2
    return f"{number_format(amount, places, use_l10n=True)} zł"


@register.filter
def phone_display(value: str) -> str:
    """+48123456789 → +48 123 456 789; other numbers are returned unchanged."""
    if value and value.startswith("+48") and len(value) == 12:
        digits = value[3:]
        return f"+48 {digits[:3]} {digits[3:6]} {digits[6:]}"
    return value


@register.simple_tag
def jsonld(data: dict) -> SafeString:
    """Render structured data as a JSON-LD block (a data block: not executed, CSP-safe)."""
    payload = json.dumps(data, cls=DjangoJSONEncoder, ensure_ascii=False)
    # Safe: <, > and & are escaped above, so the payload cannot close the script element.
    escaped = mark_safe(payload.translate(_JSON_SCRIPT_ESCAPES))  # noqa: S308
    return format_html('<script type="application/ld+json">{}</script>', escaped)
