"""Which paths the web app answers with 200 (vs 404 with the app shell)."""

from __future__ import annotations

import pytest
from kalchas_api.app import _is_spa_route


@pytest.mark.parametrize(
    "path",
    [
        "admin",
        "admin/",
        "today",
        "tomorrow/",
        "2026-11-20",
        "2026-11-20/788154",
        "today/55/",
        "calendar",
        "calendar/2026-11",
        "parlay",
        "parlay/tomorrow",
        "parlay/2026-11-20",
    ],
)
def test_known_routes(path: str) -> None:
    assert _is_spa_route(path)


@pytest.mark.parametrize(
    "path",
    [
        "does-not-exist",
        "wp-login.php",
        "today/abc",
        "calendar/2026",
        "parlay/55",
        "admin/x",
        "2026-11-20/788154/extra",
        "sitemap.xml",
    ],
)
def test_unknown_routes(path: str) -> None:
    assert not _is_spa_route(path)


def test_api_json_is_noindex_but_pages_are_not() -> None:
    from fastapi.testclient import TestClient
    from kalchas_api.app import app

    client = TestClient(app)
    assert client.get("/api/admin/alert-templates").headers.get("X-Robots-Tag") == "noindex"
    assert "X-Robots-Tag" not in client.get("/health").headers
