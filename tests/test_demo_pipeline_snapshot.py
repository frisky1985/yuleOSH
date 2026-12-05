"""Demo 离线步骤快照必须真实反映后端 PIPELINE_STEPS 注册表。"""

import importlib.util
import json
from pathlib import Path

from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "gen_demo_pipeline_snapshot.py"
SNAPSHOT = REPO_ROOT / "frontend" / "src" / "lib" / "demo-pipeline-snapshot.generated.json"


def _load_generator():
    spec = importlib.util.spec_from_file_location("gen_demo_pipeline_snapshot", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _expected_steps():
    return [
        {"index": index, "key": key, "agent": agent, "name": name}
        for index, (key, agent, name, _handler) in enumerate(PIPELINE_STEPS, start=1)
    ]


def test_snapshot_renderer_matches_registry_exactly():
    generator = _load_generator()

    payload = json.loads(generator.render_snapshot())

    assert payload["source"] == "PIPELINE_STEPS"
    assert payload["count"] == len(PIPELINE_STEPS)
    assert payload["steps"] == _expected_steps()
    assert len({step["key"] for step in payload["steps"]}) == len(PIPELINE_STEPS)


def test_generated_snapshot_is_current():
    generator = _load_generator()

    assert SNAPSHOT.is_file(), "生成前端快照后才能供 demo 离线使用"
    assert json.loads(SNAPSHOT.read_text(encoding="utf-8")) == json.loads(
        generator.render_snapshot()
    )


def test_frontend_dev_and_build_regenerate_snapshot():
    package = json.loads(
        (REPO_ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
    )

    for script in ("predev", "prebuild"):
        assert "../scripts/gen_demo_pipeline_snapshot.py" in package["scripts"][script]
