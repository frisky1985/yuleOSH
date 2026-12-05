#!/usr/bin/env python3
"""Generate the demo's read-only snapshot from the real pipeline registry."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from yuleosh.pipeline.step_handlers import PIPELINE_STEPS  # noqa: E402

OUTPUT = ROOT / "frontend" / "src" / "lib" / "demo-pipeline-snapshot.generated.json"


def render_snapshot() -> str:
    steps = [
        {"index": index, "key": key, "agent": agent, "name": name}
        for index, (key, agent, name, _handler) in enumerate(PIPELINE_STEPS, start=1)
    ]
    payload = {
        "source": "PIPELINE_STEPS",
        "count": len(steps),
        "steps": steps,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    OUTPUT.write_text(render_snapshot(), encoding="utf-8")
    print(f"generated {OUTPUT} ({len(PIPELINE_STEPS)} steps)")


if __name__ == "__main__":
    main()
