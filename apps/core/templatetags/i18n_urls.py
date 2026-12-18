from django import template
from django.http import HttpRequest
from django.urls import reverse, translate_url
from django.utils import translation

register = template.Library()


@register.simple_tag(takes_context=True)
def url_in_language(context: template.Context, language_code: str) -> str:
    """Return the current page path in another language (no language cookie needed).

    The query string is dropped on purpose: alternates must point at the canonical page.
    A path that does not resolve (e.g. on a 404 page) falls back to that language's home.
    """
    request: HttpRequest | None = context.get("request")
    if request is None:
        return "/"
    translated = translate_url(request.path, language_code)
    if translated == request.path and language_code != translation.get_language():
        with translation.override(language_code):
            return reverse("core:home")
    return translated
