from django.contrib.sitemaps import Sitemap
from django.urls import reverse


class StaticViewSitemap(Sitemap):
    """Public pages in every language, with hreflang alternates and x-default."""

    i18n = True
    alternates = True
    x_default = True
    changefreq = "weekly"
    priority = 1.0

    def items(self) -> list[str]:
        return ["core:home"]

    def location(self, item: str) -> str:
        return reverse(item)
