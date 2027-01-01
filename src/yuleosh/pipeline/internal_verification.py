"""P1 internal deterministic verifiers.

Closes the generation/verification split for the two steps that previously had
no linked verifier (``test-planning`` and ``final-report``).  These checks are
deterministic and run *after* the generation handler produces its artifact: a
successful generation does **not** turn the step green unless the corresponding
``*.verify`` checker also passes and leaves a verification evidence record.

Fail-closed contract:
  * no verification record        -> unverified, not green
  * verification failed           -> failed, not green
  * evidence missing / tampered   -> failed, not green
  * reported facts != actual facts -> failed, not green
  * narrative contradicts facts   -> failed, not green
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

from yuleosh.pipeline.session import PipelineStepError

#: Markdown sections a test plan must contain.
REQUIRED_TEST_PLAN_SECTIONS = (
    "Test Strategy",
    "Traceability Matrix",
    "Coverage Targets",
    "Test Environment",
)

#: Test levels that must be mentioned in the plan.
REQUIRED_TEST_LEVELS = ("Unit", "Integration", "E2E")

#: Columns the traceability matrix must expose.
REQUIRED_TRACE_COLUMNS = (
    "requirement_id",
    "test_case_id",
    "level",
    "status",
    "preconditions",
    "expected_result",
    "acceptance_criteria",
)

#: Marker treated as a deliberate non-requirement supplementary test case.
_NA_MARKER = "N/A"

#: Narrative phrases that claim an overall pass.  Only checked when the
#: underlying execution facts are *not* green — a truthful all-green report may
#: use them freely.
_PASS_NARRATIVE_PATTERNS = (
    re.compile(r"pipeline\s*:?\s*(pass|passed)", re.IGNORECASE),
    re.compile(r"all\s+gates?\s+(passed|pass)", re.IGNORECASE),
    re.compile(r"all\s+steps?\s+(passed|pass)", re.IGNORECASE),
    re.compile(r"overall[\s\S]{0,20}?(pass|passed)", re.IGNORECASE),
)
_PASS_NARRATIVE_ZH = (
    "全部通过", "所有门禁通过", "全部门禁通过", "流水线通过", "全部步骤通过",
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _artifact_fact(path: str) -> dict[str, Any]:
    p = Path(path)
    fact: dict[str, Any] = {"path": str(path), "exists": False, "size": 0, "sha256": ""}
    if p.is_file():
        try:
            fact["exists"] = True
            fact["size"] = p.stat().st_size
            fact["sha256"] = _sha256_file(str(p))
        except OSError:
            fact["exists"] = False
    return fact


def _heading_lines(text: str) -> list[str]:
    return [
        line.strip()
        for line in text.splitlines()
        if re.match(r"^#{1,6}\s+", line.strip())
    ]


def _parse_table_under(text: str, heading_keyword: str) -> tuple[list[str], list[dict[str, str]]]:
    """Return (columns, rows) for the first table under a heading that contains
    ``heading_keyword`` (case-insensitive).  Returns ([], []) when absent."""
    lines = text.splitlines()
    keyword = heading_keyword.lower()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^#{1,6}\s+", line) and keyword in line.lower():
            start = i + 1
            break
    if start is None:
        return [], []
    # Find the first table line after the heading.
    table_start = None
    for i in range(start, len(lines)):
        if lines[i].lstrip().startswith("|"):
            table_start = i
            break
    if table_start is None:
        return [], []
    table_lines = []
    for i in range(table_start, len(lines)):
        if not lines[i].lstrip().startswith("|"):
            break
        table_lines.append(lines[i].strip())
    if len(table_lines) < 2:
        return [], []

    def _norm(col: str) -> str:
        # 2026-12-28: 表头常带括号说明（如 "Level (Unit/Integration/E2E)"），
        # 按字面归一为 level_(unit/integration/e2e) 会让列名校验与行取值失配。
        # 先剥离括号附注再归一。
        bare = re.sub(r"[（(][^）)]*[）)]", "", col)
        return re.sub(r"[\s\-]+", "_", bare.strip().lower())

    columns = [_norm(c) for c in table_lines[0].strip("|").split("|")]
    rows: list[dict[str, str]] = []
    for raw in table_lines[2:]:  # skip header + separator
        # 2027-01-02: 单元格常被写成 `DES-001` / **DES-001**，按字面取会让
        # design_rows_complete 把合法 ID 判成非法（实测 4 行全红）。
        cells = [_strip_inline_markup(c) for c in raw.strip("|").split("|")]
        row: dict[str, str] = {}
        for idx, col in enumerate(columns):
            row[col] = cells[idx] if idx < len(cells) else ""
        rows.append(row)
    return columns, rows


def _strip_inline_markup(cell: str) -> str:
    """去掉表格单元格里的行内标记：反引号 / 粗体 / 斜体。"""
    text = cell.strip()
    text = text.replace("`", "")
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    return text.strip()


def _parse_traceability_table(text: str) -> tuple[list[str], list[dict[str, str]]]:
    """Return (columns, rows) for the first table under the Traceability Matrix
    heading.  Returns ([], []) when no table is found."""
    return _parse_table_under(text, "traceability matrix")


def _check(name: str, passed: bool, detail: str = "") -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


# ---------------------------------------------------------------------------
# Test plan verification
# ---------------------------------------------------------------------------

def verify_test_plan(plan_path: str, requirements: list[str]) -> dict[str, Any]:
    """Deterministically verify a generated test plan.

    Returns a dict with ``status`` ("passed"|"failed"), ``checks``,
    ``requirement_ids``, ``traced_requirement_ids`` and ``test_case_count``.
    """
    checks: list[dict[str, Any]] = []
    traced: set[str] = set()
    test_case_count = 0
    req_ids = list(requirements or [])

    path = Path(plan_path)
    text = ""
    file_ok = path.is_file()
    if file_ok:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            file_ok = False
    checks.append(_check("plan_file_readable", file_ok,
                         "" if file_ok else f"cannot read {plan_path}"))
    if not file_ok:
        return _verdict(checks, req_ids, sorted(traced), test_case_count)

    headings = _heading_lines(text)
    for section in REQUIRED_TEST_PLAN_SECTIONS:
        present = any(section.lower() in h.lower() for h in headings)
        checks.append(_check(
            f"section:{section}", present,
            "" if present else f"missing section: {section}",
        ))

    for level in REQUIRED_TEST_LEVELS:
        present = level.lower() in text.lower()
        checks.append(_check(
            f"level:{level}", present,
            "" if present else f"missing test level: {level}",
        ))

    columns, rows = _parse_traceability_table(text)
    missing_cols = [c for c in REQUIRED_TRACE_COLUMNS if c not in columns]
    checks.append(_check(
        "traceability_columns", not missing_cols,
        "" if not missing_cols else f"missing columns: {missing_cols}",
    ))

    test_case_count = len(rows)
    checks.append(_check(
        "has_test_cases", test_case_count > 0,
        "" if test_case_count > 0 else "traceability matrix has no test cases",
    ))

    incomplete_rows: list[str] = []
    for idx, row in enumerate(rows, start=1):
        req = (row.get("requirement_id") or "").strip()
        tc = (row.get("test_case_id") or "").strip()
        for col in ("preconditions", "expected_result", "acceptance_criteria"):
            if not (row.get(col) or "").strip():
                incomplete_rows.append(f"row {idx} missing {col}")
        if req and req.upper() != _NA_MARKER:
            traced.add(req)
        if not req and not tc:
            incomplete_rows.append(f"row {idx} missing requirement_id and test_case_id")
    checks.append(_check(
        "rows_complete", not incomplete_rows,
        "" if not incomplete_rows else "; ".join(incomplete_rows),
    ))

    missing_reqs = [r for r in req_ids if r not in traced]
    checks.append(_check(
        "requirements_covered", not missing_reqs,
        "" if not missing_reqs else f"requirements without test cases: {missing_reqs}",
    ))

    unknown = sorted(r for r in traced if r not in req_ids)
    checks.append(_check(
        "no_unknown_requirements", not unknown,
        "" if not unknown else f"unknown requirement ids: {unknown}",
    ))

    return _verdict(checks, req_ids, sorted(traced), test_case_count)


def _verdict(checks, req_ids, traced, count) -> dict[str, Any]:
    passed = all(c["passed"] for c in checks)
    return {
        "status": "passed" if passed else "failed",
        "checks": checks,
        "requirement_ids": req_ids,
        "traced_requirement_ids": traced,
        "test_case_count": count,
    }


# ---------------------------------------------------------------------------
# SYS-layer verification (P2: SYS.1–SYS.5)
# ---------------------------------------------------------------------------

_SYS_REQ_RE = re.compile(r"SYS-REQ-\d+")
_UPSTREAM_BINDING_RE = re.compile(r"←\s*([A-Za-z][A-Za-z0-9]*-[A-Za-z0-9]+)")
_SOURCE_MARKER_RE = re.compile(r"派生来源\s*\(机读\):\s*`([^`]+)`")


def _read_text_file(path: str) -> tuple[bool, str]:
    p = Path(path)
    if not p.is_file():
        return False, ""
    try:
        return True, p.read_text(encoding="utf-8")
    except OSError:
        return False, ""


def _section_present(text: str, keyword: str) -> bool:
    return any(
        keyword.lower() in h.lower() for h in _heading_lines(text)
    )


def _result(checks: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    passed = all(c["passed"] for c in checks)
    return {
        "status": "passed" if passed else "failed",
        "checks": checks,
        **extra,
    }


def _project_doc_path(session, relative: str) -> Path:
    return Path(getattr(session, "project_dir", ".")) / relative


def _sys_requirement_ids(doc_path: Path) -> list[str]:
    """SYS-REQ ids declared in a system-requirements document (document order)."""
    ok, text = _read_text_file(str(doc_path))
    if not ok:
        return []
    seen: list[str] = []
    for rid in _SYS_REQ_RE.findall(text):
        if rid not in seen:
            seen.append(rid)
    return seen


def _upstream_requirement_ids(session, source: str) -> list[str]:
    """Recompute the upstream requirement ids the SYS.1 document must trace to."""
    from yuleosh.pipeline.step_handlers import sys_layer

    if source == "stakeholder":
        return [
            sid for sid, _desc in
            sys_layer._parse_stakeholder_requirements(
                getattr(session, "project_dir", ".")
            )
        ]
    # spec-derived: use the exact parser the handler uses.
    return [rid for rid, _stmt in sys_layer._spec_requirements(session)]


def verify_sys_requirements(session, doc_path: str) -> dict[str, Any]:
    """Verify SYS.1 traces every upstream requirement and declares its source."""
    checks: list[dict[str, Any]] = []
    ok, text = _read_text_file(doc_path)
    checks.append(_check("doc_readable", ok, "" if ok else f"cannot read {doc_path}"))
    if not ok:
        return _result(checks)

    marker = _SOURCE_MARKER_RE.search(text)
    source = marker.group(1).strip() if marker else ""
    checks.append(_check(
        "source_declared", source in ("stakeholder", "spec-derived"),
        "" if source in ("stakeholder", "spec-derived")
        else f"missing/invalid source marker: {source!r}",
    ))
    checks.append(_check("section:系统需求", _section_present(text, "系统需求"),
                         "" if _section_present(text, "系统需求")
                         else "missing 系统需求 section"))
    checks.append(_check("section:可追溯性", _section_present(text, "可追溯性"),
                         "" if _section_present(text, "可追溯性")
                         else "missing 可追溯性 section"))

    sys_ids = _sys_requirement_ids(Path(doc_path))
    checks.append(_check(
        "has_system_requirements", bool(sys_ids),
        "" if sys_ids else "no SYS-REQ entries derived",
    ))

    aligned = "❌ 双向比对未通过" not in text
    checks.append(_check(
        "bidirectional_alignment", aligned,
        "" if aligned else "SYS↔spec bidirectional alignment failed",
    ))

    upstream = _upstream_requirement_ids(session, source)
    bound = set(_UPSTREAM_BINDING_RE.findall(text))
    if upstream:
        missing = sorted(set(upstream) - bound)
        unknown = sorted(bound - set(upstream))
        checks.append(_check(
            "upstream_requirements_bound", not missing,
            "" if not missing else f"unbound upstream ids: {missing}",
        ))
        checks.append(_check(
            "no_unknown_upstream_bindings", not unknown,
            "" if not unknown else f"invented upstream ids: {unknown}",
        ))

    return _result(
        checks,
        source=source,
        system_requirement_count=len(sys_ids),
        upstream_requirement_ids=upstream,
    )


def verify_sys_architecture(session, doc_path: str) -> dict[str, Any]:
    """Verify SYS.2 covers every SYS-REQ with a declared element, no inventions."""
    from yuleosh.pipeline.step_handlers import sys_layer

    checks: list[dict[str, Any]] = []
    ok, text = _read_text_file(doc_path)
    checks.append(_check("doc_readable", ok, "" if ok else f"cannot read {doc_path}"))
    if not ok:
        return _result(checks)

    for section in ("系统元素与边界", "需求覆盖矩阵", "接口定义"):
        present = _section_present(text, section)
        checks.append(_check(
            f"section:{section}", present,
            "" if present else f"missing section: {section}",
        ))

    upstream = _sys_requirement_ids(
        _project_doc_path(session, sys_layer.SYS_REQUIREMENTS)
    )
    checks.append(_check(
        "upstream_requirements_present", bool(upstream),
        "" if upstream else "no upstream SYS-REQ to trace to",
    ))

    elements = sys_layer._parse_sys_architecture_elements(Path(doc_path))
    checks.append(_check(
        "has_system_elements", bool(elements),
        "" if elements else "no system elements derived",
    ))

    element_pairs = {(eid, req) for eid, req, _duty in elements}
    covered = {req for _eid, req in element_pairs}

    # The coverage matrix must agree with the element table in both directions:
    # no row may claim an undeclared element, and every declared element must
    # be listed as covered.
    _cols, rows = _parse_table_under(text, "需求覆盖矩阵")
    matrix_pairs = {
        ((row.get("系统元素") or "").strip(), (row.get("系统需求") or "").strip())
        for row in rows
        if (row.get("系统元素") or "").strip()
        and (row.get("系统需求") or "").strip()
        and "✅" in (row.get("覆盖状态") or "")
    }
    orphan_rows = sorted(
        f"{req}->{eid}" for eid, req in matrix_pairs if (eid, req) not in element_pairs
    )
    unlisted = sorted(
        f"{req}->{eid}" for eid, req in element_pairs if (eid, req) not in matrix_pairs
    )
    checks.append(_check(
        "coverage_matrix_consistent", not orphan_rows and not unlisted,
        "" if not orphan_rows and not unlisted
        else f"matrix/element mismatch: orphan={orphan_rows} unlisted={unlisted}",
    ))

    missing = sorted(set(upstream) - covered)
    unknown = sorted(covered - set(upstream))
    checks.append(_check(
        "all_requirements_covered", not missing,
        "" if not missing else f"uncovered SYS-REQ: {missing}",
    ))
    checks.append(_check(
        "no_unknown_requirements", not unknown,
        "" if not unknown else f"unknown SYS-REQ: {unknown}",
    ))
    return _result(
        checks,
        element_count=len(elements),
        covered_requirements=sorted(covered),
    )


def verify_sys_verification(session, doc_path: str) -> dict[str, Any]:
    """Verify SYS.3 has a verification case for every SYS-REQ, no inventions."""
    from yuleosh.pipeline.step_handlers import sys_layer

    checks: list[dict[str, Any]] = []
    ok, text = _read_text_file(doc_path)
    checks.append(_check("doc_readable", ok, "" if ok else f"cannot read {doc_path}"))
    if not ok:
        return _result(checks)

    for section in ("验证用例", "验证覆盖矩阵"):
        present = _section_present(text, section)
        checks.append(_check(
            f"section:{section}", present,
            "" if present else f"missing section: {section}",
        ))

    upstream = _sys_requirement_ids(
        _project_doc_path(session, sys_layer.SYS_REQUIREMENTS)
    )
    checks.append(_check(
        "upstream_requirements_present", bool(upstream),
        "" if upstream else "no upstream SYS-REQ to trace to",
    ))

    _case_cols, case_rows = _parse_table_under(text, "验证用例")
    case_ids = [
        (row.get("验证用例") or "").strip() for row in case_rows
    ]
    case_ids = [cid for cid in case_ids if cid]
    checks.append(_check(
        "has_verification_cases", bool(case_ids),
        "" if case_ids else "no verification cases",
    ))
    checks.append(_check(
        "verification_cases_unique", len(case_ids) == len(set(case_ids)),
        "" if len(case_ids) == len(set(case_ids)) else "duplicate verification case ids",
    ))
    incomplete = [
        cid for cid, row in zip(case_ids, case_rows)
        if not (row.get("覆盖需求") or "").strip()
        or not (row.get("验证方法") or "").strip()
        or not (row.get("验收准则框架") or "").strip()
    ]
    checks.append(_check(
        "verification_cases_complete", not incomplete,
        "" if not incomplete else f"incomplete verification cases: {incomplete}",
    ))

    case_pairs = {
        ((row.get("验证用例") or "").strip(), (row.get("覆盖需求") or "").strip())
        for row in case_rows
        if (row.get("验证用例") or "").strip()
        and (row.get("覆盖需求") or "").strip()
    }
    covered = {req for _cid, req in case_pairs}

    _cov_cols, cov_rows = _parse_table_under(text, "验证覆盖矩阵")
    matrix_pairs = {
        ((row.get("验证用例") or "").strip(), (row.get("系统需求") or "").strip())
        for row in cov_rows
        if (row.get("验证用例") or "").strip()
        and (row.get("系统需求") or "").strip()
        and "✅" in (row.get("覆盖状态") or "")
    }
    orphan_rows = sorted(
        f"{req}->{cid}" for cid, req in matrix_pairs if (cid, req) not in case_pairs
    )
    unlisted = sorted(
        f"{req}->{cid}" for cid, req in case_pairs if (cid, req) not in matrix_pairs
    )
    checks.append(_check(
        "coverage_matrix_consistent", not orphan_rows and not unlisted,
        "" if not orphan_rows and not unlisted
        else f"matrix/case mismatch: orphan={orphan_rows} unlisted={unlisted}",
    ))

    missing = sorted(set(upstream) - covered)
    unknown = sorted(covered - set(upstream))
    checks.append(_check(
        "all_requirements_covered", not missing,
        "" if not missing else f"uncovered SYS-REQ: {missing}",
    ))
    checks.append(_check(
        "no_unknown_requirements", not unknown,
        "" if not unknown else f"unknown SYS-REQ: {unknown}",
    ))
    return _result(
        checks,
        verification_case_count=len(case_ids),
        covered_requirements=sorted(covered),
    )


def verify_sys_integration(session, doc_path: str) -> dict[str, Any]:
    """Verify SYS.4 integrates every architecture element, no inventions."""
    from yuleosh.pipeline.step_handlers import sys_layer

    checks: list[dict[str, Any]] = []
    ok, text = _read_text_file(doc_path)
    checks.append(_check("doc_readable", ok, "" if ok else f"cannot read {doc_path}"))
    if not ok:
        return _result(checks)

    for section in ("集成序列", "集成覆盖矩阵"):
        present = _section_present(text, section)
        checks.append(_check(
            f"section:{section}", present,
            "" if present else f"missing section: {section}",
        ))

    elements = sys_layer._parse_sys_architecture_elements(
        _project_doc_path(session, sys_layer.SYS_ARCHITECTURE)
    )
    upstream = [eid for eid, _req, _duty in elements]
    checks.append(_check(
        "upstream_elements_present", bool(upstream),
        "" if upstream else "no upstream system elements to trace to",
    ))

    _seq_cols, seq_rows = _parse_table_under(text, "集成序列")
    step_ids = [(row.get("集成步骤") or "").strip() for row in seq_rows]
    step_ids = [sid for sid in step_ids if sid]
    checks.append(_check(
        "has_integration_steps", bool(step_ids),
        "" if step_ids else "no integration steps",
    ))
    checks.append(_check(
        "integration_steps_unique", len(step_ids) == len(set(step_ids)),
        "" if len(step_ids) == len(set(step_ids)) else "duplicate integration step ids",
    ))

    seq_pairs = {
        ((row.get("系统元素") or "").strip(), (row.get("集成步骤") or "").strip())
        for row in seq_rows
        if (row.get("系统元素") or "").strip()
        and (row.get("集成步骤") or "").strip()
    }
    covered = {eid for eid, _sid in seq_pairs}

    _cov_cols, cov_rows = _parse_table_under(text, "集成覆盖矩阵")
    matrix_pairs = {
        ((row.get("系统元素") or "").strip(), (row.get("集成步骤") or "").strip())
        for row in cov_rows
        if (row.get("系统元素") or "").strip()
        and (row.get("集成步骤") or "").strip()
        and "✅" in (row.get("覆盖状态") or "")
    }
    orphan_rows = sorted(
        f"{eid}->{sid}" for eid, sid in matrix_pairs if (eid, sid) not in seq_pairs
    )
    unlisted = sorted(
        f"{eid}->{sid}" for eid, sid in seq_pairs if (eid, sid) not in matrix_pairs
    )
    checks.append(_check(
        "coverage_matrix_consistent", not orphan_rows and not unlisted,
        "" if not orphan_rows and not unlisted
        else f"matrix/sequence mismatch: orphan={orphan_rows} unlisted={unlisted}",
    ))

    missing = sorted(set(upstream) - covered)
    unknown = sorted(covered - set(upstream))
    checks.append(_check(
        "all_elements_covered", not missing,
        "" if not missing else f"uncovered system elements: {missing}",
    ))
    checks.append(_check(
        "no_unknown_elements", not unknown,
        "" if not unknown else f"unknown system elements: {unknown}",
    ))
    return _result(
        checks,
        integration_step_count=len(step_ids),
        covered_elements=sorted(covered),
    )


def verify_sys_validation(session, doc_path: str) -> dict[str, Any]:
    """Verify SYS.5 validates every upstream item (stakeholder or SYS-REQ)."""
    from yuleosh.pipeline.step_handlers import sys_layer

    checks: list[dict[str, Any]] = []
    ok, text = _read_text_file(doc_path)
    checks.append(_check("doc_readable", ok, "" if ok else f"cannot read {doc_path}"))
    if not ok:
        return _result(checks)

    for section in ("确认场景", "确认覆盖矩阵"):
        present = _section_present(text, section)
        checks.append(_check(
            f"section:{section}", present,
            "" if present else f"missing section: {section}",
        ))

    marker = _SOURCE_MARKER_RE.search(text)
    source = marker.group(1).strip() if marker else ""
    checks.append(_check(
        "source_declared", source in ("stakeholder", "spec-derived"),
        "" if source in ("stakeholder", "spec-derived")
        else f"missing/invalid source marker: {source!r}",
    ))

    stakeholders = sys_layer._parse_stakeholder_requirements(
        getattr(session, "project_dir", ".")
    )
    if stakeholders:
        upstream = [sid for sid, _desc in stakeholders]
    else:
        upstream = _sys_requirement_ids(
            _project_doc_path(session, sys_layer.SYS_REQUIREMENTS)
        )
    checks.append(_check(
        "upstream_items_present", bool(upstream),
        "" if upstream else "no upstream requirement to validate",
    ))

    _scene_cols, scene_rows = _parse_table_under(text, "确认场景")
    scene_ids = [(row.get("确认场景") or "").strip() for row in scene_rows]
    scene_ids = [sid for sid in scene_ids if sid]
    checks.append(_check(
        "has_validation_scenarios", bool(scene_ids),
        "" if scene_ids else "no validation scenarios",
    ))
    checks.append(_check(
        "validation_scenarios_unique", len(scene_ids) == len(set(scene_ids)),
        "" if len(scene_ids) == len(set(scene_ids)) else "duplicate scenario ids",
    ))

    _cov_cols, cov_rows = _parse_table_under(text, "确认覆盖矩阵")
    scene_pairs = {
        ((row.get("确认场景") or "").strip(), (row.get("覆盖需求") or "").strip())
        for row in scene_rows
        if (row.get("确认场景") or "").strip()
        and (row.get("覆盖需求") or "").strip()
    }
    covered = {req for _sid, req in scene_pairs}
    matrix_pairs = {
        ((row.get("确认场景") or "").strip(), (row.get("需求") or "").strip())
        for row in cov_rows
        if (row.get("确认场景") or "").strip()
        and (row.get("需求") or "").strip()
        and "✅" in (row.get("覆盖状态") or "")
    }
    orphan_rows = sorted(
        f"{req}->{sid}" for sid, req in matrix_pairs if (sid, req) not in scene_pairs
    )
    unlisted = sorted(
        f"{req}->{sid}" for sid, req in scene_pairs if (sid, req) not in matrix_pairs
    )
    checks.append(_check(
        "coverage_matrix_consistent", not orphan_rows and not unlisted,
        "" if not orphan_rows and not unlisted
        else f"matrix/scenario mismatch: orphan={orphan_rows} unlisted={unlisted}",
    ))

    missing = sorted(set(upstream) - covered)
    unknown = sorted(covered - set(upstream))
    checks.append(_check(
        "all_requirements_covered", not missing,
        "" if not missing else f"uncovered requirements: {missing}",
    ))
    checks.append(_check(
        "no_unknown_requirements", not unknown,
        "" if not unknown else f"unknown requirements: {unknown}",
    ))
    return _result(
        checks,
        source=source,
        scenario_count=len(scene_ids),
        covered_requirements=sorted(covered),
    )


#: step_key -> deterministic SYS-layer verifier.
_SYS_VERIFIERS = {
    "sys-requirements": verify_sys_requirements,
    "sys-architecture": verify_sys_architecture,
    "sys-verification": verify_sys_verification,
    "sys-integration": verify_sys_integration,
    "sys-validation": verify_sys_validation,
}


# ---------------------------------------------------------------------------
# PRD-layer and architecture verification (P2)
# ---------------------------------------------------------------------------

#: S.U.P.E.R sections required in the analysis document.
_SUPER_SECTIONS = (
    "Situation", "Understanding", "Problem", "Execution", "Resources", "Priority",
)
#: architecture.md 必备章节（顺序即检查顺序）。补写逻辑
#: （``pipeline/doc_repair.py``）复用同一清单，避免两份定义漂移。
ARCH_REQUIRED_SECTIONS = (
    "Project Overview", "Directory Structure", "Bounded Contexts",
    "Architecture Decision Records", "Key Design Considerations", "Design Units",
)
#: Requirement-ID grammar shared by the traceability regexes below:
#: ``SR-001`` / ``BCM-DOOR-001`` / ``SYS-REQ-001.1``.  The middle segment is
#: not limited to four letters — ECU specs use ``LIGHT`` / ``WIPER`` / ``POWER``
#: segments, and a ``{2,4}`` bound silently drops those IDs from every check.
_REQ_ID_PATTERN = r"[A-Za-z]{2,8}(?:-[A-Za-z]{2,8})?-\d+(?:\.\d+)?"
_SUPER_TRACE_RE = re.compile(
    rf"^\s*[-*]\s*(?:\*\*)?({_REQ_ID_PATTERN})(?:\*\*)?\s*—",
    re.MULTILINE,
)
_DESIGN_REQ_RE = re.compile(rf"\b{_REQ_ID_PATTERN}\b")
_MOCK_PLACEHOLDER = "This is a mock LLM response generated by the ``--mock`` flag."


def _verification_spec(session) -> tuple[str, list[str], list[str]]:
    """Read the spec using the same parser as the generation handlers."""
    from yuleosh.pipeline.stages import _parse_spec

    spec_path = getattr(session, "spec_path", "")
    try:
        content = Path(spec_path).read_text(encoding="utf-8")
    except OSError:
        content = ""
    try:
        parsed = _parse_spec(spec_path)
    except Exception:  # noqa: BLE001 - unreadable specs fail the checks below
        parsed = {"requirements": [], "scenarios": []}
    requirements = [
        str(item.get("name", "")).upper()
        for item in parsed.get("requirements", [])
        if item.get("name")
    ]
    # Preserve compound IDs (Req-RS-001 / Req-SWR-001.1 / BCM-DOOR-001)
    # accepted by the architecture trace syntax even when the legacy spec
    # parser misses them.
    for match in re.finditer(
        rf"^#{{2,4}}\s+({_REQ_ID_PATTERN})\b",
        content,
        re.MULTILINE,
    ):
        requirement_id = match.group(1).upper()
        if requirement_id not in requirements:
            requirements.append(requirement_id)
    return content, requirements, list(parsed.get("scenarios", []))


def _required_sections(checks: list[dict[str, Any]], text: str,
                       sections: tuple[str, ...]) -> None:
    for section in sections:
        present = _section_present(text, section)
        checks.append(_check(
            f"section:{section}", present,
            "" if present else f"missing section: {section}",
        ))


def _section_body(text: str, heading_keyword: str) -> str:
    """Return one Markdown section, stopping at the next peer/parent heading."""
    lines = text.splitlines()
    start = None
    level = 0
    for index, line in enumerate(lines):
        match = re.match(r"^(#{1,6})\s+", line)
        if match and heading_keyword.lower() in line.lower():
            start = index + 1
            level = len(match.group(1))
            break
    if start is None:
        return ""
    end = len(lines)
    for index in range(start, len(lines)):
        match = re.match(r"^(#{1,6})\s+", lines[index])
        if match and len(match.group(1)) <= level:
            end = index
            break
    return "\n".join(lines[start:end])


def _duplicated_ids(section_body: str) -> list[str]:
    """Requirement IDs traced more than once inside one section body."""
    ids = [rid.upper() for rid in _SUPER_TRACE_RE.findall(section_body)]
    return [rid for rid in set(ids) if ids.count(rid) > 1]


def verify_super_analysis(session, doc_path: str) -> dict[str, Any]:
    """Verify S.U.P.E.R structure and exact spec-requirement traceability."""
    checks: list[dict[str, Any]] = []
    ok, text = _read_text_file(doc_path)
    checks.append(_check("doc_readable", ok, "" if ok else f"cannot read {doc_path}"))
    if not ok:
        return _result(checks)

    source_line = f"> Source spec: {getattr(session, 'spec_path', '')}"
    source_ok = source_line in text
    checks.append(_check(
        "source_spec_matches", source_ok,
        "" if source_ok else "missing or tampered Source spec metadata",
    ))
    _required_sections(checks, text, _SUPER_SECTIONS)
    placeholder_free = _MOCK_PLACEHOLDER not in text
    checks.append(_check(
        "not_placeholder", placeholder_free,
        "" if placeholder_free else "generic placeholder is not a S.U.P.E.R analysis",
    ))

    _spec_content, expected, _scenarios = _verification_spec(session)
    traced = [rid.upper() for rid in _SUPER_TRACE_RE.findall(text)]
    expected_set = set(expected)
    traced_set = set(traced)
    missing = sorted(expected_set - traced_set)
    unknown = sorted(traced_set - expected_set)
    # The output contract asks for one bullet per spec requirement under
    # Understanding, while Priority legitimately groups the same requirement
    # IDs into P0/P1/P2.  Duplicates are therefore judged per section: only a
    # requirement listed twice inside the same section is a duplicated row.
    duplicates = sorted({
        rid
        for section in _SUPER_SECTIONS
        for rid in _duplicated_ids(_section_body(text, section))
    })
    checks.append(_check(
        "all_requirements_traced", not missing,
        "" if not missing else f"untraced requirements: {missing}",
    ))
    checks.append(_check(
        "no_unknown_requirements", not unknown,
        "" if not unknown else f"invented requirements: {unknown}",
    ))
    checks.append(_check(
        "trace_rows_unique", not duplicates,
        "" if not duplicates else f"duplicate requirement traces: {duplicates}",
    ))
    return _result(
        checks,
        requirement_ids=sorted(expected_set),
        traced_requirement_ids=sorted(traced_set),
    )


def verify_prd(session, doc_path: str) -> dict[str, Any]:
    """Verify PRD structure, spec/SHALL coverage and truncation freedom."""
    from yuleosh.pipeline.step_handlers.analysis import (
        _check_prd_section_coverage,
        _detect_prd_truncation,
    )
    from yuleosh.pipeline.step_handlers.review_prd import (
        _check_shall_coverage,
        _extract_prd_requirements,
        _extract_shalls,
    )

    checks: list[dict[str, Any]] = []
    ok, text = _read_text_file(doc_path)
    checks.append(_check("doc_readable", ok, "" if ok else f"cannot read {doc_path}"))
    if not ok:
        return _result(checks)

    source_line = f"> Generated from spec: {getattr(session, 'spec_path', '')}"
    source_ok = source_line in text
    checks.append(_check(
        "source_spec_matches", source_ok,
        "" if source_ok else "missing or tampered Generated from spec metadata",
    ))
    _required_sections(checks, text, (
        "Product Overview", "Goals & Success Metrics", "User Stories",
        "Functional Requirements", "Non-Functional Requirements",
        "Acceptance Criteria", "Out of Scope",
    ))
    placeholder_free = _MOCK_PLACEHOLDER not in text
    checks.append(_check(
        "not_placeholder", placeholder_free,
        "" if placeholder_free else "generic placeholder is not a PRD",
    ))

    spec_content, requirement_ids, scenarios = _verification_spec(session)
    missing_sections = _check_prd_section_coverage(spec_content, text)
    checks.append(_check(
        "all_spec_sections_covered", not missing_sections,
        "" if not missing_sections else f"missing spec sections: {missing_sections}",
    ))
    truncations = _detect_prd_truncation(text, len(scenarios))
    checks.append(_check(
        "not_truncated", not truncations,
        "" if not truncations else "; ".join(truncations),
    ))

    functional_text = _section_body(text, "Functional Requirements")
    prd_requirements = _extract_prd_requirements(functional_text)
    checks.append(_check(
        "has_functional_requirements", bool(prd_requirements),
        "" if prd_requirements else "no PRD requirement entries",
    ))
    expected = set(requirement_ids)
    unknown_sections = sorted({
        str(item.get("section", "")).upper()
        for item in prd_requirements
        if item.get("section") and str(item.get("section", "")).upper() not in expected
    })
    checks.append(_check(
        "no_unknown_spec_sections", not unknown_sections,
        "" if not unknown_sections else f"invented spec sections: {unknown_sections}",
    ))

    findings = _check_shall_coverage(_extract_shalls(spec_content), prd_requirements)
    uncovered = [
        item["shall"].get("statement", "")
        for item in findings
        if not item.get("is_meta") and not item.get("covered")
    ]
    checks.append(_check(
        "all_shalls_covered", not uncovered,
        "" if not uncovered else f"uncovered SHALL/SHOULD statements: {uncovered}",
    ))
    return _result(
        checks,
        requirement_ids=sorted(expected),
        prd_requirement_count=len(prd_requirements),
        uncovered_shalls=uncovered,
        truncation_signals=truncations,
    )


def _project_baseline_is_autosar(session) -> bool:
    """工程模板是否本身就是 AUTOSAR/BCM 基线（2027-01-02）。

    判据（任一成立即视为基线）：``src/bsw`` 下有 BSW 头；``yuleosh.yaml``
    文本提到 autosar/bcm。用于让 scope-drift 检查区分"模板自带"与"过度设计"。
    """
    project_dir = getattr(session, "project_dir", None)
    if not project_dir:
        return False
    root = Path(project_dir)
    bsw = root / "src" / "bsw"
    if bsw.is_dir() and any(bsw.glob("*.h")):
        return True
    for name in ("yuleosh.yaml", "yuleosh.yml"):
        cfg = root / name
        if not cfg.is_file():
            continue
        try:
            text = cfg.read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:  # pragma: no cover - defensive
            continue
        if "autosar" in text or "bcm" in text:
            return True
    return False


def verify_architecture(session, doc_path: str) -> dict[str, Any]:
    """Verify architecture sections, requirement topology and scope drift."""
    from yuleosh.pipeline.step_handlers.review_arch import _deterministic_drift_findings
    from yuleosh.spec.ssot import (
        DESIGN_UNIT_ID_RE,
        build_normalized_model,
        validate_topology,
    )

    checks: list[dict[str, Any]] = []
    ok, text = _read_text_file(doc_path)
    checks.append(_check("doc_readable", ok, "" if ok else f"cannot read {doc_path}"))
    if not ok:
        return _result(checks)

    _required_sections(checks, text, ARCH_REQUIRED_SECTIONS)
    placeholder_free = _MOCK_PLACEHOLDER not in text
    checks.append(_check(
        "not_placeholder", placeholder_free,
        "" if placeholder_free else "generic placeholder is not an architecture",
    ))

    spec_content, requirement_ids, _scenarios = _verification_spec(session)
    columns, rows = _parse_table_under(text, "design units")
    required_columns = {"des_id", "module", "satisfies", "interfaces"}
    columns_ok = required_columns.issubset(columns)
    checks.append(_check(
        "design_units_table_columns", columns_ok,
        "" if columns_ok else f"expected columns {sorted(required_columns)}, got {columns}",
    ))

    des_ids = [(row.get("des_id") or "").strip() for row in rows]
    des_ids = [des_id for des_id in des_ids if des_id]
    invalid_rows = []
    covered: set[str] = set()
    for row in rows:
        des_id = (row.get("des_id") or "").strip()
        module = (row.get("module") or "").strip()
        satisfies = (row.get("satisfies") or "").strip()
        if not des_id and not module and not satisfies:
            continue
        if not DESIGN_UNIT_ID_RE.fullmatch(des_id) or not module or not satisfies:
            invalid_rows.append(des_id or "<missing DES-ID>")
        covered.update(rid.upper() for rid in _DESIGN_REQ_RE.findall(satisfies))
    checks.append(_check(
        "design_rows_complete", not invalid_rows,
        "" if not invalid_rows else f"invalid design rows: {invalid_rows}",
    ))
    duplicates = sorted({des_id for des_id in set(des_ids) if des_ids.count(des_id) > 1})
    checks.append(_check(
        "design_units_unique", not duplicates,
        "" if not duplicates else f"duplicate design units: {duplicates}",
    ))

    expected = set(requirement_ids)
    if expected:
        checks.append(_check(
            "design_units_present", bool(des_ids),
            "" if des_ids else "requirements exist but no design units are declared",
        ))
    missing = sorted(expected - covered)
    unknown = sorted(covered - expected)
    checks.append(_check(
        "all_requirements_covered", not missing,
        "" if not missing else f"uncovered requirements: {missing}",
    ))
    checks.append(_check(
        "no_unknown_requirements", not unknown,
        "" if not unknown else f"dangling/invented requirements: {unknown}",
    ))

    topology_issues = validate_topology(
        build_normalized_model(spec_content, text, expected)
    )
    checks.append(_check(
        "ssot_topology", not topology_issues,
        "" if not topology_issues else "; ".join(issue.message for issue in topology_issues),
    ))
    drift = _deterministic_drift_findings(
        spec_content, text, baseline_autosar=_project_baseline_is_autosar(session)
    )
    checks.append(_check(
        "no_scope_drift", not drift,
        "" if not drift else "; ".join(item["message"] for item in drift),
    ))
    _contract_consistency_checks(checks, spec_content, rows)
    return _result(
        checks,
        requirement_ids=sorted(expected),
        design_unit_count=len(des_ids),
        covered_requirement_ids=sorted(covered),
    )


def _contract_consistency_checks(
    checks: list[dict[str, Any]], spec_content: str, rows: list[dict[str, str]]
) -> None:
    """架构与 spec 接口契约的一致性（spec 未声明契约时整组跳过）。

    2027-01-02 Phase 2：过去架构可以给模块/头文件随便命名（Module 列写
    ``Seat``、Interfaces 列写 ``ScmSeat.h``），真正落盘的头文件却由 spec 契约
    确定性渲染 —— 两份命名各说各话，直到 codegen 链接阶段才炸。这里把
    「架构声明的模块与头文件必须来自 spec 契约」变成确定性检查。

    只在 spec 声明了带原型的 ``### <Module>.h`` 时生效：纯 SWE 工程、没有
    接口契约的 spec 不会被凭空判红。
    """
    from yuleosh.pipeline.spec_contract import parse_interfaces, parse_ownership

    interfaces = parse_interfaces(spec_content)
    if not interfaces:
        return

    declared_modules = {iface.module for iface in interfaces}
    row_modules = {(row.get("module") or "").strip() for row in rows}
    row_modules = {m for m in row_modules if m}

    unknown = sorted(row_modules - declared_modules)
    checks.append(_check(
        "design_modules_match_contracts", not unknown,
        "" if not unknown else (
            f"design units use modules absent from the spec contract: {unknown} "
            f"(declared: {sorted(declared_modules)})"
        ),
    ))

    flat_interfaces = " ".join((row.get("interfaces") or "") for row in rows)
    unreferenced = sorted(
        iface.module for iface in interfaces
        if not re.search(rf"\b{re.escape(iface.module)}\b", flat_interfaces)
    )
    checks.append(_check(
        "contract_headers_referenced", not unreferenced,
        "" if not unreferenced else (
            f"contract headers never referenced by any design unit: {unreferenced}"
        ),
    ))

    states = parse_ownership(spec_content)
    if states:
        missing_owners = sorted(
            {state.owner for state in states} - declared_modules
        )
        undeclared = sorted({state.owner for state in states} - row_modules)
        problems = []
        if missing_owners:
            problems.append(f"owners absent from the spec contract: {missing_owners}")
        if undeclared:
            problems.append(f"owners without a design unit: {undeclared}")
        checks.append(_check(
            "owned_states_owner_declared", not problems,
            "" if not problems else "; ".join(problems),
        ))


_PRD_ARCH_VERIFIERS = {
    "super-analysis": verify_super_analysis,
    "prd": verify_prd,
    "architecture": verify_architecture,
}


# ---------------------------------------------------------------------------
# Final-report execution facts
# ---------------------------------------------------------------------------

def build_execution_facts(session) -> dict[str, Any]:
    """Stable pre-report execution facts.

    Deliberately excludes the ``final-report`` step and its own artifact so the
    report cannot self-reference its own (not-yet-produced) verification result.
    """
    steps: list[dict[str, Any]] = []
    for step in getattr(session, "steps", []) or []:
        if step.get("name") == "final-report":
            continue
        steps.append({
            "name": step.get("name"),
            "status": step.get("status"),
            "agent": step.get("agent"),
        })

    from yuleosh.pipeline.activity_results import (
        aggregate_activity_gate_status, build_activity_results,
    )
    results = build_activity_results(
        session.steps,
        getattr(session, "verification_independence", {}),
        getattr(session, "artifacts", {}),
        diff_skip_decisions=getattr(session, "diff_skip_decisions", []),
        run_plan=getattr(session, "run_plan", None),
    )
    gate_statuses = aggregate_activity_gate_status(results)

    artifacts: dict[str, Any] = {}
    for key, artifact_path in (getattr(session, "artifacts", {}) or {}).items():
        if key == "final-report":
            continue
        artifacts[key] = _artifact_fact(artifact_path)

    run_plan = getattr(session, "run_plan", None)
    run_plan_summary = None
    if isinstance(run_plan, dict):
        run_plan_summary = run_plan.get("summary")
    elif hasattr(run_plan, "get"):
        try:
            run_plan_summary = run_plan.get("summary")
        except Exception:
            run_plan_summary = None

    return {
        "session": {
            "name": getattr(session, "name", ""),
            "status": getattr(session, "status", ""),
        },
        "steps": steps,
        "status_counts": dict(Counter(s["status"] for s in steps)),
        "gate_statuses": gate_statuses,
        "artifacts": artifacts,
        "errors": list(getattr(session, "errors", []) or []),
        "run_plan_summary": run_plan_summary,
    }


def attach_execution_facts(session, report_path: str) -> str:
    """Write ``final-report-facts.json`` next to the report and append an
    ``## Execution Facts`` section to the report. Returns the facts path."""
    facts = build_execution_facts(session)
    facts_path = Path(report_path).with_name("final-report-facts.json")
    facts_path.write_text(
        json.dumps(facts, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    report = Path(report_path)
    text = report.read_text(encoding="utf-8") if report.exists() else ""
    if "## Execution Facts" not in text:
        report.write_text(
            text + f"\n\n## Execution Facts\n\nFacts file: `{facts_path.name}`\n",
            encoding="utf-8",
        )
    return str(facts_path)


def _narrative_claims_pass(text: str) -> bool:
    if any(p.search(text) for p in _PASS_NARRATIVE_PATTERNS):
        return True
    return any(zh in text for zh in _PASS_NARRATIVE_ZH)


def verify_final_report(session, report_path: str) -> dict[str, Any]:
    """Recompute actual facts and verify the report is truthful and evidence is
    intact. Fail-closed: any mismatch fails the step."""
    checks: list[dict[str, Any]] = []

    actual = build_execution_facts(session)

    # 1. Reported facts file exists and matches actual facts exactly.
    facts_path = Path(report_path).with_name("final-report-facts.json")
    reported: dict[str, Any] | None = None
    if facts_path.is_file():
        try:
            reported = json.loads(facts_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            reported = None
    facts_match = reported is not None and reported == actual
    checks.append(_check(
        "execution_facts_match", facts_match,
        "" if facts_match else "reported execution facts do not equal actual facts",
    ))

    # 2. Report must reference the facts section.
    report_text = ""
    report_readable = False
    try:
        report_text = Path(report_path).read_text(encoding="utf-8")
        report_readable = True
    except OSError:
        report_readable = False
    checks.append(_check(
        "report_readable", report_readable,
        "" if report_readable else f"cannot read report {report_path}",
    ))
    has_section = "## Execution Facts" in report_text
    checks.append(_check(
        "report_has_execution_facts", has_section,
        "" if has_section else "report missing ## Execution Facts section",
    ))

    # 3. Every pre-report artifact must exist, be non-empty, and hash cleanly.
    broken_artifacts = [
        key for key, fact in actual["artifacts"].items()
        if not fact["exists"] or fact["size"] <= 0 or not fact["sha256"]
    ]
    checks.append(_check(
        "pre_report_artifacts_present", not broken_artifacts,
        "" if not broken_artifacts
        else f"missing/empty/non-hashable artifacts: {broken_artifacts}",
    ))

    # 4. Audit hash chain must verify (no tampering / reordering / deletion).
    chain_valid = True
    chain_detail = ""
    try:
        from yuleosh.audit.model import AuditLog
        audit_root = os.environ.get("YULEOSH_AUDIT_ROOT")
        result = AuditLog(data_root=audit_root).verify()
        chain_valid = bool(result.get("valid"))
        if not chain_valid:
            chain_detail = result.get("reason") or "audit hash chain broken"
    except Exception as exc:  # noqa: BLE001 — fail-closed on infra errors
        chain_valid = False
        chain_detail = f"audit verify error: {exc}"
    checks.append(_check(
        "audit_hash_chain", chain_valid,
        "" if chain_valid else chain_detail,
    ))

    # 5. Narrative must not contradict the facts.
    facts_are_green = (
        actual["session"]["status"] != "failed"
        and not any(s["status"] == "failed" for s in actual["steps"])
        and not any(v == "failed" for v in actual["gate_statuses"].values())
        and not actual["errors"]
    )
    narrative_ok = facts_are_green or not _narrative_claims_pass(report_text)
    checks.append(_check(
        "narrative_consistent_with_facts", narrative_ok,
        "" if narrative_ok else "report claims pass while facts are not green",
    ))

    passed = all(c["passed"] for c in checks)
    return {
        "status": "passed" if passed else "failed",
        "checks": checks,
        "facts_match": facts_match,
        "artifacts_checked": list(actual["artifacts"].keys()),
    }


def _failure_reason(result: dict[str, Any]) -> str:
    failed = [c for c in result.get("checks", []) if not c.get("passed")]
    details = [c.get("detail") or c.get("name") for c in failed]
    text = "; ".join(d for d in details if d)
    return (text[:500] or "verification failed")


def _skipped_artifact_reason(output_path: str) -> str | None:
    """Return the declared skip reason for a JSON skip artifact, if any."""
    path = Path(output_path)
    if path.suffix.lower() != ".json" or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("status") != "skipped":
        return None
    return str(payload.get("reason") or "step skipped")


def run_internal_verification(session, step_key: str, output_path: str) -> str | None:
    """Run the deterministic checker for a generation step that has an internal
    verifier sub-activity.

    Writes ``<step>-verification.json``, records the child ledger keyed by
    ``<step>.verify`` (activity_id, not step_key), records an audit verdict, and
    raises :class:`PipelineStepError` on failure so the step cannot go green.

    Returns the evidence path on success, or ``None`` for steps without an
    internal verifier.
    """
    from yuleosh.pipeline.process_coverage import _INTERNAL_VERIFIERS
    if step_key not in _INTERNAL_VERIFIERS.values():
        return None
    activity_id = f"{step_key}.verify"

    skipped_reason = _skipped_artifact_reason(output_path)
    if skipped_reason is not None:
        result = {
            "status": "skipped",
            "checks": [],
            "reason": skipped_reason,
        }
        checker_version = (
            "p1-v1" if step_key in {"test-planning", "final-report"} else "p2-v1"
        )
    elif step_key == "test-planning":
        requirements: list[str] = []
        try:
            from yuleosh.pipeline.stages import _parse_spec
            parsed = _parse_spec(getattr(session, "spec_path", ""))
            requirements = [
                r.get("name") for r in parsed.get("requirements", [])
                if r.get("name")
            ]
        except Exception:  # noqa: BLE001 — fail-closed: empty reqs still checked
            requirements = []
        result = verify_test_plan(output_path, requirements)
        checker_version = "p1-v1"
    elif step_key == "final-report":
        result = verify_final_report(session, output_path)
        checker_version = "p1-v1"
    elif step_key in _SYS_VERIFIERS:
        result = _SYS_VERIFIERS[step_key](session, output_path)
        checker_version = "p2-v1"
    elif step_key in _PRD_ARCH_VERIFIERS:
        result = _PRD_ARCH_VERIFIERS[step_key](session, output_path)
        checker_version = "p2-v1"
    else:  # pragma: no cover - guarded above
        return None

    evidence_path = Path(output_path).with_name(f"{step_key}-verification.json")
    # LLM 调用溯源（provenance）：把该步骤的调用数 / determinism / 产物绑定
    # 写入验证证据，审计员可据此把「验证结论」与「生成输入」对齐。只写证据，
    # 不改判定（严格档的强制对账在 orchestrator 收尾处）。
    try:
        from yuleosh.pipeline import llm_provenance as _prov

        summary = _prov.step_summary(session, step_key)
        if summary.get("calls"):
            result["llm_provenance"] = summary
    except Exception:  # noqa: BLE001 — 证据附加不得影响验证判定
        pass
    evidence_path.write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    passed = result.get("status") == "passed"
    skipped = result.get("status") == "skipped"
    step_status = "completed" if passed else "skipped" if skipped else "failed"
    reason = (
        str(result.get("reason") or "step skipped") if skipped
        else None if passed else _failure_reason(result)
    )

    try:
        input_digest = "sha256:" + _sha256_file(output_path)
    except OSError:
        input_digest = None

    from yuleosh.pipeline.verification_independence import record
    record(
        session,
        activity_id,
        step_status=step_status,
        artifact_path=str(evidence_path),
        reason=reason,
        verifier=f"{activity_id}-checker",
        checker_version=checker_version,
        input_digest=input_digest,
    )

    try:
        from yuleosh.pipeline.step_handlers import record_step_verdict
        record_step_verdict(
            session, activity_id,
            "pass" if passed else "skipped" if skipped else "fail",
            [str(evidence_path)],
        )
    except Exception:  # noqa: BLE001 - audit recording is non-fatal
        pass

    if not passed and not skipped:
        raise PipelineStepError(f"internal verification failed: {activity_id}")
    return str(evidence_path)
