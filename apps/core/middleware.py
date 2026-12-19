from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse


def build_csp(policy: dict[str, list[str]]) -> str:
    return "; ".join(f"{directive} {' '.join(sources)}" for directive, sources in policy.items())


def extend_policy(
    policy: dict[str, list[str]], update: dict[str, list[str]]
) -> dict[str, list[str]]:
    """Add sources to directives; an added source replaces 'none'."""
    merged = {directive: list(sources) for directive, sources in policy.items()}
    for directive, extra in update.items():
        current = [s for s in merged.get(directive, []) if s != "'none'"]
        merged[directive] = current + [s for s in extra if s not in current]
    return merged


class SecurityHeadersMiddleware:
    """Adds Content-Security-Policy and Permissions-Policy headers to every response.

    A view may widen the policy for its own response only by setting
    ``response.csp_update = {"frame-src": ["https://example.org"]}``.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        self.policy = settings.CONTENT_SECURITY_POLICY
        self.csp = build_csp(self.policy)
        self.permissions_policy = settings.PERMISSIONS_POLICY

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        update = getattr(response, "csp_update", None)
        csp = build_csp(extend_policy(self.policy, update)) if update else self.csp
        response.headers.setdefault("Content-Security-Policy", csp)
        response.headers.setdefault("Permissions-Policy", self.permissions_policy)
        return response


class HealthzMiddleware:
    """Answers ``/healthz`` before anything reads the Host header.

    Container healthchecks call ``http://localhost:8000/healthz``; ``localhost`` is not in
    production ``ALLOWED_HOSTS``, and the HTTPS redirect would also get in the way. Must be
    first in ``MIDDLEWARE``.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.path == "/healthz":
            from apps.core.views import healthz

            return healthz(request)
        return self.get_response(request)
