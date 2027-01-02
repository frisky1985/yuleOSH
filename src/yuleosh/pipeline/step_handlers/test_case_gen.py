#!/usr/bin/env python3

# @req SWR-001.2
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
Step: test_case_gen — 独立 test case generator (Q6).

从 spec 的 SHALL 陈述和 GIVEN/WHEN/THEN 场景确定性生成结构化测试用例骨架。
输出 test-cases.json，格式与 RTM 直接 join：
  {req_id}::{scenario_id} 作为 test_id。

设计目标:
- 纯确定性：不调用 LLM，基于 spec 解析生成骨架
- 输出格式与 JUnit testcase name 约定对齐
- alm/traceability.py scan_test_reports 可直接识别 test-cases.json
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from yuleosh.pipeline.session import PipelineSession, PipelineStepError
# 与切片阶段共用同一份需求标题正则，避免两处对 "### SCM-PLAT-001:" 的
# 识别口径漂移（切片认为它是需求、用例生成却不认 → 用例追溯不到需求）。
from yuleosh.pipeline.spec_slicing import requirement_headings

log = logging.getLogger("pipeline.step_handlers.test_case_gen")

__all__ = ["run_test_case_gen", "step_test_case_gen"]


# ── Spec parsing ──────────────────────────────────────────────────────────────

_SHALL_RE = re.compile(
    r'\b(?:RS|SWR|SRS|REQ|TS)-\d+(?:\.\d+)*\b',
    re.IGNORECASE,
)

_GIVEN_RE = re.compile(r'(?i)^#+\s*|GIVEN\s*[:\-]?\s*(.+)', re.MULTILINE)


class _ScenarioParser:
    """Parse GIVEN/WHEN/THEN blocks from a spec text."""

    _BLOCK_SEP = re.compile(r'\n(?=#{2,4}\s)')
    # 2027-01-02：spec 里的场景条目普遍写成 Markdown 列表
    # （``- GIVEN ... / - WHEN ... / - THEN ...``），旧正则用 ``.match()``
    # 要求 GIVEN 出现在行首 → 一条场景都抽不到（实测 test-cases.json 0 条，
    # 下游 verify-loop 报 0/27 SHALL 覆盖）。这里允许列表符号前缀。
    _BULLET = r'(?i)^\s*(?:[-*+]\s*)?'
    _GIVEN = re.compile(_BULLET + r'GIVEN\s*[:\-]?\s*(.*)')
    _WHEN = re.compile(_BULLET + r'WHEN\s*[:\-]?\s*(.*)')
    _THEN = re.compile(_BULLET + r'THEN\s*[:\-]?\s*(.*)')

    def parse(self, text: str) -> list[dict[str, Any]]:
        scenarios = []
        for offset, block in self._iter_blocks(text):
            if not re.search(r'(?i)GIVEN', block):
                continue
            if not re.search(r'(?i)WHEN', block):
                continue
            scenario = self._parse_block(block.strip())
            if scenario:
                # 记下块在原文中的起点：场景块本身往往不含需求 ID
                # （"### Scenario: ..."），需要靠它回溯最近的需求标题。
                scenario["offset"] = offset
                scenarios.append(scenario)
        return scenarios

    def _iter_blocks(self, text: str) -> list[tuple[int, str]]:
        """按标题边界切块，并保留每块的原文偏移。"""
        starts = [m.start() for m in self._BLOCK_SEP.finditer(text)]
        if not starts:
            # flat text — split on blank lines
            blocks, offset = [], 0
            for chunk in re.split(r'(\n\s*\n)', text):
                if chunk.strip() and not re.fullmatch(r'\s*\n\s*', chunk):
                    blocks.append((offset, chunk))
                offset += len(chunk)
            return blocks
        bounds = [0, *starts, len(text)]
        return [(bounds[i], text[bounds[i]:bounds[i + 1]])
                for i in range(len(bounds) - 1)]

    def _parse_block(self, block: str) -> dict[str, Any] | None:
        given, when, then = [], "", []
        current = None
        for line in block.splitlines():
            s = line.strip()
            if not s:
                continue
            gm = self._GIVEN.match(s)
            wm = self._WHEN.match(s)
            tm = self._THEN.match(s)
            if gm:
                current = "given"
                rest = gm.group(1).strip()
                if rest:
                    given.append(rest)
            elif wm:
                current = "when"
                rest = wm.group(1).strip()
                if rest:
                    when = rest
            elif tm:
                current = "then"
                rest = tm.group(1).strip()
                if rest:
                    then.append(rest)
            elif current == "given" and s:
                given.append(s)
            elif current == "when" and not when and s:
                when = s
            elif current == "then" and s:
                then.append(s)

        if not given or not when:
            return None
        return {"given": given, "when": when, "then": then, "raw_block": block}


