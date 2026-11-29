"""Tests for the vendored Swagger UI served at ``/docs``.

FastAPI's built-in explorer pulls ``swagger-ui`` from jsdelivr and initializes
it with an inline script; the application's Content-Security-Policy
(``script-src 'self'``, ``style-src 'self'``) blocked both, so ``/docs``
rendered blank in a browser. The page must now be served entirely from
same-origin vendored assets, with an external initializer.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from casefile.api.app import create_app
from casefile.api.auth import DevAuthProvider, set_auth_provider
from casefile.api.dependencies import set_api_service
from casefile.api.idempotency import IdempotencyStore, set_idempotency_store
from casefile.api.rate_limit import InMemoryRateLimiter, set_rate_limiter
from casefile.api.service import ApiService
from casefile.models.persistence import get_engine, init_db

pytestmark = pytest.mark.unit


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    engine: Engine = get_engine(f"sqlite:///{tmp_path / 'docs.db'}")
    init_db(engine)
    set_idempotency_store(IdempotencyStore())
    set_rate_limiter(InMemoryRateLimiter())
    set_auth_provider(DevAuthProvider())

    service = ApiService(engine=engine)
    app = create_app(engine=engine)
    set_api_service(service)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        service.close()


def test_docs_page_uses_same_origin_assets(client: TestClient) -> None:
    response = client.get("/docs")

    assert response.status_code == 200
    body = response.text
    assert "/swagger-static/swagger-ui-bundle.js" in body
    assert "/swagger-static/swagger-ui.css" in body
    assert "/swagger-static/swagger-init.js" in body
    assert "cdn.jsdelivr.net" not in body


def test_docs_page_has_no_inline_script(client: TestClient) -> None:
    body = client.get("/docs").text

    assert "<script>" not in body


def test_vendored_assets_are_served(client: TestClient) -> None:
    css = client.get("/swagger-static/swagger-ui.css")
    assert css.status_code == 200
    assert ".swagger-ui" in css.text

    bundle = client.get("/swagger-static/swagger-ui-bundle.js")
    assert bundle.status_code == 200
    assert "SwaggerUIBundle" in bundle.text

    initializer = client.get("/swagger-static/swagger-init.js")
    assert initializer.status_code == 200
    assert "/openapi.json" in initializer.text


def test_docs_respects_strict_csp(client: TestClient) -> None:
    response = client.get("/docs")
    csp = response.headers.get("content-security-policy")

    assert csp is not None
    assert "script-src 'self'" in csp
    assert "unsafe-eval" not in csp
    assert "cdn.jsdelivr.net" not in csp


def test_redoc_is_disabled(client: TestClient) -> None:
    """ReDoc also loads from a CDN, so it is disabled rather than left broken."""
    assert client.get("/redoc").status_code == 404


def test_openapi_schema_still_served(client: TestClient) -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert "paths" in response.json()
