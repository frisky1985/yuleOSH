#!/usr/bin/env python3

# @req RS-005  @req SWR-001.2
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
Traceability matrix generator.

Generates Requirement ↔ Code ↔ Test ↔ Review bidirectional
traceability reports (LRM / LRT) for ASPICE CL2 compliance.

Sources:
  1. Spec SHALL statements (from docs/spec.md or specs/*.md)
  2. Review artifacts (.yuleosh/sessions/*/code-review.json)
  3. Test reports (.yuleosh/sessions/*/*test*.json)
  4. CI results (.osh/ci/layer1-*.json)
"""

import ast
import hashlib
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

log = logging.getLogger("yuleosh.alm.traceability")

# Persisted evidence ledger. ``.osh/`` is git-ignored (runtime workspace) and is
# recreated empty whenever the workspace snapshot is restored, which used to
# erase real test/CI records. ``docs/evidence/`` is version-controlled, so
# audit evidence survives and stays traceable.
PERSISTED_EVIDENCE_DIR = "docs/evidence"

# Source file extensions to scan for requirement annotations and code
_SOURCE_EXTENSIONS = (".py", ".c", ".h", ".cpp", ".hpp", ".js", ".ts", ".jsx", ".tsx")

# 依赖目录、构建产物与虚拟环境不参与注解扫描，否则会拖慢扫描并被第三方
# 代码中的注释污染追溯链。
_SKIP_SCAN_DIRS = frozenset({
    "node_modules", ".git", "__pycache__", "build", "dist", "release",
    ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache",
})

# Cap import-derived requirement → test links so coverage stays precise.
MAX_DERIVED_TESTS = 5

# Regex for @req annotation: matches @req RS-001, @req(RS-001), @req RS-001, RS-002
_REQ_ANNOTATION_RE = re.compile(
    r'@req\s*[\(\s]\s*([A-Z][A-Z0-9_\-\.]+(?:\s*,\s*[A-Z][A-Z0-9_\-\.]+)*)',
    re.IGNORECASE,
)

# Regex for @tests annotation: matches @tests src/init.py, @tests src/init.py:init()
# Captures: (file_path, optional_function_list)
_TEST_ANNOTATION_RE = re.compile(
    r'@tests\s+([\w./\\\-]+(?:\.[\w]+))'  # file path (e.g., src/init.py)
    r'(?:\s*:\s*([^\n\r]+))?',             # optional function list after colon (rest of line)
    re.IGNORECASE,
)


# ── Helpers ─────────────────────────────────────────────────────────────


def _is_table_separator(line: str) -> bool:
    """Check if a line is a markdown table separator.

    Accepts both ``|:---|---:|`` (with colons) and ``|---|---|`` (plain dashes) formats.
    """
    stripped = line.strip()
    if not stripped.startswith("|"):
        return False
    # Allowable chars: |, -, :, and optional spaces
    for c in stripped:
        if c not in "|:- ":
            return False
    # Must have at least 2 dashes somewhere
    stripped_dashes = stripped.replace("|", "").replace(":", "").replace(" ", "")
    return len(stripped_dashes) >= 2 and all(c == "-" for c in stripped_dashes)


def _is_shall_table_header(col_names: list[str]) -> bool:
    """Detect if a list of column names indicates a SHALL requirement table.

    A SHALL table has:
      - Column 1 containing "ID"
      - Column 2 containing "描述", "SHALL", "Description", or "Statement"
    """
    if len(col_names) < 2:
        return False
    id_found = col_names[0].upper() == "ID" or "ID" in col_names[0].upper()
    desc_found = (
        "描述" in col_names[1]
        or "需求" in col_names[1]
        or "REQUIREMENT" in col_names[1].upper()
        or "SHALL" in col_names[1].upper()
        or "DESCRIPTION" in col_names[1].upper()
        or "STATEMENT" in col_names[1].upper()
    )
    return id_found and desc_found


def scan_req_annotations(src_dir: Path) -> dict[str, list[str]]:
    """Scan source files for @req annotations linking code to requirements.

    Supports annotation syntax:
      - ``# @req RS-001`` (Python/shell line comment)
      - ``// @req RS-001`` (C/C++ line comment)
      - ``/* @req RS-001 */`` (C/C++ block comment)
      - ``@req(RS-001)`` (decorator style)
      - ``@req RS-001, RS-002`` (multiple IDs on one line)

    Returns dict mapping req_id (uppercased) to list of relative file paths.
    Annotation matches are authoritative — they take priority over keyword
    heuristics in generate_lrm().
    """
    if not src_dir.exists():
        return {}

    annotation_map: dict[str, list[str]] = {}

    for ext in _SOURCE_EXTENSIONS:
        for source_file in sorted(src_dir.rglob(f"*{ext}")):
            if not source_file.is_file():
                continue
            if any(part in _SKIP_SCAN_DIRS for part in source_file.relative_to(src_dir).parts):
                continue
            try:
                text = source_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            # For C/C++ files, strip block comments to avoid false positives
            # from commented-out code (but keep line comments)
            if ext in (".c", ".h", ".cpp", ".hpp"):
                # Strip /* ... */ block comments but preserve // line comments
                text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)

            # Find all @req annotations
            for match in _REQ_ANNOTATION_RE.finditer(text):
                id_group = match.group(1)
                # Split comma-separated IDs and normalize to uppercase
                for req_id in id_group.split(","):
                    req_id = req_id.strip().upper()
                    if req_id:
                        rel_path = str(source_file.relative_to(src_dir.parent))
                        if req_id not in annotation_map:
                            annotation_map[req_id] = []
                        if rel_path not in annotation_map[req_id]:
                            annotation_map[req_id].append(rel_path)

    return annotation_map


def scan_test_req_annotations(project_dir: str | Path) -> dict[str, list[str]]:
    """Scan ``tests/`` for ``@req`` annotations (requirement → test files).

    C projects declare requirement coverage as ``// @req Req-001`` next to the
    test case; ctest/Unity runs produce no per-test JSON report, so this
    annotation is the only machine-readable requirement → test evidence.
    Without it, statement-level SHALLs can never be marked test-covered and the
    TRACE gate reports a false red for fully annotated C projects.

    Returns dict mapping uppercased requirement ID → relative test file paths.
    """
    tests_dir = Path(project_dir) / "tests"
    if not tests_dir.is_dir():
        return {}
    return scan_req_annotations(tests_dir)


def scan_test_code_links(project_dir: Path) -> dict[str, dict]:
    """Scan test files for @tests annotations linking tests to source code.

    Supports annotation syntax:
      - ``@tests src/init.py`` (test file tests this source file)
      - ``@tests src/init.py:init()`` (test file tests this specific function)
      - ``@tests src/init.py:init, helper`` (multiple functions)

    Returns dict mapping test_file (relative path) to:
      {
        "source_file": str,       # source file being tested
        "functions": list[str],   # specific functions being tested (may be empty)
      }

    This enables direct test → code traceability, complementing the indirect
    link via requirement IDs.
    """
    if not project_dir.exists():
        return {}

    test_links: dict[str, dict] = {}
    tests_dir = project_dir / "tests"

    if not tests_dir.exists():
        return {}

    # Scan all test files: Python (test_*.py) + C/C++ (test_*.c / test_*.cpp)
    # C projects (e.g. AUTOSAR BSW) keep tests as .c files with @tests
    # annotations in // comments. (fix 2026-08-25: yuleASR 271 test files)
    # 2026-09-14: 扩展 glob 覆盖 system/qualification 测试命名, 与 G10
    # (test_qualification.py) 的发现模式对齐 —— 否则 templates 新建的
    # tests/system/scenario_test.c(.cpp) / e2e*.c / *_test*.c 永远不进
    # 可追溯性扫描, 需求→测试 关联无法建立。
    _test_globs = (
        "test_*.py", "test_*.c", "test_*.cpp",
        "scenario_test*.c", "scenario_test*.cpp",
        "e2e*.c", "e2e*.cpp",
        "*_test*.c", "*_test*.cpp",
    )
    test_files: list[Path] = []
    for _g in _test_globs:
        test_files.extend(sorted(tests_dir.rglob(_g)))
    # 去重 (scenario_test*.c 与 *_test*.c 可能重叠)
    test_files = sorted(set(test_files))
    for test_file in test_files:
        if not test_file.is_file():
            continue
        try:
            text = test_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        # Find all @tests annotations
        for match in _TEST_ANNOTATION_RE.finditer(text):
            source_path = match.group(1)
            functions_str = match.group(2)

            # Parse function list if present
            functions = []
            if functions_str:
                functions = [f.strip().rstrip("()") for f in functions_str.split(",")]
                functions = [f for f in functions if f]

            rel_test_path = str(test_file.relative_to(project_dir))
            # 2026-09-14 修复: 单测试文件可能含多个 @tests 注解 (每场景一个),
            # 旧逻辑用 `=` 覆盖, 仅保留最后一个, 导致 需求→测试 函数链断裂。
            # 现聚合: source_file 用 ';' 连接, functions 去重合并, 保持调用方
            # 期望的 {"source_file", "functions"} 结构。
            if rel_test_path not in test_links:
                test_links[rel_test_path] = {
                    "source_file": source_path,
                    "functions": list(functions),
                }
            else:
                entry = test_links[rel_test_path]
                if source_path not in entry["source_file"].split(";"):
                    entry["source_file"] = (
                        entry["source_file"] + ";" + source_path
                        if entry["source_file"]
                        else source_path
                    )
                for fn in functions:
                    if fn not in entry["functions"]:
                        entry["functions"].append(fn)

    return test_links


def _test_import_modules(text: str) -> set[str]:
    """Return Python module names imported by ``text`` (AST first, regex fallback)."""
    modules: set[str] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        tree = None

    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules.add(node.module)
                for alias in node.names:
                    modules.add(f"{node.module}.{alias.name}")
        return modules

    # Fallback for files the active Python cannot parse (e.g. newer syntax)
    for match in re.finditer(
            r"^\s*(?:from\s+([A-Za-z_][\w.]*)\s+import|import\s+([A-Za-z_][\w.]*))",
            text, re.MULTILINE):
        modules.add(match.group(1) or match.group(2))
    return modules


def scan_code_test_links(project_dir: str | Path) -> dict[str, list[str]]:
    """Map source files to pytest files that import them.

    Complements :func:`scan_test_code_links` (explicit ``@tests`` annotations).
    Many tests exercise a module without spelling out its requirement ID, which
    makes requirement → test coverage look lower than the real verification
    evidence. Import-based links are declared, auditable evidence: the test file
    names the production module it executes.

    Returns dict mapping relative source path (``src/yuleosh/x.py``) to a
    sorted list of relative test paths.
    """
    project = Path(project_dir)
    tests_dir = project / "tests"
    src_dir = project / "src"
    if not tests_dir.exists() or not src_dir.exists():
        return {}

    links: dict[str, list[str]] = {}
    for test_file in sorted(tests_dir.rglob("test_*.py")):
        if not test_file.is_file():
            continue
        try:
            text = test_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            rel_test = test_file.relative_to(project).as_posix()
        except ValueError:
            rel_test = str(test_file)

        for module in sorted(_test_import_modules(text)):
            parts = module.split(".")
            # Resolve the longest importable prefix to a real source file.
            for end in range(len(parts), 0, -1):
                candidate = "src/" + "/".join(parts[:end]) + ".py"
                if (project / candidate).is_file():
                    links.setdefault(candidate, []).append(rel_test)
                    break

    return {path: sorted(set(files)) for path, files in links.items()}


def scan_desktop_test_links(project_dir: str | Path) -> dict[str, list[str]]:
    """Map ``@req`` annotations in ``desktop/tests/*.test.js`` to requirements.

    Jest tests live outside ``tests/`` and are not Python modules, so the
    generic scanners never see them. Their annotations are declared evidence
    that a requirement is verified by the desktop suite.

    Returns dict mapping requirement ID (uppercased) to test file paths.
    """
    project = Path(project_dir)
    desktop_tests = project / "desktop" / "tests"
    if not desktop_tests.exists():
        return {}

    links: dict[str, list[str]] = {}
    for test_file in sorted(desktop_tests.rglob("*.test.js")):
        try:
            text = test_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = _rel_posix_safe(test_file, project)
        for match in _REQ_ANNOTATION_RE.finditer(text):
            for req_id in match.group(1).split(","):
                req_id = req_id.strip().upper()
                if not req_id:
                    continue
                bucket = links.setdefault(req_id, [])
                if rel not in bucket:
                    bucket.append(rel)
    return links


def _rel_posix_safe(path: Path, root: Path) -> str:
    """Return a POSIX relative path, falling back to the full path."""
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


# ── SHALL statement extraction ──────────────────────────────────────────


def _parse_req_trace_links(project_dir: str) -> list[dict]:
    """解析 docs/*requirements*.md 的 "测试追溯" 字段 → 需求→测试链接。

    格式 (requirements.md):
      ### REQ-SWR-001.1-01
      - **SWR-001.1-01**: SHALL statement...
      - 测试追溯: tests/unit/foo/test_x.c, tests/unit/foo/test_y.c

    Returns list of dicts (scan_test_reports 同构): {
      "file": 测试文件相对路径, "source": "requirements.md 追溯字段",
      "req_id": 需求 ID (嵌入 file 供 _find_tests_for_requirement 匹配)
    }
    """
    links: list[dict] = []
    proj = Path(project_dir)
    for doc in sorted(proj.glob("docs/*requirements*.md")):
        if not doc.is_file():
            continue
        text = doc.read_text(encoding="utf-8", errors="replace")
        # 按需求块切分 (### REQ-XXX 或 ### REQ-)
        blocks = re.split(r"^###\s+REQ-", text, flags=re.MULTILINE)[1:]
        for block in blocks:
            lines = block.splitlines()
            rid = ""
            # 块内找需求 ID (SWR-xxx.xx-xx 或 KL-SHALL-nn)
            for ln in lines[:6]:
                m = re.search(r"\*\*(SWR-\d+\.\d+-\d+)\*\*", ln)
                if m:
                    rid = m.group(1)
                    break
            if not rid:
                continue
            # 找测试追溯行
            for ln in lines:
                tm = re.search(r"测试追溯[:：]\s*(.+)", ln)
                if tm:
                    for tf in re.split(r"[;,，]", tm.group(1)):
                        tf = tf.strip()
                        if tf and tf.endswith((".c", ".py", ".cpp")):
                            links.append({
                                "file": tf,
                                "source": "requirements.md 追溯字段",
                                "req_id": rid,
                                "status": "traced",
                            })
    return links


def extract_shall_statements(spec_path: str, start_index: int = 0) -> list[dict]:
    """Extract SHALL statements from a specification file (markdown).

    Supports two formats:
      1. List format: ``- The system SHALL ...`` under a requirement heading.
      2. Table format: ``| ID | 描述 | ASIL | 端 |`` rows where ID contains "-SHALL".

    ``start_index`` continues auto-generated ``SHALL-{n}`` numbering across
    multiple spec files so IDs stay globally unique.

    Returns list of dicts with keys:
      - id:          Requirement ID (e.g. KL-SHALL-01) or auto-generated SHALL-{n}
      - req_id:      Spec-defined ID if available
      - statement:   The full SHALL text
      - line:        Line number in the spec file
      - section:     Section heading (if available)
    """
    spec_file = Path(spec_path)
    if not spec_file.exists():
        log.warning("Spec file not found: %s", spec_path)
        return []

    try:
        text = spec_file.read_text(encoding="utf-8")
    except OSError as e:
        log.error("Cannot read spec file: %s", e)
        return []

    lines = text.split("\n")
    shall_statements = []
    current_section = ""
    current_req_id: str | None = None
    in_given_when_then = False  # Skip GIVEN/WHEN/THEN scenario blocks

    # Pattern to match spec-defined IDs like **SWE-MISRA-S1**: or [REQ-MISRA-S1.1]
    spec_id_pattern = re.compile(r'(?:\*\*([\w][\w.\-]+)\*\*\s*:|\[([\w][\w.\-]+)\])')

    # Pattern to match requirement section headers
    section_req_id_pattern = re.compile(
        r'^#{1,6}\s+([A-Z][A-Z0-9]*(?:-[A-Z][A-Z0-9]*)?(?:-REQ)?-\d+(?:\.\d+)?)\b',
        re.IGNORECASE
    )

    # Broad SHALL keyword search — works for both English and Chinese text
    shall_keyword_pattern = re.compile(r'\bSHALL\b|\bshall\b|\bMUST\b|\bmust\b')

    # ── Markdown table parsing state ──
    in_shall_table = False     # currently parsing a SHALL requirement table
    table_sep_seen = False     # separator row seen after table header

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()

        # ── Exit table mode on any non-pipe line (blank or heading) ──
        if in_shall_table and not stripped.startswith("|"):
            in_shall_table = False
            table_sep_seen = False

        # Track section headings
        if stripped.startswith("#"):
            # Exit table mode on headings
            in_shall_table = False
            table_sep_seen = False

            current_section = stripped.lstrip("#").strip()
            # Check if this section header has a requirement ID
            section_match = section_req_id_pattern.match(stripped)
            if section_match:
                current_req_id = section_match.group(1).upper()

            # Track GIVEN/WHEN/THEN blocks — skip these
            in_given_when_then = stripped.startswith("#####")
            # Skip Reason headings — they contain explanatory text, not requirements
            if "reason" in stripped.lower() and not in_given_when_then:
                continue

            continue

        # ── Detect markdown table with SHALL requirements ──
        if stripped.startswith("|") and not in_shall_table:
            cols = [c.strip() for c in stripped.split("|")]
            col_names = [c for c in cols if c]  # Remove empty leading/trailing
            if _is_shall_table_header(col_names):
                in_shall_table = True
                table_sep_seen = False
                continue

        # ── Parse table separator row ──
        if in_shall_table and not table_sep_seen and _is_table_separator(stripped):
            table_sep_seen = True
            continue

        # ── Parse table rows (SHALL requirements in table format) ──
        if in_shall_table and table_sep_seen and stripped.startswith("|"):
            cols = [c.strip() for c in stripped.split("|")]
            # cols[0] is empty (before first |), cols[1] is ID, cols[2] is description
            if len(cols) >= 3:
                row_id = cols[1].strip()
                row_desc = cols[2].strip()

                # Capture rows with SHALL IDs (e.g. KL-SHALL-01, PE-SHALL-NOT-01)
                # or REQ-style IDs where description starts with SHALL
                is_shall_row = "-SHALL" in row_id
                if not is_shall_row and row_desc.upper().startswith("SHALL"):
                    is_shall_row = True

                if is_shall_row:
                    shall_statement = row_desc.strip()
                    shall_statements.append({
                        "id": row_id,       # Use the actual spec ID (e.g. KL-SHALL-01)
                        "req_id": row_id,
                        "statement": shall_statement,
                        "line": idx,
                        "section": current_section,
                        "explicit_id": True,
                    })
            continue

        # Declared upstream trace line, e.g. ``- **追溯**: SYS-REQ-003``.
        # Attach it to the most recent SHALL statement in the same block.
        if stripped.startswith("-") and shall_statements and not in_shall_table:
            trace_match = re.match(
                r"-\s*\*\*(?:追溯|上游|派生自|traces?\s+(?:to|from))\*\*\s*[:：]\s*(.+)",
                stripped, re.IGNORECASE,
            )
            if trace_match:
                ids = re.findall(
                    r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d+(?:\.\d+)?",
                    trace_match.group(1),
                )
                if ids:
                    shall_statements[-1].setdefault("upstream", []).extend(ids)
                continue

        # ── Legacy: bullet-point format SHALLs ──
        if shall_keyword_pattern.search(stripped):
            if in_given_when_then:
                continue
            if in_shall_table:
                continue

            # Only capture bullet-point format (`- `, `* `, `+ `)
            if not (stripped.startswith("- ") or stripped.startswith("* ")
                    or stripped.startswith("+ ")):
                continue

            statement = stripped.strip()
            # Trim leading list markers
            statement = re.sub(r"^[\s]*[-*+]\s+", "", statement)
            statement = re.sub(r"^\d+[.)]\s+", "", statement)

            # Parse spec-defined ID from **ID**: prefix or [REQ-xxx] marker
            req_id = None
            explicit_id = False
            spec_id_match = spec_id_pattern.match(statement)
            if spec_id_match:
                req_id = spec_id_match.group(1) or spec_id_match.group(2)
                explicit_id = True

            # If no inline req_id, use the section-level req_id
            if not req_id:
                req_id = current_req_id

            shall_statements.append({
                "id": f"SHALL-{start_index + len(shall_statements) + 1}",
                "req_id": req_id,
                "statement": statement,
                "line": idx,
                "section": current_section,
                "explicit_id": explicit_id,
            })

    log.info("Extracted %d SHALL statements from %s", len(shall_statements), spec_path)
    return shall_statements


def extract_shall_from_text(text: str) -> list[dict]:
    """Extract SHALL statements from raw text (no file I/O).

    Supports both list format and table format.
    """
    lines = text.split("\n")
    shall_statements = []
    current_section = ""

    shall_keyword_pattern = re.compile(r'\bSHALL\b|\bshall\b|\bMUST\b|\bmust\b')
    spec_id_pattern = re.compile(r'(?:\*\*([\w][\w.\-]+)\*\*\s*:|\[([\w][\w.\-]+)\])')

    # Table parsing state
    in_shall_table = False
    table_sep_seen = False

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()

        # Exit table mode
        if in_shall_table and not stripped.startswith("|"):
            in_shall_table = False
            table_sep_seen = False

        if stripped.startswith("#"):
            in_shall_table = False
            table_sep_seen = False
            current_section = stripped.lstrip("#").strip()
            continue

        # Detect table
        if stripped.startswith("|") and not in_shall_table:
            cols = [c.strip() for c in stripped.split("|")]
            col_names = [c for c in cols if c]
            if _is_shall_table_header(col_names):
                in_shall_table = True
                table_sep_seen = False
                continue

        # Parse table separator
        if in_shall_table and not table_sep_seen and _is_table_separator(stripped):
            table_sep_seen = True
            continue

        # Parse table rows
        if in_shall_table and table_sep_seen and stripped.startswith("|"):
            cols = [c.strip() for c in stripped.split("|")]
            if len(cols) >= 3:
                row_id = cols[1].strip()
                row_desc = cols[2].strip()
                # Capture rows with SHALL IDs or REQ-style IDs with SHALL in description
                is_shall_row = "-SHALL" in row_id
                if not is_shall_row and row_desc.upper().startswith("SHALL"):
                    is_shall_row = True
                if is_shall_row:
                    shall_statement = row_desc.strip()
                    shall_statements.append({
                        "id": row_id,
                        "req_id": row_id,
                        "statement": shall_statement,
                        "line": idx,
                        "section": current_section,
                    })
            continue

        # Legacy list format
        if shall_keyword_pattern.search(stripped):
            if in_shall_table:
                continue
            statement = stripped.strip()
            statement = re.sub(r"^[\s]*[-*+]\s+", "", statement)
            statement = re.sub(r"^\d+[.)]\s+", "", statement)

            req_id = None
            spec_id_match = spec_id_pattern.match(statement)
            if spec_id_match:
                req_id = spec_id_match.group(1) or spec_id_match.group(2)

            shall_statements.append({
                "id": f"SHALL-{len(shall_statements) + 1}",
                "req_id": req_id,
                "statement": statement,
                "line": idx,
                "section": current_section,
            })

    return shall_statements


# ── Review artifact scan ────────────────────────────────────────────────


def _evidence_subdirs(project_dir: str | Path, name: str) -> list[Path]:
    """Return existing evidence sub-directories, runtime roots first.

    ``name`` is relative to each evidence root, e.g. ``"sessions"`` or
    ``"ci"``. Persisted ``docs/evidence/`` is scanned last so runtime data keeps
    precedence while committed audit records remain discoverable.
    """
    project = Path(project_dir)
    roots = (
        project / ".osh",
        project / ".yuleosh",
        project / PERSISTED_EVIDENCE_DIR,
    )
    subdirs: list[Path] = []
    persisted_root = project / PERSISTED_EVIDENCE_DIR
    for root in roots:
        rel = name
        # ``docs/evidence`` is itself the evidence root, so "evidence/reviews"
        # must not become "docs/evidence/evidence/reviews".
        if root == persisted_root and name.startswith("evidence/"):
            rel = name.split("/", 1)[1]
        candidate = root / rel
        if candidate.exists():
            subdirs.append(candidate)
    return subdirs


def scan_review_artifacts(project_dir: str) -> list[dict]:
    """Scan runtime and persisted evidence roots for review artifacts.

    Looks at ``sessions/*/code-review.json`` plus ``evidence/reviews/*.json``
    under ``.osh/``, ``.yuleosh/`` and ``docs/evidence/``.

    Returns list of dicts with keys:
      - session: Session name
      - agent:   Agent that performed the review
      - reviewed_files: List of file paths reviewed
      - findings: List of finding descriptions
    """
    reviews: list[dict] = []
    seen: set[str] = set()

    def _add_review(path: Path, session_label: str) -> None:
        key = str(path.resolve())
        if key in seen:
            return
        seen.add(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            log.warning("Cannot parse %s: %s", path, e)
            return

        reviewed_files = []
        findings = []
        if isinstance(data, dict):
            reviewed_files = data.get("reviewed_files", data.get("files", []))
            if isinstance(reviewed_files, dict):
                reviewed_files = list(reviewed_files.keys())
            findings_text = data.get("findings", data.get("issues", []))
            if isinstance(findings_text, list):
                for f in findings_text:
                    if isinstance(f, dict):
                        findings.append(f.get("description", str(f)))
                    elif isinstance(f, str):
                        findings.append(f)

        reviews.append({
            "session": session_label,
            "agent": data.get("agent", "unknown") if isinstance(data, dict) else "unknown",
            "reviewed_files": reviewed_files,
            "requirements": data.get("requirements", []) if isinstance(data, dict) else [],
            "findings": findings,
            "path": str(path),
            "record": data if isinstance(data, dict) else {},
        })

    for reviews_dir in _evidence_subdirs(project_dir, "evidence/reviews"):
        for review_file in sorted(reviews_dir.glob("*.json")):
            _add_review(review_file, review_file.stem)

    for sessions_dir in _evidence_subdirs(project_dir, "sessions"):
        for session_dir in sorted(sessions_dir.iterdir()):
            if not session_dir.is_dir():
                continue
            review_file = session_dir / "code-review.json"
            if review_file.exists():
                _add_review(review_file, session_dir.name)

    log.info("Found %d review artifacts", len(reviews))
    return reviews


REVIEW_RECORD_INDEPENDENCE_KEYS = (
    "not_author_of_artifact",
    "not_contributor_to_change",
    "no_conflict_of_interest",
)
REVIEW_RECORD_VERDICTS = ("pass", "pass-with-findings", "fail")


def validate_review_records(project_dir: str | Path) -> list[dict]:
    """Validate independent review records against ASPICE GP1.2 conventions.

    Only records declaring ``artifact_type: independent-review`` or
    ``reviewer_independence: independent`` are validated; self reviews are
    legal evidence but cannot claim independent sign-off.

    Returns problem dicts compatible with ``evidence.chain`` (code/severity/message).
    """
    problems: list[dict] = []
    independent_seen = 0
    reviews = scan_review_artifacts(str(project_dir))

    for review in reviews:
        record = review.get("record") or {}
        if not record:
            continue
        label = str(review.get("session") or review.get("path") or "unknown")

        def _add(code: str, severity: str, message: str) -> None:
            problems.append({
                "code": code,
                "severity": severity,
                "message": f"{label}: {message}",
                "artifact": label,
            })

        if str(record.get("reviewer_independence")) == "independent":
            independent_seen += 1

        is_independent = (
            str(record.get("artifact_type")) == "independent-review"
            or str(record.get("reviewer_independence")) == "independent"
        )
        if not is_independent:
            continue

        reviewer = record.get("reviewer") or {}
        if not str(reviewer.get("name") or "").strip():
            _add("E-CHAIN-REVIEW-RECORD", "ERROR", "缺少 reviewer.name")
        if not str(reviewer.get("role") or "").strip():
            _add("E-CHAIN-REVIEW-RECORD", "ERROR", "缺少 reviewer.role")
        if str(record.get("reviewer_independence")) != "independent":
            _add(
                "E-CHAIN-REVIEW-RECORD", "ERROR",
                "artifact_type=independent-review 但 reviewer_independence 不是 independent",
            )

        declaration = record.get("independence_declaration") or {}
        missing = [
            key for key in REVIEW_RECORD_INDEPENDENCE_KEYS
            if declaration.get(key) is not True
        ]
        if missing:
            _add(
                "E-CHAIN-REVIEW-RECORD", "ERROR",
                f"独立性声明未全部确认: {', '.join(missing)}",
            )

        signoff = record.get("signoff") or {}
        if not str(signoff.get("reviewer_signature") or "").strip():
            _add("E-CHAIN-REVIEW-RECORD", "ERROR", "缺少 signoff.reviewer_signature")
        if not str(signoff.get("signed_at") or "").strip():
            _add("E-CHAIN-REVIEW-RECORD", "ERROR", "缺少 signoff.signed_at")

        verdict = str(record.get("verdict") or "").lower()
        if verdict not in REVIEW_RECORD_VERDICTS:
            _add(
                "E-CHAIN-REVIEW-RECORD", "ERROR",
                f"verdict 非法或缺失: {verdict or '<empty>'}",
            )

        findings = record.get("findings") or []
        open_findings = [
            f for f in findings
            if isinstance(f, dict) and str(f.get("status") or "").lower() == "open"
        ]
        if verdict == "pass" and open_findings:
            _add(
                "E-CHAIN-REVIEW-RECORD", "ERROR",
                f"verdict=pass 但仍有 {len(open_findings)} 条 open 缺陷",
            )

        if str(reviewer.get("type") or "").lower() == "ai":
            _add(
                "W-CHAIN-REVIEW-AI", "WARNING",
                "独立评审由 AI 代理执行，外部 ASPICE 审计前需人工会签",
            )

        if not review.get("requirements"):
            _add(
                "W-CHAIN-REVIEW-RECORD", "WARNING",
                "未声明 requirements，无法与需求建立 review 边",
            )
        if not review.get("reviewed_files"):
            _add(
                "W-CHAIN-REVIEW-RECORD", "WARNING",
                "未声明 reviewed_files，无法与工件建立关联",
            )

    reviews = scan_review_artifacts(str(project_dir))
    if reviews and independent_seen == 0:
        problems.append({
            "code": "W-CHAIN-REVIEW-INDEPENDENCE",
            "severity": "WARNING",
            "message": (
                f"{len(reviews)} 份评审记录均非独立评审；"
                "ASPICE GP1.2 独立签署要求尚未满足"
            ),
            "artifact": "reviews",
        })

    return problems


# ── Test report scan ────────────────────────────────────────────────────


def scan_test_reports(project_dir: str) -> list[dict]:
    """Scan .yuleosh/sessions/ for *test*.json reports.

    Returns list of dicts with keys:
      - session:  Session name
      - step:     Test step name
      - status:   Test status (passed/failed/skipped)
      - passed:   Number of passed tests
      - failed:   Number of failed tests
      - output:   Test output (truncated)
    """
    session_dirs = [
        d
        for sessions_dir in _evidence_subdirs(project_dir, "sessions")
        for d in sorted(sessions_dir.iterdir())
        if d.is_dir()
    ]
    if not session_dirs:
        log.info(
            "No sessions directory found (tried .osh, .yuleosh, %s)",
            PERSISTED_EVIDENCE_DIR,
        )
        return []

    reports = []
    seen_records: set[tuple[str, str]] = set()
    for session_dir in session_dirs:
        for test_file in session_dir.glob("*test*.json"):
            record_key = (session_dir.name, test_file.name)
            if record_key in seen_records:
                continue
            seen_records.add(record_key)
            try:
                data = json.loads(test_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as e:
                log.warning("Cannot parse %s: %s", test_file, e)
                continue

            if isinstance(data, dict):
                # 相对路径与 scan_test_code_links 的 key 对齐 (fix 2026-08-25:
                # 绝对路径永远无法匹配 test_code_links 相对路径 → tested_code 注入失效)
                try:
                    rel_file = str(test_file.relative_to(Path(project_dir)))
                except ValueError:
                    rel_file = str(test_file)
                reports.append({
                    "session": session_dir.name,
                    "step": data.get("step", test_file.stem),
                    "status": data.get("status", "unknown"),
                    "passed": data.get("passed", 0),
                    "failed": data.get("failed", 0),
                    "runner": data.get("test_runner", data.get("runner", "unknown")),
                    "file": rel_file,
                })

    log.info("Found %d test reports", len(reports))
    return reports


# ── CI result scan ──────────────────────────────────────────────────────


def scan_ci_results(project_dir: str) -> list[dict]:
    """Scan .osh/ci/ for layer result JSON files.

    Returns list of dicts with keys:
      - layer: CI layer name
      - status: Layer status
      - timestamp: Run timestamp
    """
    ci_dirs = _evidence_subdirs(project_dir, "ci")
    if not ci_dirs:
        log.info(
            "No CI results directory (tried .osh/ci, .yuleosh/ci, %s/ci)",
            PERSISTED_EVIDENCE_DIR,
        )
        return []

    results = []
    seen_layers: set[str] = set()
    for ci_dir in ci_dirs:
        for result_file in sorted(ci_dir.glob("layer*.json")):
            if result_file.stem in seen_layers:
                continue
            try:
                data = json.loads(result_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as e:
                log.warning("Cannot parse %s: %s", result_file, e)
                continue

            if isinstance(data, dict):
                seen_layers.add(result_file.stem)
                results.append({
                    "layer": data.get("layer", result_file.stem),
                    "status": data.get("status", "unknown"),
                    "timestamp": data.get("timestamp", ""),
                    "file": str(result_file),
                })

    log.info("Found %d CI results", len(results))
    return results


# ── LRM: Lateral Requirements Matrix ────────────────────────────────────


# ── SWR mapping table (requirement-traceability-matrix.md) ─────────────


#: Header detection for the SWR mapping table:
#: ``| SHALL ID | Spec Source | Test File | Test Function | Status |``
_SWR_MAPPING_HEADER_RE = re.compile(
    r"SHALL\s*ID.*(?:Test\s*File|测试|用例).*Status", re.IGNORECASE
)


#: SWR-style requirement IDs: SWR-001.1-01, SWR-002.1-01, SWR-003.2 ...
_SWR_ID_RE = re.compile(r"SWR-\d+(?:\.\d+)*(?:-\d+)?")


#: Requirement IDs that count as traceable requirement rows in any table.
_REQ_ROW_ID_RE = re.compile(
    r"(?:SWR-\d+(?:\.\d+)*(?:-\d+)?|REQ-\d+(?:-S\d+)?|"
    r"[A-Z][A-Z0-9]*-(?:REQ|SHALL)-\d+|SHALL-\d+)",
    re.IGNORECASE,
)


def load_swr_mapping_table(project_dir: str) -> list[dict]:
    """Read ``docs/requirement-traceability-matrix.md`` (SWR mapping table).

    The SWR mapping table is the authoritative requirement → test mapping
    produced for the project (SWR ID | Spec Source | Test File | Test
    Function | Status).  Rows with a ✅/PASS status become requirements
    marked as covered by the mapped test file.

    Returns list of dicts:
        - id:           SWR requirement ID (e.g. SWR-001.1-01)
        - req_id:       same as id
        - statement:    human-readable statement (``SWR-xxx test mapping``)
        - test_file:    mapped test file path
        - test_function: mapped test function name
        - status:       row status token (✅/PASS/...) or ""
        - has_test:     True when the row is a covered mapping
    """
    candidates = [
        Path(project_dir) / "docs" / "requirement-traceability-matrix.md",
        Path(project_dir) / "docs" / "traceability-matrix.md",
    ]
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            lines = cand.read_text(encoding="utf-8").splitlines()
        except OSError as e:
            log.warning("Cannot read mapping table %s: %s", cand, e)
            continue
        rows: list[dict] = []
        in_table = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("|") and _SWR_MAPPING_HEADER_RE.search(stripped):
                in_table = True
                continue
            if not in_table:
                continue
            if not stripped.startswith("|") or _is_table_separator(stripped):
                continue
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) < 3:
                continue
            row_id = cells[0]
            if not _SWR_ID_RE.fullmatch(row_id):
                continue
            test_file = cells[2] if len(cells) > 2 else ""
            test_function = cells[3] if len(cells) > 3 else ""
            status = cells[4] if len(cells) > 4 else ""
            covered = bool(re.search(r"✅|PASS", status)) or status.strip() in {"Implemented", "Covered"}
            rows.append({
                "id": row_id,
                "req_id": row_id,
                "statement": f"SWR requirement {row_id} (mapped to test)",
                "section": "SWR Mapping Table",
                "test_file": test_file,
                "test_function": test_function,
                "status": status,
                "has_test": covered,
            })
        if rows:
            log.info("Loaded %d SWR mapping rows from %s", len(rows), cand)
            return rows
    return []


def _final_requirement_id(req: dict) -> str:
    """Return the ID used in the authoritative matrix for a requirement row.

    Section-level IDs (e.g. ``RS-001`` shared by several bullets) are not
    unique, so they must not become node IDs. Only inline, per-requirement
    IDs (``explicit_id=True``) are stable enough to use as node IDs.
    """
    if req.get("explicit_id"):
        return str(req.get("req_id") or req.get("id") or "")
    return str(req.get("id") or req.get("req_id") or "")


def load_vmodel_trace_policy(project_dir: str) -> list[dict]:
    """Read ``docs/requirements/v-model-traceability.md`` declared policy.

    Table columns are matched by substring:
      - 下游章节 / downstream section prefix
      - 上游需求 / upstream requirement ID (comma-separated allowed)
      - 关系 / relation label

    The policy is an authored trace declaration, not an inference: every
    row explicitly says which upstream requirement a downstream section
    derives from. Rows are matched longest-prefix first.
    """
    path = Path(project_dir) / "docs" / "requirements" / "v-model-traceability.md"
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        log.warning("Cannot read V-model trace policy %s: %s", path, exc)
        return []

    def _cell(cells: list[str], keys: tuple[str, ...]) -> str:
        for idx, name in enumerate(header or []):
            if any(key in name or key in name.lower() for key in keys):
                if idx < len(cells):
                    return cells[idx].strip().strip("`* ")
        return ""

    rules: list[dict] = []
    header: list[str] | None = None
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if header is None:
            if any("下游" in c or "downstream" in c.lower() for c in cells) \
                    and any("上游" in c or "upstream" in c.lower() for c in cells):
                header = cells
            continue
        if _is_table_separator(stripped):
            continue
        downstream = _cell(cells, ("下游", "downstream"))
        upstream_raw = _cell(cells, ("上游", "upstream"))
        relation = _cell(cells, ("关系", "relation")) or "derive"
        if not downstream or not upstream_raw:
            continue
        upstream = [
            v.strip().strip("`* ")
            for v in re.split(r"[,，;；、]+", upstream_raw)
            if v.strip()
        ]
        if upstream:
            rules.append({
                "downstream": downstream,
                "upstream": upstream,
                "relation": relation,
            })
    rules.sort(key=lambda r: -len(r["downstream"]))
    if rules:
        log.info("Loaded %d V-model trace policy rules from %s", len(rules), path)
    return rules


def _resolve_policy_ids(raw_values: list[str], requirements: list[dict]) -> list[str]:
    """Resolve policy references to unique matrix node IDs.

    An exact requirement ID wins; otherwise a section prefix resolves to the
    first requirement in that section. References that resolve to nothing are
    dropped so the chain cannot invent dangling edges.
    """
    resolved: list[str] = []
    for raw in raw_values:
        value = raw.strip()
        if not value:
            continue
        exact = next(
            (r for r in requirements
             if value.upper() in {
                 str(r.get("req_id") or "").upper(),
                 str(r.get("id") or "").upper(),
             }),
            None,
        )
        target = _final_requirement_id(exact) if exact else ""
        if not target:
            section_match = next(
                (r for r in requirements
                 if str(r.get("section") or "").upper().startswith(value.upper())),
                None,
            )
            target = _final_requirement_id(section_match) if section_match else ""
        if target and target not in resolved:
            resolved.append(target)
    return resolved


def _apply_vmodel_trace_policy(requirements: list[dict], policy: list[dict]) -> None:
    """Attach declared upstream IDs to rows matching the policy."""
    for req in requirements:
        section = str(req.get("section") or "")
        for rule in policy:
            if not section.startswith(rule["downstream"]):
                continue
            upstream = _resolve_policy_ids(rule["upstream"], requirements)
            if upstream:
                existing = req.setdefault("upstream", [])
                for target in upstream:
                    if target not in existing:
                        existing.append(target)
                req["upstream_method"] = "declared_policy"
            break


def generate_lrm(project_dir: str, spec_path: Optional[str] = None) -> dict:
    """Generate LRM (Lateral Requirements Matrix).

    Maps each SHALL statement to:
      - Source files implementing it (Code)
      - Tests verifying it (Test)
      - Reviews covering it (Review)

    Scans ALL spec files under specs/ and docs/ for SHALL statements.

    Returns dict with 'requirements' list and summary stats.
    """
    # Collect all spec files: primary spec + all specs/*.md
    spec_files = []

    # Primary spec file (docs/spec.md or explicit path)
    if spec_path and Path(spec_path).exists():
        spec_files.append(str(spec_path))

    # Auto-discover docs/spec.md
    docs_spec = Path(project_dir) / "docs" / "spec.md"
    if str(docs_spec) not in spec_files and docs_spec.exists():
        spec_files.append(str(docs_spec))

    # Auto-discover docs/software-requirements.md (SWR-xxx SRS)
    docs_swr = Path(project_dir) / "docs" / "software-requirements.md"
    if str(docs_swr) not in spec_files and docs_swr.exists():
        spec_files.append(str(docs_swr))

    # Controlled requirement baselines (SYS.1 / SYS.3 / SWE.2 / SWE.3)
    requirements_dir = Path(project_dir) / "docs" / "requirements"
    if requirements_dir.exists():
        for rf in sorted(requirements_dir.glob("*.md")):
            if rf.name == "v-model-traceability.md":
                continue
            s = str(rf)
            if s not in spec_files:
                spec_files.append(s)

    # Auto-discover ALL specs/*.md files
    specs_dir = Path(project_dir) / "specs"
    if specs_dir.exists():
        for sf in sorted(specs_dir.glob("*.md")):
            s = str(sf)
            if s not in spec_files:
                spec_files.append(s)

    if not spec_files:
        log.warning("No spec files found for LRM generation")
        return {"requirements": [], "summary": {"total": 0, "no_code": 0, "no_test": 0}}

    # Extract requirements from ALL spec files.  Auto-generated SHALL IDs
    # continue across files so two spec files cannot both produce SHALL-1.
    shalls = []
    next_index = 0
    for sf in spec_files:
        sf_shalls = extract_shall_statements(sf, start_index=next_index)
        next_index += len(sf_shalls)
        for shall in sf_shalls:
            try:
                shall["source_file"] = os.path.relpath(sf, project_dir)
            except (ValueError, OSError):
                shall["source_file"] = sf
        log.info("Extracted %d SHALLs from %s", len(sf_shalls), sf)
        shalls.extend(sf_shalls)
    reviews = scan_review_artifacts(project_dir)
    test_reports = scan_test_reports(project_dir)

    # 补充: 解析 requirements.md 的 "测试追溯" 字段 (SWR 需求 → 测试文件权威映射)
    # 部分项目在 requirements.md 维护追溯字段但 software-requirements.md 没有;
    # LRM 若不消费会导致需求→测试覆盖率虚低。 (fix 2026-08-25: yuleASR 18 需求)
    try:
        _req_trace = _parse_req_trace_links(project_dir)
        if _req_trace:
            _before = len(test_reports)
            test_reports = list(test_reports) + _req_trace
            log.info("Parsed %d requirement→test links from docs/*requirements*.md (%d → %d)",
                     len(_req_trace), _before, len(test_reports))
    except Exception as _e:  # noqa: BLE001 — best-effort enrichment
        log.warning("req-trace enrichment failed: %s", _e)

    # Build code → requirement mapping by scanning src/ for comments
    src_dir = Path(project_dir) / "src"

    # Scan for @req annotations (authoritative, language-agnostic)
    annotation_map = scan_req_annotations(src_dir)

    # Desktop (Electron) sources are part of the delivered product but live
    # outside src/. Scan annotations there too so desktop evidence is traceable
    # without relying on keyword inference.
    desktop_dir = Path(project_dir) / "desktop"
    if desktop_dir.exists():
        desktop_annotations = scan_req_annotations(desktop_dir)
        node_modules = "node_modules"
        for req_id, paths in desktop_annotations.items():
            # Test files annotate coverage, not implementation; they are linked
            # through scan_desktop_test_links() instead of as code artifacts.
            cleaned = [
                p for p in paths
                if node_modules not in Path(p).parts and "tests" not in Path(p).parts
            ]
            if not cleaned:
                continue
            existing = annotation_map.setdefault(req_id, [])
            annotation_map[req_id] = list(dict.fromkeys(cleaned + existing))

    # Scan for @tests annotations (test → code direct links)
    test_code_links = scan_test_code_links(Path(project_dir))
    # 测试侧 @req 注解: C/ctest 工程没有逐用例报告, 这是唯一的需求→测试证据
    test_req_annotations = scan_test_req_annotations(project_dir)
    # Import-level links: test file → production module it exercises
    code_test_links = scan_code_test_links(project_dir)
    desktop_test_links = scan_desktop_test_links(project_dir)

    # Scan for SHALL-N / REQ-ID comments
    code_map = _scan_comments_for_requirements(src_dir, shalls)

    # Merge annotation hits into code_map with annotation paths first
    for req_id, paths in annotation_map.items():
        existing = code_map.get(req_id, [])
        code_map[req_id] = list(dict.fromkeys(paths + existing))

    requirements = []
    for shall in shalls:
        req_id = shall["id"]
        spec_req_id = shall.get("req_id") or req_id  # Use spec-defined req_id when available

        # Find code that references this requirement
        matching_code = code_map.get(req_id, [])
        if not matching_code:
            # Authoritative annotations may use the spec-level ID (REQ-xxx)
            matching_code = annotation_map.get(spec_req_id, [])
        if not matching_code:
            # Fallback: search by keyword
            keywords = _extract_keywords(shall["statement"])
            matching_code = _find_code_by_keywords(src_dir, keywords)
            # Also try spec_req_id for code matching
            if spec_req_id != req_id and not matching_code:
                matching_code = _find_code_by_keywords_for_id(src_dir, spec_req_id)

        # Find tests that reference this requirement (use spec_req_id for better matches)
        matching_tests = _find_tests_for_requirement(
            test_reports, spec_req_id, shall["statement"], project_dir=str(project_dir)
        )

        # 测试文件里的 @req 注解是声明式证据: C/ctest 工程跑完不产出逐用例
        # 报告, 只有注解能把语句级 SHALL 关联到真正覆盖它的测试文件。
        if not matching_tests:
            for lookup_id in dict.fromkeys([spec_req_id, req_id]):
                annotated = test_req_annotations.get(str(lookup_id).upper(), [])
                if annotated:
                    matching_tests = [
                        {"file": test_file, "status": "linked",
                         "source": "test-req-annotation"}
                        for test_file in annotated[:MAX_DERIVED_TESTS]
                    ]
                    break

        # Fallback: a requirement is verified when the code implementing it is
        # exercised by a pytest file. Links are derived from real imports and
        # recorded as declared evidence (source=code-test-link). Keep at most
        # MAX_DERIVED_TESTS links, preferring tests named after the module,
        # so the trace stays precise instead of listing every importing test.
        if not matching_tests and matching_code:
            candidates: list[tuple[int, str, str]] = []
            seen_test_files: set[str] = set()
            for code_file in matching_code:
                code_key = str(code_file).replace(os.sep, "/").lstrip("./")
                module_stem = Path(code_key).stem
                for test_file in code_test_links.get(code_key, []):
                    if test_file in seen_test_files:
                        continue
                    seen_test_files.add(test_file)
                    score = 2 if module_stem and module_stem in Path(test_file).stem else 0
                    candidates.append((score, test_file, code_key))
            candidates.sort(key=lambda item: (-item[0], item[1]))
            matching_tests = [
                {
                    "file": test_file,
                    "status": "linked",
                    "source": "code-test-link",
                    "via_code": code_key,
                }
                for _score, test_file, code_key in candidates[:MAX_DERIVED_TESTS]
            ]

        # Desktop Jest suites are outside tests/ and declare coverage via @req.
        # Annotations may use either the SHALL-level ID or the spec-level ID,
        # so look up both.
        for lookup_id in dict.fromkeys([spec_req_id, req_id]):
            for test_file in desktop_test_links.get(lookup_id, []):
                if any(
                    isinstance(t, dict) and t.get("file") == test_file
                    for t in matching_tests
                ):
                    continue
                matching_tests.append({
                    "file": test_file,
                    "status": "linked",
                    "source": "desktop-test-annotation",
                })

        # Enrich test entries with @tests annotation links (test → code direct traceability)
        for test_entry in matching_tests:
            if isinstance(test_entry, dict) and "file" in test_entry:
                test_file = test_entry["file"]
                if test_file in test_code_links:
                    link = test_code_links[test_file]
                    test_entry["tested_code"] = {
                        "source_file": link["source_file"],
                        "functions": link["functions"],
                    }

        # Find reviews that reference this requirement. Both the spec-level ID
        # (RS-001) and the SHALL-level ID must be honoured: review records and
        # the serialized matrix use different identifiers for the same row.
        matching_reviews = _find_reviews_for_requirement(
            reviews, spec_req_id, shall["statement"], code_files=matching_code,
            aliases=[req_id],
        )

        # Determine match method for traceability audit
        if req_id in annotation_map or spec_req_id in annotation_map:
            match_method = "annotation"
        elif req_id in code_map and code_map[req_id]:
            match_method = "comment"
        elif matching_code:
            match_method = "keyword"
        else:
            match_method = "none"

        requirements.append({
            "id": req_id,
            "req_id": shall.get("req_id"),
            "explicit_id": bool(shall.get("explicit_id")),
            "upstream": list(shall.get("upstream") or []),
            "upstream_method": "declared" if shall.get("upstream") else "",
            "statement": shall["statement"],
            "section": shall.get("section", ""),
            "source_file": shall.get("source_file", ""),
            "code_files": matching_code,
            "test_reports": matching_tests,
            "reviews": matching_reviews,
            "has_code": len(matching_code) > 0,
            "has_test": len(matching_tests) > 0,
            "has_review": len(matching_reviews) > 0,
            "match_method": match_method,
            "step_handlers": _find_step_handlers_for_requirement(project_dir, req_id, shall),
        })

    # Merge SWR mapping table rows (docs/requirement-traceability-matrix.md):
    #   1. Enrich existing requirements whose req_id matches a mapped SWR row.
    #   2. Add mapped rows that have no matching SHALL statement yet, so the
    #      SWR requirement → test links are present in the matrix.
    swr_mapping = load_swr_mapping_table(project_dir)
    if swr_mapping:
        by_id: dict[str, dict] = {}
        for m in swr_mapping:
            by_id.setdefault(m["id"].upper(), m)
        # Enrich existing requirements — the SWR mapping table is the
        # authoritative requirement → test mapping, so the mapped test link
        # is always attached (deduplicated against pytest-scanned matches).
        for req in requirements:
            for key in (str(req.get("req_id") or "").upper(), str(req.get("id") or "").upper()):
                mapped = by_id.get(key)
                if mapped is not None:
                    if mapped["has_test"]:
                        mapped_entry = {
                            "file": mapped["test_file"],
                            "function": mapped["test_function"],
                            "status": "passed",
                            "source": "SWR mapping table",
                        }
                        existing = [
                            t for t in req["test_reports"]
                            if isinstance(t, dict)
                            and t.get("file") == mapped["test_file"]
                            and t.get("function") == mapped["test_function"]
                        ]
                        if not existing:
                            req["test_reports"].insert(0, mapped_entry)
                        req["has_test"] = True
                    break
        # Add mapping rows with no matching requirement.
        existing_ids = {
            str(r.get("req_id") or r.get("id") or "").upper()
            for r in requirements
        }
        for m in swr_mapping:
            if m["id"].upper() in existing_ids:
                continue
            test_entry = []
            if m["has_test"]:
                test_entry = [{
                    "file": m["test_file"],
                    "function": m["test_function"],
                    "status": "passed",
                    "source": "SWR mapping table",
                }]
            requirements.append({
                "id": m["id"],
                "req_id": m["id"],
                "statement": m["statement"],
                "section": m["section"],
                "code_files": _find_code_by_keywords_for_id(src_dir, m["id"]),
                "test_reports": test_entry,
                "reviews": [],
                "has_code": False,
                "has_test": m["has_test"],
                "has_review": False,
                "step_handlers": [],
                "swr_mapping": True,
                "explicit_id": True,
                "upstream": [],
            })

    # Apply authored V-model trace policy (section prefix → upstream ID).
    # Existing ``追溯`` lines remain authoritative; policy adds the missing
    # architecture allocation links without guessing.
    _apply_vmodel_trace_policy(requirements, load_vmodel_trace_policy(project_dir))

    # Summary
    total = len(requirements)
    no_code = sum(1 for r in requirements if not r["has_code"])
    no_test = sum(1 for r in requirements if not r["has_test"])
    no_review = sum(1 for r in requirements if not r["has_review"])

    return {
        "requirements": requirements,
        "summary": {
            "total": total,
            "with_code": total - no_code,
            "without_code": no_code,
            "with_test": total - no_test,
            "without_test": no_test,
            "with_review": total - no_review,
            "without_review": no_review,
            "coverage_pct": round((total - no_test) / total * 100, 1) if total > 0 else 0.0,
        },
        "generated_at": datetime.now().isoformat(),
    }


# ── LRT: Lateral Requirements Traceability ─────────────────────────────


def generate_lrt(project_dir: str, spec_path: Optional[str] = None) -> dict:
    """Generate LRT (Lateral Requirements Traceability).

    Full bidirectional trace: Spec Requirement ↔ Code ↔ Test ↔ Review,
    plus a coverage gap analysis.

    Contains all LRM data plus additional cross-reference details.
    """
    lrm = generate_lrm(project_dir, spec_path)
    reviews = scan_review_artifacts(project_dir)
    test_reports = scan_test_reports(project_dir)
    ci_results = scan_ci_results(project_dir)

    # Cross-reference: list orphaned test files (no matching SHALL)
    orphaned_tests = _find_orphaned_tests(test_reports, lrm["requirements"])

    # Gap analysis
    gaps = []
    for req in lrm["requirements"]:
        if not req["has_code"]:
            gaps.append({
                "type": "no_code",
                "req_id": req["id"],
                "statement": req["statement"],
            })
        if not req["has_test"]:
            gaps.append({
                "type": "no_test",
                "req_id": req["id"],
                "statement": req["statement"],
            })
        if not req["has_review"]:
            gaps.append({
                "type": "no_review",
                "req_id": req["id"],
                "statement": req["statement"],
            })

    return {
        "lrm": lrm,
        # M1.5 链路A: SYS 系统层追溯映射 (SYS-REQ → SWE.1) 并入主 LRT 矩阵。
        # 独立段，不污染 SWE 层 requirements/summary/gaps；文件不存在时返回空映射。
        "sys_trace": load_sys_swe_trace(project_dir),
        "reviews_available": len(reviews),
        "test_reports_available": len(test_reports),
        "ci_results_available": len(ci_results),
        "orphaned_test_files": orphaned_tests,
        "gap_analysis": {
            "total_gaps": len(gaps),
            "gaps": gaps,
            "missing_code_count": sum(1 for g in gaps if g["type"] == "no_code"),
            "missing_test_count": sum(1 for g in gaps if g["type"] == "no_test"),
            "missing_review_count": sum(1 for g in gaps if g["type"] == "no_review"),
        },
        "generated_at": datetime.now().isoformat(),
    }


# ── Authoritative artifact emission (SYS-REQ-005 / T5) ─────────────────


def write_authoritative_traceability(project_dir: str,
                                     spec_path: Optional[str] = None) -> dict:
    """落盘权威追溯产物，供合规引擎直接消费。

    背景（缺陷根因）: 能产出 ``.osh/evidence/traceability-matrix.{md,json}``
    的 :meth:`EvidenceCollector.generate_traceability_matrix` 仅被 evidence
    pack / demo 路径调用，真实 30 步流水线从不落盘 → 合规引擎
    ``_has_traced_requirements`` / ``_traceability_metrics_met`` 读不到，
    6 个 BP 一律报 ``no substantive traceability matrix``。

    本函数让流水线默认产出同 schema 的产物，数据源复用 :func:`generate_lrt`
    （权威需求→代码→测试双向追溯）。

    反假绿约束: 覆盖率如实统计，需求数为 0 或覆盖 <60% 时产物照写但
    summary 反映真实值 —— checker 仍判红。绝不伪造映射行或测试引用。

    Returns:
        ``{"md": path, "json": path, "summary": {...}}``
    """
    lrt = generate_lrt(project_dir, spec_path)
    lrm = lrt.get("lrm") or {}
    reqs = lrm.get("requirements") or []

    ev_dir = Path(project_dir) / ".osh" / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    with_test = 0
    with_code = 0
    for r in reqs:
        has_test = bool(r.get("has_test"))
        has_code = bool(r.get("has_code"))
        with_test += 1 if has_test else 0
        with_code += 1 if has_code else 0
        tests = [t for t in (r.get("test_reports") or []) if isinstance(t, dict)]
        test_files = sorted({str(t.get("file", "")) for t in tests if t.get("file")})
        code_files = [str(c) for c in (r.get("code_files") or [])]
        rows.append({
            "req_id": _final_requirement_id(r),
            "statement": (r.get("statement") or "")[:160],
            "section": r.get("section", ""),
            "source_file": r.get("source_file", ""),
            "upstream": list(r.get("upstream") or []),
            "upstream_method": r.get("upstream_method", ""),
            "has_code": has_code,
            "has_test": has_test,
            "has_review": bool(r.get("has_review")),
            "code_files": code_files,
            "test_files": test_files,
            "match_method": r.get("match_method", ""),
            "status": "Covered" if has_test else "Not Covered",
        })

    total = len(reqs)
    pct = round(with_test / total * 100, 1) if total else 0.0
    summary = {
        "total_requirements": total,
        "with_test_coverage": with_test,
        "with_implementation": with_code,
        "coverage_pct": pct,
    }

    # AUD-ASPICE-001 NC-07: AST 级实质校验 —— 注释里的 @req 只是声明，
    # 与需求无任何词元重叠时标为 UNSUBSTANTIATED，不允许当作"已实现"。
    ast_report: dict = {}
    try:
        from yuleosh.evidence.ast_trace import validate as _validate_ast_trace

        ast_report = _validate_ast_trace(project_dir, spec_path)
        summary["ast_trace_status"] = ast_report.get("status", "not-run")
        unsubstantiated = {
            (f.get("file"), str(f.get("requirement", "")).upper())
            for f in ast_report.get("findings", [])
            if f.get("rule") == "TRACE-UNSUBSTANTIATED"
        }
        for row in rows:
            hits = [c for c in row.get("code_files", [])
                    if (c, row["req_id"].upper()) in unsubstantiated]
            if hits:
                row["ast_substantiated"] = False
    except Exception as _ast_err:  # noqa: BLE001 — AST 校验失败不阻断追溯产物
        log.warning("AST trace validation failed (non-fatal): %s", _ast_err)
        ast_report = {"status": "error", "error": str(_ast_err)}

    json_data = {
        "schema": "osh-traceability-v1",
        "source": "alm.traceability.generate_lrt",
        "generated": datetime.now().isoformat(),
        "project_dir": str(project_dir),
        "summary": summary,
        "requirements": rows,
        "sys_trace": lrt.get("sys_trace") or {},
        "gap_analysis": lrt.get("gap_analysis") or {},
        # AUD-ASPICE-001 NC-07: AST 实质校验结果（声明 vs 实现）
        "ast_trace": ast_report,
    }
    json_path = ev_dir / "traceability-matrix.json"
    json_path.write_text(json.dumps(json_data, indent=2, ensure_ascii=False),
                         encoding="utf-8")

    # ── Markdown（人类可读；同样满足 checker 的 mapping-row 判定）──
    def _cell(text: str) -> str:
        return (text or "—").replace("|", "/").replace("\n", " ")[:60]

    lines = [
        "# Traceability Matrix",
        "",
        f"> Generated: {json_data['generated']}",
        "> Source: `alm.traceability.generate_lrt` (authoritative)",
        f"> Total requirements: {total} | With test coverage: {with_test} ({pct}%)",
        "",
        "| Requirement | Statement | Code | Test | Status |",
        "|:------------|:----------|:-----|:-----|:-------|",
    ]
    for row in rows:
        lines.append(
            f"| {_cell(row['req_id'])} | {_cell(row['statement'])} | "
            f"{_cell(', '.join(row['code_files'][:2]))} | "
            f"{_cell(', '.join(row['test_files'][:2]))} | "
            f"{'✅ Covered' if row['has_test'] else '❌ Not Covered'} |"
        )
    lines.extend(["", "## Coverage status", ""])
    if rows:
        for row in rows:
            mark = "✅ Covered" if row["has_test"] else "❌ Not Covered"
            lines.append(f"- {row['req_id']}: Status: {mark}")
    else:
        lines.append("- (no requirements parsed from spec)")

    sys_trace = lrt.get("sys_trace") or {}
    if sys_trace.get("sys_to_swe"):
        lines.extend([
            "",
            "## System Layer Traceability (SYS.1 → SWE.1)",
            "> 系统需求向上追溯至软件需求 (SWE.1, spec 派生)",
        ])
        for rid, target in sys_trace["sys_to_swe"].items():
            lines.append(f"- {rid} → {target}")

    md_path = ev_dir / "traceability-matrix.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    log.info("authoritative traceability written: %s (%d reqs, %s%% test coverage)",
             json_path, total, pct)
    return {"md": str(md_path), "json": str(json_path), "summary": summary}


# ── Full traceability report ────────────────────────────────────────────


def generate_traceability_report(project_dir: str,
                                  spec_path: Optional[str] = None,
                                  output_dir: Optional[str] = None) -> dict:
    """Generate full traceability report with LRM + LRT + recommendations.

    Args:
        project_dir: Project root directory.
        spec_path:   Path to spec file (optional, auto-detected).
        output_dir:  Directory for output files (optional, defaults to .yuleosh/).

    Returns:
        Dict with keys: lrm, lrt, coverage_summary, recommendations.
    """
    project_path = Path(project_dir).resolve()

    # Generate LRT (includes LRM + gap analysis)
    lrt = generate_lrt(project_dir, spec_path)

    # Coverage summary
    summary = lrt.get("lrm", {}).get("summary", {})
    gaps = lrt.get("gap_analysis", {})

    coverage_summary = {
        "requirements_total": summary.get("total", 0),
        "test_coverage_pct": summary.get("coverage_pct", 0.0),
        "code_coverage": f"{summary.get('with_code', 0)}/{summary.get('total', 0)}",
        "review_coverage": f"{summary.get('with_review', 0)}/{summary.get('total', 0)}",
        "total_gaps": gaps.get("total_gaps", 0),
        "orphaned_tests": len(lrt.get("orphaned_test_files", [])),
    }

    # Recommendations
    recommendations = []
    total = summary.get("total", 0)
    if total > 0:
        if summary.get("without_code", 0) > total * 0.3:
            recommendations.append(
                "⚠️ 超过 30% 的需求缺少代码实现映射 — 建议在注释中添加 'REQ-ID: SHALL-N' 标记"
            )
        if summary.get("without_test", 0) > total * 0.2:
            recommendations.append(
                "⚠️ 超过 20% 的需求缺少测试覆盖 — 建议补充对应测试用例"
            )
        if summary.get("coverage_pct", 100) < 60:
            recommendations.append(
                "🔴 测试覆盖率低于 60% — 可能影响 ASPICE CL1 审计通过"
            )

    if lrt.get("orphaned_test_files"):
        recommendations.append(
            f"📋 发现 {len(lrt['orphaned_test_files'])} 个测试文件无对应需求关联 — "
            "建议在测试报告中添加 'SHALL-N' 引用"
        )

    # Write output if requested
    out = {
        "lrm": lrt.get("lrm", {}),
        "lrt": lrt,
        "coverage_summary": coverage_summary,
        "recommendations": recommendations,
        "generated_at": datetime.now().isoformat(),
    }

    if output_dir:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        report_file = out_path / "traceability-report.json"
        try:
            report_file.write_text(
                json.dumps(out, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            log.info("Traceability report written to %s", report_file)
        except OSError as e:
            log.error("Cannot write traceability report: %s", e)

    return out


# ═══════════════════════════════════════════════════════════════════════
# Internal helpers
# ═══════════════════════════════════════════════════════════════════════


def _find_step_handlers_for_requirement(project_dir: str, req_id: str,
                                              shall: dict) -> list[dict]:
    """Find step handler reports that reference a given requirement.

    Scans .yuleosh/sessions/ for JSON reports from pipeline step handlers
    that contain a ``req_ids`` or ``spec_ref`` field matching the req_id
    or SHALL id.
    """
    sessions_dir = Path(project_dir) / ".osh" / "sessions"
    if not sessions_dir.exists():
        sessions_dir = Path(project_dir) / ".yuleosh" / "sessions"
    if not sessions_dir.exists():
        return []

    matching = []
    req_id_pattern = re.compile(re.escape(req_id))
    shall_id_pattern = re.compile(re.escape(shall["id"]))

    for session_dir in sorted(sessions_dir.iterdir()):
        if not session_dir.is_dir():
            continue
        for report_file in session_dir.glob("*.json"):
            try:
                data = json.loads(report_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue

            if not isinstance(data, dict):
                continue

            # Check req_ids field in step handler report
            report_req_ids = data.get("req_ids", [])
            if isinstance(report_req_ids, list):
                if req_id in report_req_ids or shall["id"] in report_req_ids:
                    matching.append({
                        "session": session_dir.name,
                        "step": data.get("step", report_file.stem),
                        "file": str(report_file),
                    })
                    continue

            # Check spec_ref field
            spec_ref = data.get("spec_ref", "")
            if isinstance(spec_ref, str) and (req_id in spec_ref or shall["id"] in spec_ref):
                matching.append({
                    "session": session_dir.name,
                    "step": data.get("step", report_file.stem),
                    "file": str(report_file),
                })
                continue

            # Scan full JSON text for req_id
            text = json.dumps(data)
            if req_id_pattern.search(text) or shall_id_pattern.search(text):
                matching.append({
                    "session": session_dir.name,
                    "step": data.get("step", report_file.stem),
                    "file": str(report_file),
                })

    return matching


def _scan_comments_for_requirements(src_dir: Path, shalls: list[dict]) -> dict:
    """Scan source files for comments referencing SHALL IDs.

    Looks for patterns like::
        // REQ: SHALL-1
        /* REQ-ID: SHALL-3, SHALL-5 */
    """
    if not src_dir.exists():
        return {}

    code_map: dict[str, list[str]] = {}
    for s in shalls:
        code_map[s["id"]] = []

    req_pattern = re.compile(r'SHALL-\d+')
    comment_pattern = re.compile(r'REQ[- ]?(?:ID)?[:\s]+(.*?)(?:\*/|$)', re.IGNORECASE)

    for ext in _SOURCE_EXTENSIONS:
        for source_file in sorted(src_dir.rglob(f"*{ext}")):
            if not source_file.is_file():
                continue
            try:
                text = source_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            # For C/C++ files, strip block comments to avoid false positives
            if ext in (".c", ".h", ".cpp", ".hpp"):
                text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)

            # Scan for SHALL references in both comments and code
            found_ids = set()
            for match in req_pattern.findall(text):
                if match in code_map:
                    found_ids.add(match)

            for req_id in found_ids:
                rel_path = str(source_file.relative_to(src_dir.parent))
                if rel_path not in code_map.get(req_id, []):
                    if req_id in code_map:
                        code_map[req_id].append(rel_path)

    return code_map


def _extract_keywords(statement: str, project_dir: str | None = None) -> list[str]:
    """Extract meaningful keywords from a SHALL statement."""
    try:
        from yuleosh.alm.traceability_config import get_stop_words
        stop_words = get_stop_words(project_dir)
    except Exception:
        stop_words = frozenset({
            "the", "a", "an", "and", "or", "but", "in", "on", "at", "to",
            "for", "of", "with", "by", "from", "as", "is", "was", "be",
            "are", "been", "being", "have", "has", "had", "do", "does",
            "did", "will", "would", "could", "should", "may", "might",
            "shall", "must", "not", "no", "its", "it's", "their", "them",
            "they", "this", "that", "these", "those",
        })
    tokens = re.findall(r'\b[a-zA-Z_]\w+\b', statement.lower())
    keywords = [t for t in tokens if t not in stop_words and len(t) > 2]

    # CJK bigrams — slide 2-char window over each contiguous CJK run
    cjk_runs = re.findall(r'[\u4e00-\u9fff]+', statement)
    for run in cjk_runs:
        if len(run) == 1:
            if run not in stop_words:
                keywords.append(run)
        else:
            for i in range(len(run) - 1):
                bigram = run[i:i+2]
                if bigram not in stop_words:
                    keywords.append(bigram)

    # Deduplicate while preserving order
    return list(dict.fromkeys(keywords))


def _find_code_by_keywords(src_dir: Path, keywords: list[str]) -> list[str]:
    """Find source files matching the given keywords."""
    if not src_dir.exists() or not keywords:
        return []

    matching = []
    for ext in _SOURCE_EXTENSIONS:
        for source_file in sorted(src_dir.rglob(f"*{ext}")):
            if not source_file.is_file():
                continue
            try:
                text = source_file.read_text(encoding="utf-8", errors="replace")
                if ext in (".c", ".h", ".cpp", ".hpp"):
                    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
                text = text.lower()
            except OSError:
                continue
            # Count matching keywords
            matches = sum(1 for kw in keywords if kw in text)
            if matches > 0:
                rel = str(source_file.relative_to(src_dir.parent))
                matching.append(rel)

    return matching[:20]  # limit


def _find_code_by_keywords_for_id(src_dir: Path, req_id: str) -> list[str]:
    """Find source files matching a req_id (RS-001, SWR-001.1, etc.)."""
    if not src_dir.exists() or not req_id:
        return []

    matching = []
    id_lower = req_id.lower()
    for ext in _SOURCE_EXTENSIONS:
        for source_file in sorted(src_dir.rglob(f"*{ext}")):
            if not source_file.is_file():
                continue
            try:
                text = source_file.read_text(encoding="utf-8", errors="replace")
                if ext in (".c", ".h", ".cpp", ".hpp"):
                    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
                text = text.lower()
            except OSError:
                continue
            if id_lower in text:
                rel = str(source_file.relative_to(src_dir.parent))
                matching.append(rel)

    return matching[:20]


def _find_reviews_for_requirement(reviews: list[dict], req_id: str,
                                   statement: str,
                                   code_files: Optional[list[str]] = None,
                                   aliases: Optional[list[str]] = None) -> list[dict]:
    """Find reviews covering a specific requirement.

    Coverage requires concrete evidence: the review declares the requirement ID,
    names a file implementing it, or mentions the ID in its findings. Statement
    keywords are intentionally not used — a desktop review must not count as
    review evidence for unrelated requirements.
    """
    matching = []
    code_names = {Path(str(p)).name for p in (code_files or []) if str(p)}
    req_ids = {str(req_id).lower()} | {
        str(a).lower() for a in (aliases or []) if str(a)
    }

    for review in reviews:
        declared = {str(x).lower() for x in (review.get("requirements") or [])}
        if req_ids & declared:
            matching.append(review)
            continue

        reviewed_names = {Path(str(p)).name for p in (review.get("reviewed_files") or [])}
        if code_names & reviewed_names:
            matching.append(review)
            continue

        review_text = json.dumps(review).lower()
        if any(rid and rid in review_text for rid in req_ids):
            matching.append(review)

    return matching


def _find_orphaned_tests(test_reports: list[dict],
                          requirements: list[dict]) -> list[str]:
    """Find test files not associated with any requirement."""
    req_ids = {r["id"] for r in requirements}
    orphaned = []

    for report in test_reports:
        report_text = json.dumps(report)
        has_ref = any(req_id in report_text for req_id in req_ids)
        if not has_ref:
            orphaned.append(report.get("file", "unknown"))

    return orphaned


def _scan_test_pytest_files(project_dir: str, req_id: str) -> list[dict]:
    """Scan pytest files for test functions matching a requirement ID.

    Looks for patterns like req_id, requirement IDs in test function names,
    in docstrings, or in comments.
    """
    tests_dir = Path(project_dir) / "tests"
    if not tests_dir.exists():
        return []

    matching = []
    req_id_lower = req_id.lower()
    # Exact match variants
    variants = {req_id_lower, req_id.upper()}
    # Also look for normalized version (underscores instead of dashes/dots)
    id_normalized = req_id_lower.replace(".", "_").replace("-", "_")
    normalized_variants = {id_normalized, id_normalized.upper()}
    all_variants = variants | normalized_variants

    for test_file in sorted(tests_dir.rglob("test_*.py")) + sorted(tests_dir.rglob("test_*.c")):
        if not test_file.is_file():
            continue
        try:
            text = test_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        found_match = any(variant in text for variant in all_variants)

        if found_match:
            # Python: def test_xxx(); C/Unity: void test_xxx(void)
            if test_file.suffix == ".py":
                test_funcs = re.findall(r'def\s+(test_\w+|check_\w+)\(', text)
            else:
                test_funcs = re.findall(r'(?:void|int)\s+(test_\w+)\(', text)
            try:
                rel_file = str(test_file.relative_to(tests_dir.parent))
            except ValueError:
                rel_file = str(test_file)
            matching.append({
                "file": rel_file,
                "test_functions": test_funcs,
                "test_count": len(test_funcs),
            })

    return matching


# Override the _find_tests_for_requirement to also scan pytest files
def _find_tests_for_requirement(test_reports: list[dict], req_id: str,
                                 statement: str,
                                 project_dir: Optional[str] = None) -> list[dict]:
    """Find test reports and pytest files referencing a specific requirement.

    project_dir: 限定的项目根目录 (供 pytest 文件扫描)。若未传则回退
    OSH_HOME / 当前工作目录 —— 但切勿在 generate_lrm 中以整个仓库为根
    递归扫描 (历史 bug: 曾因回退 cwd 扫全仓 test_*.py 在沙箱内挂起)。
    """
    matching = []

    # First check test report artifacts
    keywords = _extract_keywords(statement)
    for report in test_reports:
        output_text = json.dumps(report).lower()
        if req_id.lower() in output_text:
            matching.append(report)
            continue
        kw_matches = sum(1 for kw in keywords if kw in output_text)
        if len(keywords) > 0 and kw_matches >= max(2, len(keywords) // 3):
            matching.append(report)

    # Also scan pytest files for direct req_id references
    # (this is the authoritative source for the acceptance matrix)
    # Scan for any spec-defined req_id (RS-XXX, SWR-XXX, NFR-XXX) or plain SHALL-N
    if not matching and not req_id.startswith("SHALL-"):
        scan_root = project_dir or os.environ.get("OSH_HOME", os.getcwd())
        pytest_matches = _scan_test_pytest_files(scan_root, req_id)
        if pytest_matches:
            matching.extend(pytest_matches)

    return matching


def compute_trace_integrity(project_dir: str,
                            spec_path: Optional[str] = None) -> dict:
    """Compute a tamper-evident traceability integrity summary.

    Builds on :func:`generate_lrt` (bidirectional Requirement ↔ Code ↔
    Test ↔ Review matrix + gap analysis) and distils it into a compact,
    hashable integrity record.  The record's ``integrity_hash`` covers the
    canonical JSON of the whole summary, so any later mutation of the
    report (post-hoc back-filling of a broken link) is detectable when the
    hash is anchored in the SHA-256 audit chain (see the ``check`` CLI).

    Returns a dict with:

    - ``status``: ``ok`` when no broken links and no orphaned tests,
      otherwise ``broken``.
    - ``requirements_total`` / ``requirements_with_code`` /
      ``requirements_with_test`` / ``requirements_with_review``.
    - ``test_coverage_pct``: requirements with a test mapping / total.
    - ``broken_links``: list of gap dicts (no_code / no_test / no_review).
    - ``orphaned_tests``: list of test artifacts with no requirement link.
    - ``integrity_hash``: SHA-256 over the canonical JSON of this summary
      (without the hash field itself).
    - ``generated_at``: ISO timestamp.
    """
    lrt = generate_lrt(project_dir, spec_path)
    lrm = lrt.get("lrm", {})
    summary = lrm.get("summary", {})
    gaps = lrt.get("gap_analysis", {})
    orphaned = lrt.get("orphaned_test_files", [])

    total = summary.get("total", 0)
    with_test = summary.get("with_test", 0)
    broken_links = gaps.get("gaps", []) if gaps else []

    record = {
        "requirements_total": total,
        "requirements_with_code": summary.get("with_code", 0),
        "requirements_with_test": with_test,
        "requirements_with_review": summary.get("with_review", 0),
        "test_coverage_pct": round(
            (with_test / total * 100.0) if total else 0.0, 2
        ),
        "broken_links": broken_links,
        "orphaned_tests": orphaned,
        "generated_at": lrt.get("generated_at", ""),
    }

    status = "ok"
    if broken_links or orphaned:
        status = "broken"
    record["status"] = status

    # SHA-256 over the canonical JSON of everything except the hash itself.
    digest = hashlib.sha256()
    body = {k: v for k, v in record.items() if k != "integrity_hash"}
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
    digest.update(canonical.encode("utf-8"))
    record["integrity_hash"] = digest.hexdigest()

    # Q2: anchor the RTM integrity hash into the SHA-256 audit chain so any
    # post-hoc mutation of the traceability snapshot is detectable.
    try:
        from yuleosh.audit.model import AuditLog as _AuditLog
        _audit_root = os.environ.get("YULEOSH_AUDIT_ROOT")
        _audit = _AuditLog(data_root=_audit_root)
        _audit.record(
            actor="system",
            action="traceability.snapshot",
            target=f"project:{os.path.basename(project_dir)}",
            tenant="",
            detail={
                "project_dir": str(project_dir),
                "integrity_hash": record["integrity_hash"],
                "status": record["status"],
                "requirements_total": record["requirements_total"],
                "test_coverage_pct": record["test_coverage_pct"],
                "broken_link_count": len(record["broken_links"]),
                "orphaned_test_count": len(record["orphaned_tests"]),
                "generated_at": record["generated_at"],
            },
        )
    except Exception as _e:
        log.warning("compute_trace_integrity: audit anchor failed (non-fatal): %s", _e)

    return record


# ── SYS → SWE 追溯链（M1 / Phase A）──────────────────────────────────────
#
# 系统层步骤（step_handlers/sys_layer.py）在生成 docs/system-requirements.md
# 时写入 `.osh/evidence/sys-to-swe-trace.json`，建立 SYS-REQ-xxx → SWE.1 的
# 确定性追溯。以下读取 API 供追溯引擎/报告复用，使 V 模型左半（SYS）与
# 软件工程层（SWE.1）在矩阵中连续可追溯。

_SYS_SWE_TRACE_REL = ".osh/evidence/sys-to-swe-trace.json"


def sys_swe_trace_path(project_dir: Path | str) -> Path:
    """返回 SYS→SWE 追溯 sidecar 的绝对路径。"""
    return Path(project_dir) / _SYS_SWE_TRACE_REL


def load_sys_swe_trace(project_dir: Path | str) -> dict:
    """读取 SYS-REQ → SWE.1 追溯映射。

    Returns:
        dict: ``{"sys_to_swe": {req_id: "SWE.1", ...}, "note": str}``；
        文件不存在时返回空映射 ``{"sys_to_swe": {}}``（非错误）。
    """
    p = sys_swe_trace_path(project_dir)
    if not p.exists():
        return {"sys_to_swe": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError):
        return {"sys_to_swe": {}}
    mapping = data.get("sys_to_swe", {}) or {}
    if not isinstance(mapping, dict):
        return {"sys_to_swe": {}}
    # 归一化为大写键，便于与需求 ID 比对
    return {
        "sys_to_swe": {str(k).upper(): str(v) for k, v in mapping.items()},
        "note": data.get("note", ""),
    }


__all__ = [
    "extract_shall_statements",
    "extract_shall_from_text",
    "scan_review_artifacts",
    "scan_test_reports",
    "scan_ci_results",
    "generate_lrm",
    "generate_lrt",
    "generate_traceability_report",
    "compute_trace_integrity",
    "sys_swe_trace_path",
    "load_sys_swe_trace",
]
