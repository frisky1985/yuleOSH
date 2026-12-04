#!/usr/bin/env python3
"""Serve the yuleOSH desktop UI and API from one process (preview helper).

Thin wrapper around :mod:`yuleosh.ui.launcher` — the single startup
implementation shared with ``yuleosh ui`` / ``python -m yuleosh.ui.launcher``.
The old two-process setup (static server on 18789 proxying to a backend on
18788) is obsolete: the backend now serves ``/yuleOSH/*`` and ``/api/*``
from the same origin.
"""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if os.path.join(_REPO_ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))

from yuleosh.ui.launcher import run  # noqa: E402

if __name__ == "__main__":
    sys.exit(run(
        host=os.environ.get("YULEOSH_PREVIEW_HOST", "0.0.0.0"),
        port=int(os.environ.get("YULEOSH_PREVIEW_PORT", "18789")),
        frontend=os.environ.get(
            "YULEOSH_FRONTEND_DIR",
            os.path.join(_REPO_ROOT, "frontend", "out"),
        ),
        no_auth=True,
    ))
