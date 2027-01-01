"""Phase 1.3 — 架构文档定点补写（doc_repair）。

验证失败时不能整篇重写（模型不稳定、会把已通过的部分写坏），只能补
确定性验证点名的缺口：Design Units 表按规范重渲染并**替换**原表（追加第二
张表不会被 ``_parse_table_under`` 读到），缺失章节逐章补写。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.pipeline import doc_repair
from yuleosh.pipeline.doc_repair import (
    _normalize_rows,
    _replace_table_under,
    repair_architecture_document,
)
from yuleosh.pipeline.internal_verification import verify_architecture

SPEC = """# Seat controller platform

## 需求

### SCM-PLAT-001: Mode state machine
- The system SHALL expose the platform mode state machine.

### SCM-CAN-001: CAN frames
- The system SHALL decode CAN frames.

### SCM-PWR-001: Power modes
- The system SHALL manage power modes.

## 状态所有权

| state | owner | header |
|---|---|---|
| platform mode | ScmPlatform | ScmPlatform.h |
"""

#: 只覆盖 1/3 需求的架构文档（模拟真实模型漏行）
ARCH_MISSING_COVERAGE = """# Seat controller — Architecture Design

## Project Overview
Seat controller platform.

## Directory Structure
| path | purpose |
|---|---|
| src/scm | controller |

## Bounded Contexts
- platform

## Architecture Decision Records
| id | decision |
|---|---|
| ADR-001 | static allocation |

## Key Design Considerations
- determinism

