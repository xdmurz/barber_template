"""Structured data (Schema.org JSON-LD) for the landing page."""

from collections.abc import Iterable
from typing import Any

from django.http import HttpRequest

from .models import SiteSettings


def _compact(data: dict[str, Any]) -> dict[str, Any]:
    """Drop empty values so search engines don't see blank properties."""
    return {k: v for k, v in data.items() if v not in (None, "", [], {})}


def _offer(service) -> dict[str, Any]:
    offer: dict[str, Any] = {
        "@type": "Offer",
        "itemOffered": {"@type": "Service", "name": service.name},
        "priceCurrency": "PLN",
    }
    price = f"{service.price_pln:.2f}"
    if service.price_is_from:
        # A starting price is not the price: tell search engines it is a minimum.
        offer["priceSpecification"] = {
            "@type": "PriceSpecification",
            "minPrice": price,
            "priceCurrency": "PLN",
        }
    else:
        offer["price"] = price
    return offer


SCHEMA_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _opening_hours(weekly: Iterable) -> list[dict[str, Any]]:
    return [
        {
            "@type": "OpeningHoursSpecification",
            "dayOfWeek": f"https://schema.org/{SCHEMA_DAYS[day]}",
            "opens": f"{start:%H:%M}",
            "closes": f"{end:%H:%M}",
        }
        for day, hours in weekly
        for start, end in hours
    ]


def hair_salon_jsonld(
    request: HttpRequest,
    site: SiteSettings,
    services: Iterable,
    home_url: str,
    weekly: Iterable = (),
) -> dict[str, Any]:
    address = _compact(
        {
            "@type": "PostalAddress",
            "streetAddress": site.street,
            "postalCode": site.postal_code,
            "addressLocality": site.city,
            "addressCountry": "PL" if (site.street or site.city) else "",
        }
    )
    geo = None
    if site.latitude is not None and site.longitude is not None:
        geo = {"@type": "GeoCoordinates", "latitude": site.latitude, "longitude": site.longitude}
    offers = [_offer(service) for service in services]
    return _compact(
        {
            "@context": "https://schema.org",
            "@type": "HairSalon",
            "name": site.name,
            "description": site.tagline,
            "url": request.build_absolute_uri(home_url),
            "telephone": site.phone,
            "email": site.email,
            "image": request.build_absolute_uri(site.hero_image.url) if site.hero_image else "",
            "address": address if len(address) > 1 else None,
            "geo": geo,
            "sameAs": [url for url in (site.facebook_url, site.instagram_url) if url],
            "openingHoursSpecification": _opening_hours(weekly),
            "hasOfferCatalog": (
                {"@type": "OfferCatalog", "name": site.name, "itemListElement": offers}
                if offers
                else None
            ),
        }
    )
