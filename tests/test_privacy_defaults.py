"""Privacy by default: public pages set no cookies and load nothing from third parties."""

import re

import pytest

pytestmark = pytest.mark.django_db

PUBLIC_PAGES = ["/pl/", "/en/"]


@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_public_pages_set_no_cookies(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert not response.cookies, f"unexpected cookies: {list(response.cookies)}"


@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_public_pages_reference_no_third_party_resources(client, path):
    html = client.get(path).content.decode()
    # Resources loaded by the browser: src=, <link href=>, CSS url(); absolute
    # URLs are allowed only for the site's own host (hreflang alternates).
    absolute_urls = re.findall(r'(?:src|href)="(https?://[^"]+)"', html)
    foreign = [u for u in absolute_urls if not u.startswith("http://testserver/")]
    assert not foreign, f"third-party URLs found: {foreign}"
    protocol_relative = re.findall(r'(?:src|href)="(//[^"]*)"', html)
    assert not protocol_relative, f"protocol-relative URLs found: {protocol_relative}"
