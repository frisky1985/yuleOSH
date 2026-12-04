# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Tests for local/desktop startup auth defaults (P0).

Contract:
  - ``YULEOSH_DESKTOP_MODE=1`` alone disables auth, so desktop startup never
    depends on ``YULEOSH_JWT_SECRET``;
  - network-facing mode (no desktop flag) stays fail-closed and still raises;
  - the launcher auto-disables auth for loopback binds only, and
    ``--require-auth`` / ``no_auth=False`` can override it.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_python(code: str, extra_env: dict) -> subprocess.CompletedProcess:
    """Run *code* in a clean process with the P0 env vars reset."""
    env = os.environ.copy()
    for key in ("YULEOSH_JWT_SECRET", "YULEOSH_AUTH_DISABLED", "YULEOSH_DESKTOP_MODE"):
        env.pop(key, None)
    env.update(extra_env)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _restore_env(name: str, value):
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


@pytest.fixture
def patched_server(monkeypatch):
    """Replace http_app.main so launcher.run() does not block."""
    import yuleosh.ui.http_app as http_app

    monkeypatch.setattr(
        http_app, "main", lambda host=None, port=None: None
    )


@pytest.fixture
def clean_auth_env(monkeypatch):
    monkeypatch.delenv("YULEOSH_AUTH_DISABLED", raising=False)


def test_desktop_mode_alone_disables_auth():
    """GIVEN only YULEOSH_DESKTOP_MODE=1 THEN AUTH_ENABLED is False."""
    result = _run_python(
        "from yuleosh.ui import auth; print(auth.AUTH_ENABLED)",
        {"YULEOSH_DESKTOP_MODE": "1"},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"


def test_desktop_mode_imports_jwt_module_without_secret():
    """GIVEN desktop mode and no JWT secret THEN auth_extended imports."""
    result = _run_python(
        "import yuleosh.ui.auth_extended as a; print(a.JWT_ALGORITHM)",
        {"YULEOSH_DESKTOP_MODE": "1"},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "HS256"


def test_network_mode_still_requires_jwt_secret():
    """GIVEN neither desktop nor auth-disabled THEN import stays fail-closed."""
    result = _run_python("import yuleosh.ui.auth_extended", {})
    assert result.returncode != 0
    assert "YULEOSH_JWT_SECRET" in result.stderr


def test_launcher_auto_disables_auth_on_loopback(patched_server, clean_auth_env):
    """GIVEN loopback bind WHEN run() THEN auth is disabled automatically."""
    old = os.environ.get("YULEOSH_AUTH_DISABLED")
    try:
        from yuleosh.ui.launcher import run

        assert run(host="127.0.0.1", port=18999) == 0
        assert os.environ["YULEOSH_AUTH_DISABLED"] == "1"
    finally:
        _restore_env("YULEOSH_AUTH_DISABLED", old)


def test_launcher_keeps_auth_on_public_bind(patched_server, clean_auth_env):
    """GIVEN 0.0.0.0 WHEN run() THEN auth is not auto-disabled."""
    old = os.environ.get("YULEOSH_AUTH_DISABLED")
    try:
        from yuleosh.ui.launcher import run

        assert run(host="0.0.0.0", port=18999) == 0
        assert "YULEOSH_AUTH_DISABLED" not in os.environ
    finally:
        _restore_env("YULEOSH_AUTH_DISABLED", old)


def test_launcher_require_auth_overrides_loopback(patched_server, monkeypatch):
    """GIVEN an inherited disable flag WHEN no_auth=False THEN it is cleared."""
    monkeypatch.setenv("YULEOSH_AUTH_DISABLED", "1")
    from yuleosh.ui.launcher import run

    assert run(host="127.0.0.1", port=18999, no_auth=False) == 0
    assert "YULEOSH_AUTH_DISABLED" not in os.environ


def test_ui_cli_auth_flags():
    """CLI exposes tri-state auth: auto (None), --no-auth, --require-auth."""
    from yuleosh.cli.main import _build_parser

    parser = _build_parser()
    assert parser.parse_args(["ui"]).no_auth is None
    assert parser.parse_args(["ui", "--no-auth"]).no_auth is True
    assert parser.parse_args(["ui", "--require-auth"]).no_auth is False