def _requirement_headings(text: str) -> list[tuple[int, str]]:
    """``[(原文偏移, 需求 ID)]``（与切片阶段同一口径，见 spec_slicing）。"""
    return requirement_headings(text)


def _nearest_requirement_id(
    headings: list[tuple[int, str]],
    offset: int,
) -> str:
    """取 ``offset`` 之前最近的一个需求标题 ID（回溯归属）。"""
    nearest = ""
    for pos, req_id in headings:
        if pos > offset:
            break
        nearest = req_id
    return nearest


def _extract_req_ids(text: str, known_ids: list[str] | None = None) -> list[str]:
    """Extract requirement IDs referenced in a block.

    ``known_ids`` 非空时只接受"spec 里真实声明过"的 ID（整词匹配）。这样
    ``SCM-DIAG-001`` 这类多段 ID 可以被识别，同时不会把 ``ISO-26262`` 之类
    的编号误判成需求。
    """
    if not known_ids:
        return list(dict.fromkeys(m.upper() for m in _SHALL_RE.findall(text)))
    found = []
    for req_id in known_ids:
        pattern = r'(?<![\w-])' + re.escape(req_id) + r'(?![\w-])'
        if re.search(pattern, text, re.IGNORECASE):
            found.append(req_id)
    return list(dict.fromkeys(found))


def _scenario_id(index: int, when_text: str) -> str:
    """Generate a stable short scenario ID."""
    slug = re.sub(r'[^a-z0-9]+', '-', when_text.lower().strip())[:40].strip('-')
    return f"SC-{index + 1:03d}-{slug}" if slug else f"SC-{index + 1:03d}"


def _derive_title(when: str, given: list[str]) -> str:
    """Derive a readable test case title."""
    when_clean = re.sub(r'\s+', ' ', when).strip()
    return f"When {when_clean}" if when_clean else "Unnamed scenario"


def _build_test_case(
    index: int,
    scenario: dict[str, Any],
    req_ids: list[str],
    spec_path: str,
) -> dict[str, Any]:
    given = scenario["given"]
    when = scenario["when"]
    then = scenario["then"]

    scenario_id = _scenario_id(index, when)
    # Primary req_id: first extracted or "REQ-UNKNOWN"
    req_id = req_ids[0] if req_ids else "REQ-UNKNOWN"
    test_id = f"{req_id}::{scenario_id}"

    return {
        "test_id": test_id,
        "req_id": req_id,
        "req_ids": req_ids,
        "scenario_id": scenario_id,
        "title": _derive_title(when, given),
        "preconditions": given,
        "steps": [when] if isinstance(when, str) else when,
        "expected": then,
        "status": "generated",
        "spec_source": spec_path,
    }


# ── Main runner ───────────────────────────────────────────────────────────────

