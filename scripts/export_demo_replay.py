#!/usr/bin/env python3
"""Export one real PipelineSession as the static demo ReplayBundle."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from yuleosh.pipeline.replay import ReplayValidationError, export_replay_bundle  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-dir", required=True, type=Path)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "frontend" / "public" / "demo-replay",
    )
    parser.add_argument("--source-commit", default="")
    args = parser.parse_args()

    try:
        manifest = export_replay_bundle(
            args.session_dir,
            args.output_dir,
            source_commit=args.source_commit,
        )
    except (OSError, ReplayValidationError) as exc:
        print(f"replay export failed: {exc}", file=sys.stderr)
        return 1

    print(json.dumps({
        "run_id": manifest["run"]["id"],
        "status": manifest["run"]["status"],
        "outcome": manifest["run"]["outcome"],
        "steps": len(manifest["steps"]),
        "artifacts": len(manifest["artifacts"]),
        "output_dir": str(args.output_dir.resolve()),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
