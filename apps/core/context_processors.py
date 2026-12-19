from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from .models import SiteSettings


def site(request: HttpRequest) -> dict[str, SiteSettings]:
    """Expose the shop's public details to every template as ``site``.

    Lazy: pages that never use ``site`` (e.g. the admin) run no query.
    """
    return {"site": SimpleLazyObject(lambda: SiteSettings.for_request(request))}
