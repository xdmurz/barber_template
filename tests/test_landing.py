import json
import re

import pytest

from apps.core.models import SiteSettings

pytestmark = pytest.mark.django_db


def get_html(client, path="/pl/") -> str:
    response = client.get(path)
    assert response.status_code == 200
    return response.content.decode()


def test_empty_site_renders_with_defaults(client):
    html = get_html(client)
    assert '<h1 id="shop-name" class="sign__name">Barbershop</h1>' in html
    assert 'id="services"' not in html
    assert 'id="team"' not in html
    assert 'id="gallery"' not in html
    assert "data-map" not in html
    assert 'id="contact"' not in html
    assert 'href="#contact"' not in html
    assert "js/map.js" not in html


def test_landing_shows_active_catalog_in_order(client, site, catalog):
    html = get_html(client)
    assert html.index("Strzyżenie") < html.index("Golenie")
    assert "Ukryta usługa" not in html
    assert "Kuba" in html
    assert "Były barber" not in html
    assert "90 zł" in html
    assert "od 70,50 zł" in html
    assert "45 min" in html


def test_landing_in_english(client, site, catalog):
    html = get_html(client, "/en/")
    assert "Haircut" in html
    assert "Golenie" in html  # Polish fallback for a missing translation
    assert "from 70.50 zł" in html
    assert "Best cuts" in html
    assert "Price list" in html


def test_landing_polish_ui_strings(client, site, catalog):
    html = get_html(client, "/pl/")
    for text in ("Cennik", "Barberzy", "Galeria", "Jak do nas trafić", "Godziny otwarcia"):
        assert text in html


def test_contact_details(client, site):
    html = get_html(client)
    assert 'href="tel:+48500600700"' in html
    assert "+48 500 600 700" in html
    assert 'href="mailto:hello@example.pl"' in html
    assert "ul. Testowa 5" in html
    assert "Pn–Pt 9–19" in html


def test_map_loads_only_on_click(client, site):
    response = client.get("/pl/")
    html = response.content.decode()
    assert "<iframe" not in html
    assert f'data-map-embed="{site.map_embed_url.replace("&", "&amp;")}"' in html
    assert re.search(r"<button[^>]*data-map-embed[^>]*hidden", html)  # shown by JS only
    assert "js/map.js" in html
    csp = response["Content-Security-Policy"]
    assert "frame-src https://www.openstreetmap.org;" in csp
    assert "'none' https" not in csp


def test_csp_frame_src_stays_none_without_map(client, site):
    site.map_embed_url = ""
    site.save()
    csp = client.get("/pl/")["Content-Security-Policy"]
    assert "frame-src 'none'" in csp
    assert "frame-src 'none'" in client.get("/en/no-such-page/")["Content-Security-Policy"]


def test_user_content_is_escaped(client, site):
    site.name = '<script>alert("x")</script>'
    site.tagline_pl = "</script><img src=x onerror=alert(1)>"
    site.save()
    html = get_html(client)
    assert '<script>alert("x")</script>' not in html
    assert "<img src=x" not in html


def test_jsonld_hair_salon(client, site, catalog):
    html = get_html(client)
    match = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    data = json.loads(match.group(1))
    assert data["@type"] == "HairSalon"
    assert data["name"] == "Test Barber"
    assert data["telephone"] == "+48500600700"
    assert data["address"]["postalCode"] == "00-950"
    assert data["address"]["addressCountry"] == "PL"
    assert data["geo"]["latitude"] == "52.229700"
    assert data["sameAs"] == [site.facebook_url, site.instagram_url]
    offers = data["hasOfferCatalog"]["itemListElement"]
    assert [o["itemOffered"]["name"] for o in offers] == ["Strzyżenie", "Golenie"]
    assert offers[0]["price"] == "90.00"
    # "from" price: a minimum, not an exact price
    assert "price" not in offers[1]
    assert offers[1]["priceSpecification"]["minPrice"] == "70.50"
    assert data["url"] == "http://testserver/pl/"


def test_jsonld_cannot_break_out_of_script(client, site):
    site.name = "</script><script>alert(1)</script>"
    site.save()
    html = get_html(client)
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
    assert json.loads(block)["name"] == site.name
    assert "<script>alert(1)" not in html


def test_jsonld_omits_empty_fields(client):
    SiteSettings(name="Minimal").save()
    html = get_html(client)
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
    data = json.loads(block)
    assert set(data) == {"@context", "@type", "name", "url"}


def test_landing_query_count(client, site, catalog, django_assert_max_num_queries):
    # site settings, services, barbers, gallery, working hours
    with django_assert_max_num_queries(5):
        client.get("/pl/")


def test_seo_meta(client, site):
    html = get_html(client, "/en/?utm_source=x")
    assert '<link rel="canonical" href="http://testserver/en/">' in html
    assert '<meta property="og:title" content="Test Barber">' in html
    assert 'hreflang="x-default" href="http://testserver/"' in html
    assert "utm_source" not in html


def test_sitemap_lists_both_languages_with_alternates(client):
    response = client.get("/sitemap.xml")
    assert response.status_code == 200
    xml = response.content.decode()
    assert "<loc>http://testserver/pl/</loc>" in xml
    assert "<loc>http://testserver/en/</loc>" in xml
    assert 'hreflang="x-default"' in xml


def test_robots_txt_points_to_sitemap_and_hides_admin(client, settings):
    response = client.get("/robots.txt")
    assert response["Content-Type"].startswith("text/plain")
    body = response.content.decode()
    assert "Sitemap: http://testserver/sitemap.xml" in body
    assert settings.ADMIN_URL not in body
