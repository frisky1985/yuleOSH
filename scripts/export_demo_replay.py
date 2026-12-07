#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Export a real pipeline run into the static replay bundle consumed by /demo.

Usage::

    python3 scripts/export_demo_replay.py \\
        --session-dir .osh/sessions/<run_id> \\
        --project gpio-led-chaser

The bundle is written to ``frontend/public/demo-replay`` by default, so a
``next build`` ships it as static files.  A bundle that fails validation is
never silently kept: the export aborts.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from yuleosh.pipeline.replay import (  # noqa: E402
    ReplayValidationError,
    export_replay_bundle,
)


def _git_head() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return out.stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-dir", required=True,
                        help="path to .osh/sessions/<run_id>")
    parser.add_argument("--project", required=True, help="project name for the replay header")
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "frontend" / "public" / "demo-replay"),
                        help="bundle output directory (default: frontend/public/demo-replay)")
    parser.add_argument("--base-url", default="/demo-replay",
                        help="URL prefix baked into manifest links (default: /demo-replay)")
    parser.add_argument("--source-commit", default=None,
                        help="commit the run was produced from (default: git HEAD)")
    args = parser.parse_args(argv)

    session_dir = Path(args.session_dir)
    if not session_dir.exists():
        print(f"error: session dir not found: {session_dir}", file=sys.stderr)
        return 2

    source_commit = args.source_commit or _git_head()
    try:
        manifest = export_replay_bundle(
            session_dir,
            args.output_dir,
            project=args.project,
            source_commit=source_commit,
            artifact_base_url=args.base_url,
        )
    except ReplayValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    run = manifest["run"]
    statuses: dict[str, int] = {}
    for step in manifest["steps"]:
        statuses[step["status"]] = statuses.get(step["status"], 0) + 1

    print("Replay bundle exported and validated")
    print(f"  run_id          : {run['id']}")
    print(f"  project         : {run['project']}")
    print(f"  status/outcome  : {run['status']} / {run['outcome']}")
    print(f"  source commit   : {run['source_commit']}")
    print(f"  steps           : {len(manifest['steps'])} ({statuses})")
    print(f"  artifacts       : {len(manifest['artifacts'])}")
    print(f"  timeline        : {'playable' if manifest['timeline_supported'] else 'not playable'}")
    print(f"  output          : {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
