"""Production settings must refuse unsafe configuration."""

import importlib
import sys

import pytest
from django.core.exceptions import ImproperlyConfigured

GOOD_ENV = {
    "DJANGO_SECRET_KEY": "k3Jq9-Zr7_Lp2Wx8Vb4Nm6Tc1Yd5Hf0Gs" * 2,
    "DJANGO_ALLOWED_HOSTS": "example.pl",
    "DJANGO_ADMIN_URL": "panel-test/",
    "DATABASE_URL": "postgres://u:p@localhost:5432/db",
}


def load_prod(monkeypatch, **overrides):
    for key, value in {**GOOD_ENV, **overrides}.items():
        monkeypatch.setenv(key, value)
    for name in ("config.settings.prod", "config.settings.base"):
        sys.modules.pop(name, None)
    try:
        return importlib.import_module("config.settings.prod")
    finally:
        # Do not leak the freshly imported modules into other tests.
        for name in ("config.settings.prod", "config.settings.base"):
            sys.modules.pop(name, None)


def test_prod_settings_load_with_safe_env(monkeypatch):
    prod = load_prod(monkeypatch)
    assert prod.DEBUG is False
    assert prod.SESSION_COOKIE_SECURE is True
    assert prod.CSRF_COOKIE_SECURE is True
    assert prod.SECURE_SSL_REDIRECT is True
    assert prod.SECURE_HSTS_SECONDS >= 31536000


@pytest.mark.parametrize(
    "overrides",
    [
        {"DJANGO_ALLOWED_HOSTS": ""},
        {"DJANGO_SECRET_KEY": "short"},
        {"DJANGO_SECRET_KEY": "django-insecure-" + "k3Jq9-Zr7_Lp2Wx8Vb4Nm6Tc1Yd5Hf0Gs" * 2},
        {"DJANGO_SECRET_KEY": "x" * 64},  # long but not random
        {"DJANGO_ADMIN_URL": "admin/"},
        {"DJANGO_ADMIN_URL": "admin"},
        {"DJANGO_ADMIN_URL": "Admin/"},
        {"DJANGO_ADMIN_URL": "panel-test"},  # missing trailing slash
        {"DJANGO_ADMIN_URL": "/panel-test/"},
        {"DJANGO_ADMIN_URL": "pl/"},  # would shadow the Polish site
        {"DJANGO_ADMIN_URL": "EN/"},
        {"DJANGO_ADMIN_URL": "static/"},
        {"DJANGO_ADMIN_URL": "healthz/"},
        {"DJANGO_ADMIN_URL": "api/"},
    ],
)
def test_prod_settings_reject_unsafe_env(monkeypatch, overrides):
    with pytest.raises(ImproperlyConfigured):
        load_prod(monkeypatch, **overrides)
