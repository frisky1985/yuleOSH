#!/usr/bin/env python3
"""把一次真实 pipeline run 的 session 导出为 /demo 页用的静态回放包。

用法：
    python3 scripts/export_demo_replay.py --session-dir <session_dir> \
        [--output-dir frontend/public/demo-replay] \
        [--source-commit $(git rev-parse HEAD)] \
        [--project gpio-led-chaser]

导出后会自动校验完整性；校验失败退出码非 0。mock run 会被拒绝。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# 允许从仓库根直接 `python3 scripts/export_demo_replay.py` 运行
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from yuleosh.pipeline.replay import (  # noqa: E402
    ReplayValidationError,
    export_replay_bundle,
    validate_replay_bundle,
)


def _default_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), stderr=subprocess.DEVNULL, text=True
        ).strip()
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="导出真实 run 为静态回放包")
    ap.add_argument("--session-dir", required=True, help="run 的 session 目录（含 session.json）")
    ap.add_argument(
        "--output-dir",
        default=str(ROOT / "frontend" / "public" / "demo-replay"),
        help="回放包输出目录（默认 frontend/public/demo-replay）",
    )
    ap.add_argument("--source-commit", default=_default_commit(), help="源 commit（默认 git HEAD）")
    ap.add_argument("--project", default=None, help="项目名（默认从 spec 路径推导）")
    args = ap.parse_args()

    session_dir = Path(args.session_dir).resolve()
    output_dir = Path(args.output_dir).resolve()

    try:
        manifest = export_replay_bundle(
            session_dir,
            output_dir,
            source_commit=args.source_commit,
            project=args.project,
        )
    except ReplayValidationError as e:
        print(f"❌ 导出失败：{e}", file=sys.stderr)
        return 2

    run = manifest["run"]
    print(f"✅ 已导出回放包 → {output_dir}")
    print(f"   run_id:       {run['id']}")
    print(f"   project:      {run['project']}")
    print(f"   status:       {run['status']}  outcome: {run['outcome']}")
    print(f"   steps:        {len(manifest['steps'])}")
    print(f"   artifacts:    {len(manifest['artifacts'])}")
    print(f"   timeline:     {'supported' if manifest['timeline_supported'] else 'NOT supported'}")
    print(f"   source_commit:{run['source_commit']}")

    result = validate_replay_bundle(output_dir)
    if not result["ok"]:
        print("❌ 回放包校验失败：", file=sys.stderr)
        for e in result["errors"]:
            print(f"   - {e}", file=sys.stderr)
        return 1
    print("✅ 回放包完整性校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
