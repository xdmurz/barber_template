import re

import pytest
from django.urls import reverse
from django.utils import translation

pytestmark = pytest.mark.django_db


def test_root_redirects_to_default_language(client):
    response = client.get("/")
    assert response.status_code == 302
    assert response["Location"] == "/pl/"


def test_root_redirect_respects_accept_language(client):
    response = client.get("/", HTTP_ACCEPT_LANGUAGE="en-GB,en;q=0.9")
    assert response["Location"] == "/en/"


@pytest.mark.parametrize(
    ("lang", "headline"),
    [("pl", "Umów się na strzyżenie online"), ("en", "Book your haircut online")],
)
def test_home_renders_in_each_language(client, lang, headline):
    response = client.get(f"/{lang}/")
    assert response.status_code == 200
    html = response.content.decode()
    assert f'<html lang="{lang}">' in html
    assert headline in html


def test_reverse_uses_active_language():
    with translation.override("en"):
        assert reverse("core:home") == "/en/"
    with translation.override("pl"):
        assert reverse("core:home") == "/pl/"


def test_language_switcher_links_to_other_language(client):
    html = client.get("/pl/").content.decode()
    assert 'href="/en/"' in html
    assert re.search(r'aria-current="true">PL<', html)


def test_hreflang_alternates_present(client):
    html = client.get("/en/").content.decode()
    assert 'hreflang="pl" href="http://testserver/pl/"' in html
    assert 'hreflang="en" href="http://testserver/en/"' in html


def test_unknown_language_prefix_is_404(client):
    assert client.get("/de/").status_code == 404