## Design Units
| DES-ID | Module | Satisfies | Interfaces |
|---|---|---|---|
| `DES-PLAT-001` | platform | SCM-PLAT-001 | ScmPlatform.h |
"""


def _session(tmp_path: Path) -> SimpleNamespace:
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC, encoding="utf-8")
    sessions = tmp_path / "sessions"
    sessions.mkdir(exist_ok=True)
    return SimpleNamespace(
        name="doc-repair",
        spec_path=str(spec),
        project_dir=str(tmp_path),
        session_dir=sessions,
        mock_mode=False,
    )


def _table_reply(rows: list[tuple[str, str, str, str]]) -> dict:
    lines = ["| DES-ID | Module | Satisfies | Interfaces |", "|---|---|---|---|"]
    lines += [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in rows]
    return {"content": "\n".join(lines), "usage": {}}


class _FakeLLM:
    def __init__(self, reply):
        self.reply = reply
        self.calls: list[str] = []

    def __call__(self, session, system_prompt, user_prompt, max_tokens=0):
        self.calls.append(user_prompt)
        return self.reply


def test_normalize_rows_drops_invented_ids_and_fills_module():
    rows = _normalize_rows(
        [
            ["DES-ID", "Module", "Satisfies", "Interfaces"],   # 表头残留
            ["`DES-POS-001`", "", "SCM-PLAT-001, SCM-FAKE-999", "x.h"],
            ["not-a-design-unit", "m", "SCM-CAN-001", ""],
            ["DES-CAN-001", "can", "", ""],                    # 无需求 → 丢
        ],
        ["SCM-PLAT-001", "SCM-CAN-001"],
    )
    assert rows[0][0] == "DES-POS-001"
    assert rows[0][1] == "pos"                 # 空 Module 按域补
    assert rows[0][2] == "SCM-PLAT-001"        # 发明的 ID 被剔除
    assert rows[1][0] == "DES-002"             # 非法 ID 重编，行内容保留
    assert rows[1][2] == "SCM-CAN-001"
    assert len(rows) == 2                      # 无需求的孤儿行被丢弃


def test_replace_table_under_replaces_first_table_only():
    text = ARCH_MISSING_COVERAGE
    table = doc_repair._render_table([["DES-001", "platform", "SCM-PLAT-001", ""]])
    patched = _replace_table_under(text, "design units", table)
    assert "`DES-PLAT-001`" not in patched
    assert patched.count("| DES-ID |") == 1
    # 之后的章节不受影响
    assert "## Key Design Considerations" in patched


def test_replace_table_under_appends_when_heading_absent():
    patched = _replace_table_under("# Doc\n\nbody\n", "design units", "| a |")
    assert "## Design Units" in patched
    assert patched.rstrip().endswith("| a |")


def test_design_unit_id_regex_accepts_domain_ids():
    from yuleosh.spec.ssot import DESIGN_UNIT_ID_RE

    for ok in ("DES-001", "DES-SYS-001", "DES-POS-001", "DES-SCM-POS-001"):
        assert DESIGN_UNIT_ID_RE.fullmatch(ok), ok
    assert not DESIGN_UNIT_ID_RE.fullmatch("DESIGN-001")


def test_repair_fills_missing_design_unit_rows(tmp_path):
    session = _session(tmp_path)
    arch = tmp_path / "architecture.md"
    arch.write_text(ARCH_MISSING_COVERAGE, encoding="utf-8")

    before = verify_architecture(session, str(arch))
    assert before["status"] == "failed"
    failing = {c["name"] for c in before["checks"] if not c["passed"]}
    assert "all_requirements_covered" in failing

    llm = _FakeLLM(_table_reply([
        ("DES-PLAT-001", "platform", "SCM-PLAT-001", "ScmPlatform.h"),
        ("DES-CAN-001", "can", "SCM-CAN-001", "ScmCan.h"),
        ("DES-PWR-001", "power", "SCM-PWR-001", "ScmPwr.h"),
    ]))
    verdict = repair_architecture_document(session, arch, call_llm=llm)

    assert verdict["status"] == "passed", [
        c for c in verdict["checks"] if not c["passed"]
    ]
    assert len(llm.calls) == 1
    # 表被替换而不是追加
    text = arch.read_text(encoding="utf-8")
    assert text.count("| DES-ID |") == 1
    assert "DES-PWR-001" in text


def test_repair_second_attempt_targets_still_missing_ids(tmp_path):
    session = _session(tmp_path)
    arch = tmp_path / "architecture.md"
    arch.write_text(ARCH_MISSING_COVERAGE, encoding="utf-8")

    replies = [
        _table_reply([
            ("DES-PLAT-001", "platform", "SCM-PLAT-001", "ScmPlatform.h"),
            ("DES-CAN-001", "can", "SCM-CAN-001", "ScmCan.h"),
        ]),
        _table_reply([
            ("DES-PLAT-001", "platform", "SCM-PLAT-001", "ScmPlatform.h"),
            ("DES-CAN-001", "can", "SCM-CAN-001", "ScmCan.h"),
            ("DES-PWR-001", "power", "SCM-PWR-001", "ScmPwr.h"),
        ]),
    ]
    calls: list[str] = []

    def fake_llm(session, system_prompt, user_prompt, max_tokens=0):
        calls.append(user_prompt)
        return replies[min(len(calls) - 1, len(replies) - 1)]

    verdict = repair_architecture_document(session, arch, call_llm=fake_llm)
    assert verdict["status"] == "passed"
    assert len(calls) == 2
    assert "SCM-PWR-001" in calls[1]     # 第二轮只盯仍未覆盖的需求


def test_repair_returns_failure_when_model_unhelpful(tmp_path):
    session = _session(tmp_path)
    arch = tmp_path / "architecture.md"
    arch.write_text(ARCH_MISSING_COVERAGE, encoding="utf-8")

    llm = _FakeLLM({"content": "抱歉，我无法完成。", "usage": {}})
    verdict = repair_architecture_document(session, arch, call_llm=llm)
    assert verdict["status"] == "failed"      # 不写假绿
    assert Path(arch).read_text(encoding="utf-8") == ARCH_MISSING_COVERAGE


# ── Phase 2: 补写必须与 spec 契约同名 ─────────────────────────────────


def test_normalize_rows_recovers_module_from_contract_headers():
    rows = _normalize_rows(
        [
            ["DES-001", "SeatCtrl", "SCM-Plat-001", "ScmPlatform.h ScmPlatform_Init"],
            ["DES-002", "未知", "SCM-CAN-001", "ScmCan.h ScmCan_Init"],
            ["DES-003", "无主", "SCM-CAN-001", "IF-001"],
            ["DES-004", "SeatCtrl", "SCM-CAN-001", "SeatCtrl.h"],
        ],
        ["SCM-PLAT-001", "SCM-CAN-001"],
        ["ScmPlatform", "ScmCan"],
    )

    assert rows[0][1] == "ScmPlatform", "Interfaces 里出现的契约模块可复原 Module"
    assert rows[0][3].startswith("ScmPlatform.h")
    assert rows[1][1] == "ScmCan"
    assert "ScmCan.h" in rows[1][3]
    # 契约里找不到任何依据的行必须丢弃：落盘时没有头文件可编译
    assert len(rows) == 2


def test_repair_prompt_lists_contract_modules(tmp_path):
    session = _session(tmp_path)
    session.spec_path = str(tmp_path / "contract-spec.md")
    Path(session.spec_path).write_text(CONTRACT_SPEC, encoding="utf-8")
    arch = tmp_path / "architecture.md"
    arch.write_text(ARCH_MISSING_COVERAGE, encoding="utf-8")

    llm = _FakeLLM(_table_reply([
        ("DES-001", "ScmPlatform", "SCM-PLAT-001, SCM-CAN-001", "ScmPlatform.h"),
    ]))
    repair_architecture_document(session, arch, call_llm=llm)

    assert llm.calls, "补写必须真的请求模型"
    assert "ScmPlatform → ScmPlatform.h" in llm.calls[0]


CONTRACT_SPEC = """# Seat controller

## 需求

### SCM-PLAT-001: 平台模式
- The system SHALL keep a platform mode state machine

### SCM-CAN-001: CAN
- The system SHALL decode CAN frames

## 接口契约

### ScmPlatform.h

```c
// @req SCM-PLAT-001
Std_ReturnType ScmPlatform_Init(void);
```

### ScmCan.h

```c
// @req SCM-CAN-001
Std_ReturnType ScmCan_Init(void);
```
"""