def run_test_case_gen(
    spec_path: str,
    session_name: str = "",
) -> dict[str, Any]:
    """Parse spec and generate structured test case skeletons.

    Returns a dict with:
      - test_cases: list of test case dicts
      - test_count: int
      - spec_path: str
      - generated_at: ISO timestamp
      - status: "ok" | "empty"
    """
    spec_text = ""
    try:
        spec_text = Path(spec_path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        log.warning("Cannot read spec %s: %s", spec_path, e)

    parser = _ScenarioParser()
    scenarios = parser.parse(spec_text)

    headings = _requirement_headings(spec_text)
    declared = list(dict.fromkeys(req_id for _, req_id in headings))

    test_cases = []
    for i, scenario in enumerate(scenarios):
        req_ids = _extract_req_ids(scenario.get("raw_block", ""), declared)
        if not req_ids:
            # 场景块（"### Scenario: ..."）本身不带需求 ID → 回溯到它前面
            # 最近的需求标题，用例才可追溯到需求。
            nearest = _nearest_requirement_id(headings, scenario.get("offset", 0))
            if nearest:
                req_ids = [nearest]
        if not req_ids:
            # Fall back to scanning the surrounding spec text for IDs near this block
            req_ids = _extract_req_ids(spec_text)[:3]
        tc = _build_test_case(i, scenario, req_ids, spec_path)
        test_cases.append(tc)

    return {
        "session": session_name,
        "spec_path": spec_path,
        "generated_at": datetime.now().isoformat(),
        "test_count": len(test_cases),
        "status": "ok" if test_cases else "empty",
        "test_cases": test_cases,
    }


# ── Pipeline step ─────────────────────────────────────────────────────────────

def step_test_case_gen(session: PipelineSession) -> str:
    """Step: deterministic test case generator from spec scenarios (Q6).

    Parses GIVEN/WHEN/THEN blocks from the spec and outputs a structured
    test-cases.json. No LLM call — pure deterministic parsing.

    Output: session.session_dir/test-cases.json
    Artifact key: session.artifacts["test-cases"]
    """
    try:
        print("  🧩 [test-case-gen] 生成结构化测试用例骨架...")

        spec_path = getattr(session, "spec_path", "")
        if not spec_path:
            log.warning("test_case_gen: no spec_path on session — skipping")
            out = _write_skip(session, "no spec_path")
            return str(out)

        result = run_test_case_gen(spec_path, session_name=session.name)
        test_count = result["test_count"]

        out_path = Path(session.session_dir) / "test-cases.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(result, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        # AUD-ASPICE-001 NC-03: 通道 B 隔离自证 —— 测试产物只允许由 spec
        # 派生；把「是否混入源码函数体」的确定性检查结果写进产物，
        # 供评审/审计直接判断测试上下文有没有接触实现。
        result["context_isolation"] = "spec-only"
        try:
            from yuleosh.pipeline.verification_independence import source_body_leak

            project_dir = Path(spec_path).resolve().parent.parent
            result["source_body_leak"] = source_body_leak(out_path, project_dir)
        except Exception as e:  # noqa: BLE001 — 隔离自证失败不阻断，但如实记录
            result["source_body_leak"] = []
            result["source_body_leak_error"] = str(e)
        out_path.write_text(
            json.dumps(result, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        session.artifacts["test-cases"] = str(out_path)

        icon = "✅" if test_count > 0 else "⚠️"
        print(f"  {icon} [test-case-gen] 生成 {test_count} 条测试用例 → {out_path.name}")
        log.info("test_case_gen: %d test cases written to %s", test_count, out_path)
        return str(out_path)

    except PipelineStepError:
        raise
    except Exception as e:
        log.error("test_case_gen step failed: %s", e)
        raise PipelineStepError(f"test_case_gen step failed: {e}") from e


def _write_skip(session: PipelineSession, reason: str) -> Path:
    out_path = Path(session.session_dir) / "test-cases.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps({
            "session": session.name,
            "status": "skipped",
            "reason": reason,
            "test_count": 0,
            "test_cases": [],
            "generated_at": datetime.now().isoformat(),
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    session.artifacts["test-cases"] = str(out_path)
    return out_path
