"""Privacy by default: public pages set no cookies and load nothing from third parties.

Plain links (<a href>) to Facebook or a map are allowed: they load nothing until clicked.
What must stay first-party is everything the browser fetches on its own.
"""

import re

import pytest

pytestmark = pytest.mark.django_db

PUBLIC_PAGES = ["/pl/", "/en/", "/pl/no-such-page/"]


def loaded_resources(html: str) -> list[str]:
    """URLs the browser requests without a click: src, srcset, <link href>, CSS url()."""
    urls = re.findall(r'\ssrc="([^"]*)"', html)
    for srcset in re.findall(r'\ssrcset="([^"]*)"', html):
        urls += [part.strip().split(" ")[0] for part in srcset.split(",")]
    urls += re.findall(r'<link\b[^>]*\shref="([^"]*)"[^>]*rel="(?:stylesheet|preload|icon)"', html)
    urls += re.findall(r'<link\b[^>]*rel="(?:stylesheet|preload|icon)"[^>]*\shref="([^"]*)"', html)
    urls += re.findall(r"url\(([^)]*)\)", html)
    return urls


def is_first_party(url: str) -> bool:
    url = url.strip("'\"")
    if url.startswith("//"):
        return False
    return not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) or url.startswith(
        ("http://testserver/", "data:")
    )


@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_public_pages_set_no_cookies(client, site, catalog, path):
    response = client.get(path)
    assert response.status_code in (200, 404)
    assert not response.cookies, f"unexpected cookies: {list(response.cookies)}"


@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_public_pages_load_no_third_party_resources(client, site, catalog, path):
    html = client.get(path).content.decode()
    resources = loaded_resources(html)
    assert any("/static/css/" in url for url in resources)  # the scan actually finds things
    foreign = [url for url in resources if not is_first_party(url)]
    assert not foreign, f"third-party resources found: {foreign}"
    assert "<iframe" not in html


def test_stylesheets_load_nothing_from_third_parties():
    from pathlib import Path

    from django.conf import settings

    css_files = list((Path(settings.BASE_DIR) / "static" / "css").glob("*.css"))
    assert css_files
    for css in css_files:
        text = css.read_text(encoding="utf-8")
        assert "@import" not in text, css.name
        for url in re.findall(r"url\(([^)]*)\)", text):
            assert is_first_party(url), f"{css.name}: {url}"


@pytest.mark.parametrize(
    ("url", "first_party"),
    [
        ("/static/css/base.css", True),
        ("http://testserver/media/a.webp", True),
        ("data:image/png;base64,xx", True),
        ("//cdn.example.com/x.js", False),
        ("https://fonts.googleapis.com/css", False),
    ],
)
def test_first_party_detection(url, first_party):
    assert is_first_party(url) is first_party
