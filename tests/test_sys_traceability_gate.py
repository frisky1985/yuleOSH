"""SYS 需求追溯门禁（scripts/check_sys_traceability.py）单元测试。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_sys_traceability.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_sys_traceability", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


DOC_OK = """# 系统需求

## 系统需求

- **SYS-REQ-001** ← RS-001 — 系统应满足「RS-001」（SHALL）。
- **SYS-REQ-002** ← SWR-001.1 — 系统应满足「SWR-001.1」（SHALL）。

## 可追溯性

- 上游来源: 项目 spec
"""

DOC_DEGRADED = """# 系统需求

## 系统需求

- **SYS-REQ-001** — 系统应提供「通用系统功能（由 spec 派生）」能力（SHALL）。
"""


def test_passes_when_doc_keeps_requirements_and_trace(tmp_path):
    doc = tmp_path / "system-requirements.md"
    doc.write_text(DOC_OK, encoding="utf-8")
    base = tmp_path / "baseline.json"
    base.write_text(json.dumps({"sys_req_count": 2}), encoding="utf-8")

    assert _load().check(doc, base) == []


def test_fails_when_count_drops_below_baseline(tmp_path):
    """降级提交的原样复现：34 条塌成 1 条。"""
    doc = tmp_path / "system-requirements.md"
    doc.write_text(DOC_DEGRADED, encoding="utf-8")
    base = tmp_path / "baseline.json"
    base.write_text(json.dumps({"sys_req_count": 34}), encoding="utf-8")

    errors = _load().check(doc, base)

    assert any("被降级" in e for e in errors)
    assert any("上游绑定" in e for e in errors)


def test_fails_when_trace_section_missing(tmp_path):
    doc = tmp_path / "system-requirements.md"
    doc.write_text(
        "- **SYS-REQ-001** ← RS-001 — x\n", encoding="utf-8"
    )

    errors = _load().check(doc, tmp_path / "none.json")

    assert any("可追溯性" in e for e in errors)


def test_fails_when_doc_missing(tmp_path):
    errors = _load().check(tmp_path / "nope.md", tmp_path / "none.json")
    assert errors and "缺少追溯文档" in errors[0]


def test_update_writes_baseline(tmp_path):
    doc = tmp_path / "system-requirements.md"
    doc.write_text(DOC_OK, encoding="utf-8")
    base = tmp_path / "baseline.json"

    assert _load().main(["--doc", str(doc), "--baseline", str(base), "--update"]) == 0
    assert json.loads(base.read_text(encoding="utf-8"))["sys_req_count"] == 2


def test_main_exits_nonzero_on_degraded_doc(tmp_path):
    doc = tmp_path / "system-requirements.md"
    doc.write_text(DOC_DEGRADED, encoding="utf-8")
    base = tmp_path / "baseline.json"
    base.write_text(json.dumps({"sys_req_count": 34}), encoding="utf-8")

    assert _load().main(["--doc", str(doc), "--baseline", str(base)]) == 1
