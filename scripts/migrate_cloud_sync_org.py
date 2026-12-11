# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Migrate legacy flat desktop-sync projects into the per-tenant layout.

Legacy:  ``OSH_HOME/cloud-sync/<project_id>/``
New:     ``OSH_HOME/cloud-sync/<org_id>/<project_id>/``

The target org may be given as a stable slug (preferred, e.g. ``demo``) or an
explicit numeric id.  Dry-run by default; pass ``--apply`` to execute.

Usage::

    python scripts/migrate_cloud_sync_org.py --org-slug demo
    python scripts/migrate_cloud_sync_org.py --org-slug demo --apply
    python scripts/migrate_cloud_sync_org.py --org-id 32 --apply --overwrite
"""

from __future__ import annotations

import argparse
from pathlib import Path

from yuleosh.demo_cloud_sync import migrate_legacy, resolve_org_id_by_slug


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--org-id", help="target org id (tenant)")
    target.add_argument("--org-slug", help="target org slug (resolved at runtime)")
    parser.add_argument("--home", default=".", help="OSH_HOME (default: .)")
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
        org_id = (
            resolve_org_id_by_slug(home, args.org_slug)
            if args.org_slug
            else args.org_id
        )
        results = migrate_legacy(
            home, org_id, apply=args.apply, overwrite=args.overwrite,
        )
    except ValueError as exc:
        print(f"error: {exc}")
        return 2

    if not results:
        print(f"no legacy projects found under {home / 'cloud-sync'}")
        return 0

    for item in results:
        print(f"{item['status']:<11} {item['project_id']} -> {item['dest']}")
    mode = "applied" if args.apply else "dry-run (pass --apply to execute)"
    print(f"\norg id = {org_id}; {len(results)} project(s), {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
