# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Shared helpers for the desktop API and its per-domain dispatchers.

These helpers are used by both :mod:`yuleosh.api.desktop` (project handlers,
review subsystem) and the ``desktop_domains`` subpackage. They live here so
the domain modules can import them without creating a circular dependency on
``desktop.py``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from yuleosh.desktop import workspace


# Provider → env vars consumed by the LLM provider implementations.
_LLM_KEY_ENVS: dict[str, tuple] = {
    "deepseek": ("DEEPSEEK_API_KEY", "LLM_API_KEY"),
    "openai": ("OPENAI_API_KEY", "LLM_API_KEY"),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "volcengine": ("ARK_API_KEY", "VOLCENGINE_API_KEY", "LLM_API_KEY"),
    "mock": (),
}


def _json(data: dict, status: int = 200):
    return data, status


def _query_one(query: dict, key: str) -> str:
    """Read a single query-string value (parse_qs returns lists)."""
    value = (query or {}).get(key)
    if isinstance(value, list):
        return (value[0] if value else "").strip()
    return (value or "").strip()


# Sections that participate in review. ``evidence`` is included so generated
# reports can be tagged too, but the review center groups it separately.
_REVIEW_SECTIONS = ("requirements", "design", "code", "tests", "evidence")

# The review store and its own report must not count as reviewable artifacts,
# otherwise coverage would never reach 100% and bulk "all" would tag itself.
_REVIEW_META_FILES = {"evidence/review.json", "evidence/review-report.md"}


def _iter_project_files(project_id: str) -> list[str]:
    """Every reviewable artifact path (project-relative), sorted."""
    proj_dir = workspace._project_dir(project_id)
    files: list[str] = []
    for sub in _REVIEW_SECTIONS:
        sub_path = proj_dir / sub
        if sub_path.exists():
            for fpath in sub_path.rglob("*"):
                if fpath.is_file():
                    rel = fpath.relative_to(proj_dir).as_posix()
                    if rel not in _REVIEW_META_FILES:
                        files.append(rel)
    return sorted(files)


def _review_section(artifact: str) -> str:
    return artifact.split("/")[0] if "/" in artifact else "other"


def _review_path(project_id: str) -> Path:
    """Return the evidence/review.json path, creating parent dirs if needed."""
    proj_dir = workspace._project_dir(project_id)
    rev_dir = proj_dir / "evidence"
    rev_dir.mkdir(parents=True, exist_ok=True)
    return rev_dir / "review.json"


def _load_reviews(project_id: str) -> dict:
    """Load review.json; return empty dict if missing or invalid."""
    p = _review_path(project_id)
    if not p.exists():
        return {"reviews": {}, "index": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if "reviews" not in data:
            return {"reviews": data if isinstance(data, list) else {}, "index": []}
        return data
    except (json.JSONDecodeError, OSError):
        return {"reviews": {}, "index": []}


def _save_reviews(project_id: str, data: dict) -> None:
    p = _review_path(project_id)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _artifact_sha256(path: Path) -> str:
    """SHA-256 of the artifact content; empty string when unreadable/missing."""
    try:
        if not path.is_file():
            return ""
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""
