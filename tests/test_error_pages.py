import pytest
from django.test import Client

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("path", "lang", "text"),
    [
        ("/pl/no-such-page/", "pl", "Nie znaleziono strony"),
        ("/en/no-such-page/", "en", "Page not found"),
    ],
)
def test_404_page_is_translated_and_branded(client, path, lang, text):
    response = client.get(path)
    assert response.status_code == 404
    html = response.content.decode()
    assert f'<html lang="{lang}">' in html
    assert text in html
    assert "css/base.css" in html


def test_404_page_offers_other_language_home(client):
    html = client.get("/pl/no-such-page/?q=x").content.decode()
    assert '<a class="lang-switch__item" href="/en/" hreflang="en" lang="en">EN</a>' in html
    assert 'hreflang="en" href="http://testserver/en/"' in html
    assert "q=x" not in html


def test_500_page_is_translated(settings):
    from django.urls import path

    def boom(request):
        raise RuntimeError("boom")

    settings.ROOT_URLCONF = type("urls", (), {"urlpatterns": [path("boom", boom)]})
    response = Client(raise_request_exception=False).get("/boom", HTTP_ACCEPT_LANGUAGE="pl")
    assert response.status_code == 500
    assert "Coś poszło nie tak" in response.content.decode()
