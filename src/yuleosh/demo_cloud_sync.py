# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Demo-tenant cloud-sync seeding and legacy migration.

Design (2026-12):

- The demo tenant is identified by a **stable slug** (``demo``) / demo login
  email — never by a numeric org id — because ``ensure_demo_account`` may
  provision it with a different id on every fresh database.
- Runtime storage keeps using the numeric id: ``cloud-sync/<org_id>/<pid>/``.
- Demo fixtures live in the repo **without** an org id:
  ``demo/fixtures/cloud-sync/<project_id>/``.  Seeding materialises them
  under the resolved demo id.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

DEMO_ORG_SLUG = "demo"
DEMO_ORG_NAME = "yuleOSH Demo"
DEMO_EMAIL = "demo@yuleosh.com"


def safe_segment(value: Any) -> str:
    """Keep only ``[A-Za-z0-9_-]`` — mirrors ``desktop_sync._safe_segment``."""
    return "".join(c for c in str(value or "") if c.isalnum() or c in "-_")


def _store_for(home: Path):
    from yuleosh.store import Store

    db_path = home / ".yuleosh" / "store.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return Store(str(db_path))


def resolve_demo_org_id_from_store(store) -> str:
    """Resolve the demo tenant's current numeric id from an existing store."""
    user = store.get_user_by_email(DEMO_EMAIL)
    if user and user.get("org_id") is not None:
        return str(user["org_id"])
    org = store.get_organization(DEMO_ORG_SLUG)
    if not org:
        org = store.create_organization(DEMO_ORG_NAME, DEMO_ORG_SLUG)
    return str(org["id"])


def resolve_demo_org_id(home: Path) -> str:
    """Resolve the demo tenant's current numeric id (never hard-coded)."""
    return resolve_demo_org_id_from_store(_store_for(home))


def is_demo_org(store, org_id: Any) -> bool:
    """True when ``org_id`` belongs to the demo tenant.

    The demo user may live in an org whose slug is not ``demo`` (see
    ``ensure_demo_account``), so email attribution is checked first.
    """
    target = str(org_id)
    getter = getattr(store, "get_user_by_email", None)
    if callable(getter):
        user = getter(DEMO_EMAIL)
        if user and user.get("org_id") is not None and str(user["org_id"]) == target:
            return True
    org = store.get_organization(DEMO_ORG_SLUG)
    return bool(org and str(org.get("id")) == target)


def resolve_org_id_by_slug(home: Path, slug: str) -> str:
    org = _store_for(home).get_organization(slug)
    if not org:
        raise ValueError(f"organization not found: {slug!r}")
    return str(org["id"])


def _project_dirs(root: Path) -> list[Path]:
    """Direct children that look like a project (they carry project.json)."""
    if not root.is_dir():
        return []
    return [
        entry
        for entry in sorted(root.iterdir())
        if entry.is_dir() and (entry / "project.json").is_file()
    ]


def _write_org_id(meta_path: Path, fallback_id: str, org_id: str) -> None:
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        meta = {"id": fallback_id}
    meta["org_id"] = org_id
    meta["cloud_synced"] = True
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def seed(fixtures_root: Path, home: Path, org_id: str,
         reset: bool = False, apply: bool = True) -> list[dict]:
    """Materialise demo fixtures under ``cloud-sync/<org_id>/``.

    Idempotent: existing projects are skipped unless ``reset`` is True.
    The fixture's own ``org_id`` (if any) is always overwritten with the
    resolved tenant id.
    """
    safe_org = safe_segment(org_id)
    if not safe_org or safe_org != str(org_id):
        raise ValueError(f"invalid org id: {org_id!r}")

    dest_root = home / "cloud-sync" / safe_org
    results: list[dict] = []

    for src in _project_dirs(fixtures_root):
        project_id = src.name
        dest = dest_root / safe_segment(project_id)
        if dest.exists() and not reset:
            results.append({
                "project_id": project_id,
                "status": "exists",
                "dest": str(dest),
            })
            continue
        if apply:
            dest_root.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
            _write_org_id(dest / "project.json", project_id, safe_org)
        results.append({
            "project_id": project_id,
            "status": "would-seed" if not apply else ("reset" if reset else "seeded"),
            "dest": str(dest),
        })

    return results


def migrate_legacy(home: Path, org_id: str, apply: bool = True,
                   overwrite: bool = False) -> list[dict]:
    """Move flat ``cloud-sync/<pid>/`` dirs into ``cloud-sync/<org_id>/``."""
    safe_org = safe_segment(org_id)
    if not safe_org or safe_org != str(org_id):
        raise ValueError(f"invalid org id: {org_id!r}")

    dest_root = home / "cloud-sync" / safe_org
    results: list[dict] = []

    for src in _project_dirs(home / "cloud-sync"):
        project_id = src.name
        dest = dest_root / project_id
        if dest.exists() and not overwrite:
            results.append({
                "project_id": project_id,
                "status": "conflict",
                "dest": str(dest),
            })
            continue
        if apply:
            dest_root.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                shutil.rmtree(dest)
            _write_org_id(src / "project.json", project_id, safe_org)
            shutil.move(str(src), str(dest))
        results.append({
            "project_id": project_id,
            "status": "would-move" if not apply else "moved",
            "dest": str(dest),
        })

    return results
