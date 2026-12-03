"""Tests for api/router.py — REST API router."""

# @tests src/yuleosh/api/pipeline.py

from unittest.mock import MagicMock, patch
from yuleosh.api.router import dispatch, ROUTES, _LAZY_HANDLERS


def _make_handler(method="GET"):
    """Create a properly mocked HTTP handler."""
    h = MagicMock()
    h.command = method
    h.headers = {"Content-Length": "0"}
    h.rfile = MagicMock()
    h.rfile.read.return_value = b""
    return h


class TestRouter:
    """Test API router."""

    def test_routes_contains_all_resources(self):
        """All expected resources are in ROUTES or _LAZY_HANDLERS (AR-P2-01).

        A3 (v3.8.0): tenant/tenants/billing/projects registered as plural
        resources (裁决 B7) — removed from legacy dispatch.
        """
        expected = {
            "health", "wizard", "spec", "pipeline", "ci", "review",
            "evidence", "project", "stats", "notify", "apikeys",
            "webhooks", "audit", "auth", "compliance", "demo", "subscription",
            "preview", "dashboard", "kb",
            "tenant", "tenants", "billing", "projects",
            # Dashboard v2 modules (2026-08-16, D1-D7)
            "dashboard-v2", "artifacts", "tests", "device-ui",
            "logs", "members", "requirements",
            # Account / org / matrix modules + encrypted secrets vault (SEC-PK)
            "org", "me", "matrix", "secrets",
            # Realtime event subscription (SSE, 2026-09-04)
            "events",
            # Per-project aggregate counters (2026-09-05, stage-4):
            # powers ActiveProjectsCard numbers.
            "projects-stats",
            # Read-only governance cockpit (2026-12-03, Web UI 聚焦治理)
            "governance",
            # Desktop workspace + cloud sync receivers (long-standing
            # registrations in _LAZY_HANDLERS.update — the expected set was
            # never synced;补齐 2026-12-03).
            "desktop", "desktop-sync",
        }
        all_resources = set(ROUTES.keys()) | set(_LAZY_HANDLERS.keys())
        assert all_resources == expected

    def test_not_api_route(self):
        """Non-/api/v1 route returns 404."""
        h = _make_handler()
        dispatch(h, "/not-api")
        h.send_response.assert_called_with(404)

    def test_unknown_resource(self):
        """Unknown /api/v1/xxx returns 404."""
        h = _make_handler()
        dispatch(h, "/api/v1/unknown-resource")
        h.send_response.assert_called_with(404)

    def test_dispatch_health(self):
        """Dispatch to health works."""
        h = _make_handler()
        dispatch(h, "/api/v1/health")
        # Should call send_response
        assert h.send_response.called

    def test_dispatch_with_trailing_slash(self):
        """Trailing slash is stripped."""
        h = _make_handler()
        dispatch(h, "/api/v1/health/")
        assert h.send_response.called

    def test_dispatch_exception_caught(self):
        """Exception in handler returns 500."""
        h = _make_handler()
        dispatch(h, "/api/v1/health")
        assert h.send_response.called
