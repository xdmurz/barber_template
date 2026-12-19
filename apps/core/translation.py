"""Bilingual model fields without extra dependencies.

A model stores one column per language (``name_pl``, ``name_en``) and exposes a
``Translated`` attribute (``name``) that returns the value for the active language,
falling back to the default language (Polish) when the translation is empty.
"""

from django.conf import settings
from django.utils.translation import get_language


class Translated:
    def __init__(self, base: str) -> None:
        self.base = base

    def __set_name__(self, owner: type, name: str) -> None:
        self.attr = name

    def __get__(self, obj: object, owner: type | None = None) -> object:
        if obj is None:
            return self
        lang = (get_language() or settings.LANGUAGE_CODE).split("-")[0]
        value = getattr(obj, f"{self.base}_{lang}", "")
        return value or getattr(obj, f"{self.base}_{settings.LANGUAGE_CODE}")
