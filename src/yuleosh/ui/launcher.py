# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Shared launcher for the yuleOSH web UI and API.

Single startup path for browser previews and the desktop shell: serve the
exported Next.js UI (``frontend/out`` by default) and the ``/api/*``
endpoints from one origin.  Electron reaches the same implementation by
setting ``YULEOSH_FRONTEND_DIR`` on the backend subprocess; browser users
run this launcher directly.

Usage::

    python -m yuleosh.ui.launcher --frontend frontend/out --port 8080 --open
"""

from __future__ import annotations

import argparse
import logging
import os
import threading
import webbrowser
from pathlib import Path
from typing import Optional, Sequence

logger = logging.getLogger(__name__)

# The Next.js export uses ``assetPrefix: "/yuleOSH"``.  Keeping the prefix
# in the URL makes the path public (see server._PUBLIC_PREFIXES) and matches
# the asset URLs emitted by the build.
DEFAULT_UI_PATH = "/yuleOSH/desktop/"

# Loopback binds are local single-user previews: auth is optional there so
# ``yuleosh ui`` / ``python -m yuleosh.ui.launcher`` works without a JWT
# secret.  Any non-loopback bind keeps the fail-closed default.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_loopback(host: str) -> bool:
    """True when *host* only accepts local connections."""
    return host in _LOOPBACK_HOSTS


def _resolve_host(host: Optional[str]) -> str:
    """Resolve the bind host from the argument or the environment."""
    return (
        host
        or os.environ.get("YULEOSH_HOST")
        or os.environ.get("OSH_HOST")
        or "127.0.0.1"
    )


def _resolve_port(port: Optional[int]) -> int:
    """Resolve the bind port from the argument or the environment."""
    if port:
        return port
    try:
        return int(os.environ.get("YULEOSH_PORT") or os.environ.get("OSH_PORT") or "8080")
    except ValueError:
        return 8080


def _open_browser_later(url: str) -> None:
    """Open *url* in the default browser after the server had time to bind."""
    timer = threading.Timer(1.0, webbrowser.open, args=(url,))
    timer.daemon = True
    timer.start()


def run(
    host: Optional[str] = None,
    port: Optional[int] = None,
    frontend: Optional[str] = None,
    open_browser: bool = False,
    no_auth: Optional[bool] = None,
) -> int:
    """Start the dashboard server (static UI + API) and optionally open a browser.

    Args:
        host: Bind host; falls back to YULEOSH_HOST / OSH_HOST / 127.0.0.1.
        port: Bind port; falls back to YULEOSH_PORT / OSH_PORT / 8080.
        frontend: Static export directory.  Stored in
            ``YULEOSH_FRONTEND_DIR`` so ``static_serving`` resolves it.
        open_browser: Open ``/yuleOSH/desktop/`` once the server starts.
        no_auth: Disable auth (``YULEOSH_AUTH_DISABLED``).  ``None`` means
            "auto": disabled for loopback binds, left untouched otherwise.
            ``False`` forces auth on (and clears an inherited disable flag).

    Returns:
        Process exit code (0 on clean shutdown).
    """
    if frontend:
        os.environ["YULEOSH_FRONTEND_DIR"] = str(
            Path(frontend).expanduser().resolve()
        )

    resolved_host = _resolve_host(host)
    resolved_port = _resolve_port(port)

    if no_auth is None:
        if _is_loopback(resolved_host):
            os.environ["YULEOSH_AUTH_DISABLED"] = "1"
            logger.info("Auth disabled for loopback bind %s", resolved_host)
    elif no_auth:
        os.environ["YULEOSH_AUTH_DISABLED"] = "1"
    else:
        # Explicit --require-auth wins over an inherited disable flag.
        os.environ.pop("YULEOSH_AUTH_DISABLED", None)

    if open_browser:
        browser_host = resolved_host
        if browser_host in ("0.0.0.0", "::", ""):
            browser_host = "127.0.0.1"
        _open_browser_later(f"http://{browser_host}:{resolved_port}{DEFAULT_UI_PATH}")

    # Imported lazily: ``yuleosh.ui.auth`` reads YULEOSH_AUTH_DISABLED at
    # import time, so the environment must be configured first.
    from yuleosh.ui.http_app import main as serve

    serve(resolved_host, resolved_port)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point for ``python -m yuleosh.ui.launcher``."""
    parser = argparse.ArgumentParser(
        prog="python -m yuleosh.ui.launcher",
        description="Serve the yuleOSH desktop UI and API from one origin.",
    )
    parser.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default: 8080)")
    parser.add_argument(
        "--frontend",
        default=None,
        help="Static export directory (default: auto-detect frontend/out)",
    )
    parser.add_argument(
        "--open",
        dest="open_browser",
        action="store_true",
        help="Open the UI in the default browser after startup",
    )
    auth_group = parser.add_mutually_exclusive_group()
    auth_group.add_argument(
        "--no-auth",
        dest="no_auth",
        action="store_true",
        default=None,
        help="Disable authentication (default: auto for loopback binds)",
    )
    auth_group.add_argument(
        "--require-auth",
        dest="no_auth",
        action="store_false",
        default=None,
        help="Require authentication even on loopback binds",
    )
    args = parser.parse_args(argv)
    return run(
        host=args.host,
        port=args.port,
        frontend=args.frontend,
        open_browser=args.open_browser,
        no_auth=args.no_auth,
    )


if __name__ == "__main__":
    raise SystemExit(main())
