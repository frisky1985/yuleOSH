# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Tests for the shared frontend static serving + launcher.

Covers the decoupling contract:
  - ``YULEOSH_FRONTEND_DIR`` overrides the export-dir lookup (packaged
    ``resources/frontend-out`` / launcher ``--frontend``);
  - ``/yuleOSH/*`` is served from that dir with the prefix stripped and the
    correct content type, from the same origin as ``/api/*``;
  - traversal outside the export dir is rejected;
  - the launcher forwards host/port/frontend/no-auth to the server.
"""

import os
import threading
import urllib.request

import pytest

from yuleosh.ui.server import HTTPServer, OSHHandler
from yuleosh.ui.static_serving import _resolve_static_file, _static_export_dir


@pytest.fixture
def export_dir(tmp_path, monkeypatch):
    """Create a minimal Next.js export tree and point the backend at it."""
    out = tmp_path / "frontend-out"
    (out / "desktop").mkdir(parents=True)
    (out / "desktop" / "index.html").write_text(
        "<!doctype html><html><body>desktop-ui</body></html>",
        encoding="utf-8",
    )
    css = out / "_next" / "static" / "app.css"
    css.parent.mkdir(parents=True)
    css.write_text("body{color:red}", encoding="utf-8")
    monkeypatch.setenv("YULEOSH_FRONTEND_DIR", str(out))
    return out


@pytest.fixture
def live_server(export_dir):
    """Run the real OSHHandler on an ephemeral port."""
    server = HTTPServer(("127.0.0.1", 0), OSHHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_frontend_dir_env_override(export_dir):
    """GIVEN YULEOSH_FRONTEND_DIR WHEN resolving THEN it wins over checkouts."""
    assert _static_export_dir() == export_dir


def test_frontend_dir_env_missing_returns_none(tmp_path, monkeypatch):
    """GIVEN a configured but missing dir THEN fail fast instead of fallback."""
    monkeypatch.setenv("YULEOSH_FRONTEND_DIR", str(tmp_path / "does-not-exist"))
    assert _static_export_dir() is None


def test_desktop_page_served_same_origin(live_server):
    """GET /yuleOSH/desktop/ → 200 HTML with CSP, prefix stripped."""
    with urllib.request.urlopen(f"{live_server}/yuleOSH/desktop/") as resp:
        body = resp.read()
        assert resp.status == 200
        assert "text/html" in resp.headers["Content-Type"]
        assert resp.headers.get("Content-Security-Policy")
        assert b"desktop-ui" in body


def test_asset_served_with_prefix(live_server):
    """GET /yuleOSH/_next/... → file at out/_next/... with CSS MIME."""
    with urllib.request.urlopen(
        f"{live_server}/yuleOSH/_next/static/app.css"
    ) as resp:
        assert resp.status == 200
        assert "text/css" in resp.headers["Content-Type"]
        assert resp.read() == b"body{color:red}"


def test_traversal_outside_export_dir_rejected(export_dir):
    """GIVEN ../ WHEN resolving THEN no file outside the export dir."""
    assert _resolve_static_file("/../secret.txt") is None
    assert _resolve_static_file("/desktop/../../secret.txt") is None


def test_launcher_forwards_options(monkeypatch, tmp_path):
    """Launcher stores --frontend/--no-auth and passes host/port to the server."""
    import yuleosh.ui.http_app as http_app

    calls = {}
    monkeypatch.setattr(
        http_app,
        "main",
        lambda host=None, port=None: calls.update(host=host, port=port),
    )
    monkeypatch.delenv("YULEOSH_FRONTEND_DIR", raising=False)
    monkeypatch.delenv("YULEOSH_AUTH_DISABLED", raising=False)
    old_frontend = os.environ.get("YULEOSH_FRONTEND_DIR")
    old_auth = os.environ.get("YULEOSH_AUTH_DISABLED")

    from yuleosh.ui.launcher import main as launcher_main

    try:
        rc = launcher_main([
            "--frontend", str(tmp_path),
            "--host", "127.0.0.1",
            "--port", "18999",
            "--no-auth",
        ])

        assert rc == 0
        assert calls == {"host": "127.0.0.1", "port": 18999}
        assert os.environ["YULEOSH_FRONTEND_DIR"] == str(tmp_path.resolve())
        assert os.environ["YULEOSH_AUTH_DISABLED"] == "1"
    finally:
        # launcher 直接写 os.environ（不是 monkeypatch），显式还原避免
        # 污染后续测试的静态目录解析。
        if old_frontend is None:
            os.environ.pop("YULEOSH_FRONTEND_DIR", None)
        else:
            os.environ["YULEOSH_FRONTEND_DIR"] = old_frontend
        if old_auth is None:
            os.environ.pop("YULEOSH_AUTH_DISABLED", None)
        else:
            os.environ["YULEOSH_AUTH_DISABLED"] = old_auth
