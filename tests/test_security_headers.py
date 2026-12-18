import pytest

from apps.core.middleware import build_csp

pytestmark = pytest.mark.django_db


def test_build_csp_formats_directives():
    policy = {"default-src": ["'self'"], "img-src": ["'self'", "data:"]}
    assert build_csp(policy) == "default-src 'self'; img-src 'self' data:"


def test_security_headers_on_public_page(client):
    response = client.get("/pl/")
    csp = response["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "'unsafe-inline'" not in csp
    assert "camera=()" in response["Permissions-Policy"]
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Referrer-Policy"] == "same-origin"


def test_healthz_ok(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.content == b"ok"
    assert "no-cache" in response["Cache-Control"]
    assert not response.cookies


def test_healthz_rejects_post(client):
    assert client.post("/healthz").status_code == 405


def test_healthz_reports_db_failure(client, monkeypatch):
    from django.db import DatabaseError, connection

    def broken() -> None:
        raise DatabaseError("down")

    monkeypatch.setattr(connection, "ensure_connection", broken)
    response = client.get("/healthz")
    assert response.status_code == 503
