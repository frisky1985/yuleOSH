# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Seed demo cloud-sync projects under the demo tenant's current id.

Fixtures are tenant-neutral (``demo/fixtures/cloud-sync/<project_id>/``); this
script resolves the demo org at runtime and materialises them under
``OSH_HOME/cloud-sync/<demo_org_id>/``.  Idempotent: existing projects are
skipped unless ``--reset`` is passed.

Usage::

    python scripts/seed_demo_cloud_sync.py --home /workspace
    python scripts/seed_demo_cloud_sync.py --home /workspace --reset
"""

from __future__ import annotations

import argparse
from pathlib import Path

from yuleosh.demo_cloud_sync import resolve_demo_org_id, seed

DEFAULT_FIXTURES = (
    Path(__file__).resolve().parents[1] / "demo" / "fixtures" / "cloud-sync"
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", default=".", help="OSH_HOME (default: .)")
    parser.add_argument("--fixtures", default=str(DEFAULT_FIXTURES))
    parser.add_argument(
        "--reset", action="store_true",
        help="delete and re-copy existing demo projects",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    home = Path(args.home).expanduser().resolve()
    try:
        org_id = resolve_demo_org_id(home)
        results = seed(
            Path(args.fixtures), home, org_id,
            reset=args.reset, apply=not args.dry_run,
        )
    except ValueError as exc:
        print(f"error: {exc}")
        return 2

    if not results:
        print(f"no fixtures found under {args.fixtures}")
        return 0

    for item in results:
        print(f"{item['status']:<11} {item['project_id']} -> {item['dest']}")
    mode = "dry-run" if args.dry_run else "applied"
    print(f"\ndemo org id = {org_id}; {len(results)} project(s), {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
