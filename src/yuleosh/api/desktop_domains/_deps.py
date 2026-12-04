# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Late-bound access to helpers that stay defined in ``yuleosh.api.desktop``.

Some tests monkeypatch ``yuleosh.api.desktop._desktop_user`` to simulate an
authenticated/unauthorized actor. Resolving these names through the desktop
module at call time (instead of importing them by value) keeps that seam
working after the dispatch functions moved into this package.
"""

from __future__ import annotations

import sys
from typing import Any, Optional


def _desktop():
    return sys.modules["yuleosh.api.desktop"]


def desktop_user(handler) -> Optional[dict]:
    return _desktop()._desktop_user(handler)


def authorize_review_action(user: Optional[dict], action: str,
                             what: str) -> Optional[tuple]:
    return _desktop()._authorize_review_action(user, action, what)


def review_actor(user: Optional[dict], fallback: str = "") -> str:
    return _desktop()._review_actor(user, fallback)
