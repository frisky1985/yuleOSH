"""受控文档覆盖保护（doc_guard）。

dogfood 事故：在本仓库根跑流水线，SYS.1 按 spec 只派生出 1 条系统需求，直接
覆盖了仓库里 34 条的 ``docs/system-requirements.md`` 并被自动提交。规则不是
"别写 docs/"，而是"别让更穷的产物静默替换更富的基线"。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.pipeline import doc_guard
from yuleosh.pipeline.doc_guard import count_requirements, guarded_write


def _session(tmp_path: Path) -> SimpleNamespace:
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    return SimpleNamespace(project_dir=str(tmp_path), session_dir=str(session_dir))


def _sys_doc(n: int) -> str:
    rows = "\n".join(f"- SYS-REQ-{i:03d}: 能力 {i}" for i in range(1, n + 1))
    return f"# 系统需求\n\n## 可追溯性\n\n{rows}\n"


def test_writes_normally_when_target_absent(tmp_path):
    session = _session(tmp_path)
    target = tmp_path / "docs" / "system-requirements.md"

    path = guarded_write(session, target, _sys_doc(5))

    assert path == target
    assert count_requirements(target.read_text("utf-8")) == 5


def test_blocks_downgrade_and_keeps_existing_baseline(tmp_path):
    session = _session(tmp_path)
    target = tmp_path / "docs" / "system-requirements.md"
    target.parent.mkdir(parents=True)
    target.write_text(_sys_doc(34), encoding="utf-8")

    path = guarded_write(session, target, _sys_doc(1))

    assert path != target, "降级产物不得写进受控路径"
    assert count_requirements(target.read_text("utf-8")) == 34
    assert count_requirements(path.read_text("utf-8")) == 1
    assert path.parent.parent.name == "session"
    evidence = (tmp_path / ".osh" / "evidence" / "doc-guard.jsonl").read_text("utf-8")
    assert "downgrade_blocked" in evidence
    assert '"requirements_before": 34' in evidence


def test_allows_rewrite_when_not_a_downgrade(tmp_path):
    session = _session(tmp_path)
    target = tmp_path / "docs" / "system-requirements.md"
    target.parent.mkdir(parents=True)
    target.write_text(_sys_doc(10), encoding="utf-8")

    path = guarded_write(session, target, _sys_doc(9))

    assert path == target
    assert count_requirements(target.read_text("utf-8")) == 9


def test_explicit_force_allows_overwrite(tmp_path, monkeypatch):
    session = _session(tmp_path)
    target = tmp_path / "docs" / "system-requirements.md"
    target.parent.mkdir(parents=True)
    target.write_text(_sys_doc(34), encoding="utf-8")
    monkeypatch.setenv(doc_guard.ENV_OVERWRITE, "1")

    path = guarded_write(session, target, _sys_doc(1))

    assert path == target
    assert count_requirements(target.read_text("utf-8")) == 1


def test_count_requirements_ignores_non_requirement_tokens():
    text = "SYS-REQ-001 SYS-REQ-001 SWE-REQ-002 SCM-CAN-001 v1.2 2026-01-02"
    assert count_requirements(text) == 3


@pytest.mark.parametrize("env_value", ["force", "true", "YES", "on"])
def test_overwrite_forced_accepts_common_truthy_values(monkeypatch, env_value):
    monkeypatch.setenv(doc_guard.ENV_OVERWRITE, env_value)
    assert doc_guard.overwrite_forced() is True
