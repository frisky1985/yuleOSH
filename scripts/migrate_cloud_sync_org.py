# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0
"""Migrate legacy flat desktop-sync projects into the per-tenant layout.

Before tenant isolation, desktop projects were stored flat::

    OSH_HOME/cloud-sync/<project_id>/

After isolation each org owns a namespace::

    OSH_HOME/cloud-sync/<org_id>/<project_id>/

Legacy dirs carry no owner, so the target org must be supplied explicitly.
Dry-run by default; pass ``--apply`` to execute.

Usage::

    python scripts/migrate_cloud_sync_org.py --org-id 32
    python scripts/migrate_cloud_sync_org.py --org-id 32 --apply
    python scripts/migrate_cloud_sync_org.py --org-id 32 --apply --overwrite
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path


def _safe_segment(value: object) -> str:
    return "".join(c for c in str(value or "") if c.isalnum() or c in "-_")


def find_legacy_projects(home: Path) -> list[Path]:
    """Return flat project dirs — they contain a ``project.json`` directly.

    Per-org dirs are skipped: they hold *subdirectories* with project.json and
    never a project.json of their own.
    """
    root = home / "cloud-sync"
    if not root.is_dir():
        return []
    return [
        entry
        for entry in sorted(root.iterdir())
        if entry.is_dir() and (entry / "project.json").is_file()
    ]


def migrate(home: Path, org_id: str, apply: bool = False,
            overwrite: bool = False) -> list[dict]:
    safe_org = _safe_segment(org_id)
    if not safe_org or safe_org != str(org_id):
        raise ValueError(f"invalid org id: {org_id!r}")

    dest_root = home / "cloud-sync" / safe_org
    results: list[dict] = []

    for src in find_legacy_projects(home):
        dest = dest_root / src.name
        if dest.exists() and not overwrite:
            results.append({
                "project_id": src.name,
                "status": "conflict",
                "dest": str(dest),
            })
            continue

        if apply:
            dest_root.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                shutil.rmtree(dest)
            meta_path = src / "project.json"
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                meta = {"id": src.name}
            meta["org_id"] = safe_org
            meta_path.write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            shutil.move(str(src), str(dest))

        results.append({
            "project_id": src.name,
            "status": "moved" if apply else "would-move",
            "dest": str(dest),
        })

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org-id", required=True, help="target org id (tenant)")
    parser.add_argument(
        "--home", default=os.environ.get("OSH_HOME", "."),
        help="OSH_HOME (default: $OSH_HOME or '.')",
    )
    parser.add_argument(
        "--apply", action="store_true", help="execute (default: dry-run)",
    )
    parser.add_argument(
        "--overwrite", action="store_true",
        help="replace an existing per-org copy (default: skip as conflict)",
    )
    args = parser.parse_args()

    home = Path(args.home).expanduser().resolve()
    try:
        results = migrate(home, args.org_id, apply=args.apply, overwrite=args.overwrite)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2

    if not results:
        print(f"no legacy projects found under {home / 'cloud-sync'}")
        return 0

    for item in results:
        print(f"{item['status']:<11} {item['project_id']} -> {item['dest']}")
    mode = "applied" if args.apply else "dry-run (pass --apply to execute)"
    print(f"\n{len(results)} project(s), {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
