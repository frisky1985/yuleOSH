#!/usr/bin/env python3

# @req RS-001
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Step: test-codegen — 生成可执行的 C 单元测试（SWE.4 覆盖证据）。

问题背景（2026-11-16, CL2 真跑暴露）: 流水线此前只**执行**已有测试
(``step_claude_test`` / ``step_c_unit_test`` 都是 runner)，从不生成测试。
从零项目跑必然出现 "0/16 SHALL covered" + 覆盖率 0% —— SWE.4 与
G6/G7 门禁永远红，yuleOSH 无法自动跑到 CL2。

本步骤补上生成环节: 按 spec 需求 → LLM 生成 tests/*.c（每文件首行
``// @req <ID>``）→ 确定性生成 ``tests/CMakeLists.txt`` → cmake 构建 +
ctest 实跑；失败则把编译器/ctest 输出回灌 LLM 修复（有限轮次）。

设计约束（与 AUD-ASPICE-001 一致）:
- 测试上下文只从 spec + 公开头文件派生（不注入实现函数体做断言推导）;
- 测试必须带需求注解，否则视为无追溯性 → 直接判失败;
- 构建/运行失败不得"降级为 passed"——宁可让门禁红。
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from datetime import datetime
from pathlib import Path

from yuleosh.pipeline.session import PipelineSession, PipelineStepError
from yuleosh.llm.budget import resolve_max_tokens

log = logging.getLogger("pipeline.step_handlers.test_codegen")

__all__ = ["step_test_codegen"]

TESTS_DIR = "tests"
BUILD_DIR = "build-tests"
MAX_REPAIR_ROUNDS = 3
_MAX_SOURCE_CHARS = 40000
_MAX_REQUIREMENTS = 40
_MAX_HEADERS = 40
#: 首轮分批生成时每批需求数（每批约 3~6 个 C 文件，输出不会被截断）
_REQ_BATCH = 3
_EXCLUDED_DIRS = {"tests", "node_modules", "third_party", "third-party",
                  "vendor", "external", "artifacts", ".yuleosh"}
_WIRING_MARKER = "# --- yuleOSH test wiring"
_REQ_ANNOTATION_RE = re.compile(r"@req\s+([A-Za-z][\w.-]*(?:\s*,\s*[\w.-]+)*)")


# ── 项目探测 ──────────────────────────────────────────────────────────────

def _project_dir(session: PipelineSession) -> Path:
    return Path(getattr(session, "project_dir", None)
                or __import__("os").environ.get("OSH_HOME", ".")).resolve()


def _spec_text(session: PipelineSession) -> str:
    spec = Path(getattr(session, "spec_path", "") or "")
    if spec.is_dir():
        return "\n".join(
            f.read_text(encoding="utf-8", errors="replace")
            for f in sorted(spec.rglob("*.md")))
    if spec.is_file():
        return spec.read_text(encoding="utf-8", errors="replace")
    return ""


def _requirements(session: PipelineSession) -> list[tuple[str, str]]:
    """spec 需求 ``[(ID, 语句)]``（确定性解析，最多 40 条）。"""
    spec_text = _spec_text(session)
    try:
        from yuleosh.spec.ssot import extract_requirements

        reqs = extract_requirements(spec_text)
    except Exception as exc:  # noqa: BLE001 — 解析失败按空集降级
        log.warning("test-codegen: spec parse failed: %s", exc)
        reqs = []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for req in reqs:
        rid = (req.id or "").strip().upper()
        if not rid or rid in seen:
            continue
        seen.add(rid)
        out.append((rid, (req.statement or "").strip()))
        if len(out) >= _MAX_REQUIREMENTS:
            break
    if not out:
        out = _requirements_from_headings(spec_text)
    return out


def _requirements_from_headings(spec_text: str) -> list[tuple[str, str]]:
    """按需求标题兜底抽取 ``[(ID, SHALL 陈述)]``。

    ``spec.ssot.extract_requirements`` 刻意只认 ASPICE 窄词汇
    （SR/SWR/RS/SYS/REQ-SYS）；spec-first 工程普遍用域前缀 ID
    （``SCM-PLAT-001``），抽取结果为空会让本步骤直接以"tests cannot be
    traced"跳过 —— SWE.4 证据链整段消失，verify-loop 必然 0/N 覆盖。
    这里按标题 + 紧随的 SHALL 行兜底，只影响"窄口径抽不到"的工程。
    """
    from yuleosh.pipeline.spec_slicing import requirement_headings

    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for pos, rid in requirement_headings(spec_text):
        if rid in seen:
            continue
        seen.add(rid)
        body: list[str] = []
        for line in spec_text[pos:].splitlines()[1:]:
            if re.match(r"^#{1,6}\s", line):
                break  # 下一个标题 → 本节结束
            if line.strip():
                body.append(line.strip())
        statement = next(
            (line for line in body if "SHALL" in line.upper()),
            body[0] if body else "",
        )
        out.append((rid, statement[:300]))
        if len(out) >= _MAX_REQUIREMENTS:
            break
    return out


def _app_sources(project_dir: Path) -> list[Path]:
    """被测源码: ``src/**/*.c``，排除测试目录与含 ``int main(`` 的文件。

    含 main 的文件（demo 入口）不能链进测试可执行文件，否则 duplicate
    main；被测单元通常是纯模块。
    """
    out: list[Path] = []
    src = project_dir / "src"
    if not src.is_dir():
        return out
    for path in sorted(src.rglob("*.c")):
        parts = path.relative_to(project_dir).parts
        if TESTS_DIR in parts or "build" in " ".join(parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(r"\bint\s+main\s*\(", text):
            continue
        out.append(path)
    return out


def _existing_tests(project_dir: Path) -> list[Path]:
    tests = project_dir / TESTS_DIR
    if not tests.is_dir():
        return []
    return sorted(tests.rglob("*.c"))


def _system_tests(project_dir: Path) -> list[Path]:
    """SWE.6 系统级/验收测试（test-qualification 的发现范围）。"""
    found: list[Path] = []
    for pattern in ("**/test_qualification*.c", "**/e2e_test*.c",
                    "**/acceptance_test*.c", "**/scenario_test*.c",
                    "**/tests/system/*.c", "**/tests/e2e/*.c"):
        found.extend(p for p in project_dir.glob(pattern) if p.is_file())
    return sorted(set(found))


_SCENARIO_RE = re.compile(
    r"^###\s+Scenario:\s*(?P<name>.+?)\n(?P<body>(?:(?!^###).*\n?)*)",
    re.MULTILINE)


def _scenarios(session: PipelineSession) -> list[tuple[str, str]]:
    """spec 中的 GIVEN/WHEN/THEN 场景 ``[(名称, 原文)]``（确定性解析）。"""
    out: list[tuple[str, str]] = []
    for m in _SCENARIO_RE.finditer(_spec_text(session)):
        name = m.group("name").strip()
        body = (m.group("body") or "").strip()
        if "GIVEN" in body.upper():
            out.append((name, f"### Scenario: {name}\n{body}"))
        if len(out) >= 10:
            break
    return out


def _header_texts(project_dir: Path) -> list[tuple[str, str]]:
    """公开头文件（接口契约）——测试只能依赖这些。

    2027-01-02: 以前只认 ``src/include/*.h``。spec-first 流程（切片产物回灌
    后源码落在 ``src/<Module>/``）里没有任何头文件在 ``src/include``，
    模型拿不到 API 契约只能猜 → 生成的测试必然编译失败。改为扫描
    ``src/**/*.h``（跳过测试/构建/第三方目录），保持"只喂契约、不喂实现"。
    """
    out: list[tuple[str, str]] = []
    sroot = project_dir / "src"
    if not sroot.is_dir():
        return out
    for path in sorted(sroot.rglob("*.h")):
        rel = path.relative_to(project_dir)
        if _is_excluded(rel):
            continue
        try:
            out.append((str(rel), path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
        if len(out) >= _MAX_HEADERS:
            break
    return out


def _is_excluded(rel: Path) -> bool:
    """测试/构建/第三方目录里的文件不进契约上下文。"""
    return any(part in _EXCLUDED_DIRS or part.startswith("build")
               for part in rel.parts)


def _test_include_dirs(project_dir: Path) -> list[str]:
    """被测源码与测试的 include 目录（``src/include`` 优先，再补头文件所在目录）。"""
    dirs: list[Path] = []
    inc = project_dir / "src" / "include"
    if inc.is_dir():
        dirs.append(inc)
    sroot = project_dir / "src"
    if sroot.is_dir():
        for path in sorted(sroot.rglob("*.h")):
            rel = path.relative_to(project_dir)
            if _is_excluded(rel) or path.parent in dirs:
                continue
            dirs.append(path.parent)
    return [d.as_posix() for d in dirs] or [(project_dir / "src").as_posix()]


def _harness_texts(project_dir: Path) -> list[tuple[str, str]]:
    """主机仿真桩（``src/hal/*.c``）——测试脚手架的语义来源。

    2026-11-16 真跑复盘: 生成测试断言 ``hal_host_toggle_time_at(0) == 500``，
    但主机桩的时间戳只由 ``hal_host_set_time()`` 推进，测试从未调用 →
    3/5 用例假失败。桩是**测试脚手架**（不是被测实现），必须把它的语义
    给模型，否则测试只能靠猜。
    """
    out: list[tuple[str, str]] = []
    hal = project_dir / "src" / "hal"
    if not hal.is_dir():
        return out
    for path in sorted(hal.glob("*.c")):
        try:
            out.append((str(path.relative_to(project_dir)),
                        path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return out


# ── CMake 接线（确定性）──────────────────────────────────────────────────

def _ensure_coverage_option(text: str) -> str:
    """在 ``project()`` 之后插入 ENABLE_COVERAGE 选项（幂等）。

    必须在 target 定义前插入：``add_compile_options`` 只影响其后创建的
    target，追加到文件末尾会漏掉被测库 → gcovr 覆盖率为 0。
    """
    if "ENABLE_COVERAGE" in text:
        return text
    block = (
        "\n# --- yuleOSH coverage option (auto-generated, idempotent) ---\n"
        "option(ENABLE_COVERAGE \"Enable gcov coverage instrumentation\" OFF)\n"
        "if(ENABLE_COVERAGE)\n"
        "  add_compile_options(--coverage -O0 -g)\n"
        "  add_link_options(--coverage)\n"
        "endif()\n"
    )
    m = re.search(r"^\s*project\s*\([^)]*\)\s*$", text, re.MULTILINE)
    if m:
        return text[:m.end()] + "\n" + block + text[m.end():]
    return text + "\n" + block


def _ensure_test_wiring(text: str) -> str:
    """文件末尾追加 enable_testing + add_subdirectory(tests)（幂等）。"""
    if _WIRING_MARKER in text:
        return text
    return text + (
        f"\n{_WIRING_MARKER} (auto-generated, idempotent) ---\n"
        "enable_testing()\n"
        "if(EXISTS \"${CMAKE_CURRENT_SOURCE_DIR}/tests/CMakeLists.txt\")\n"
        "  add_subdirectory(tests)\n"
        "endif()\n"
    )


def _bootstrap_root_cmake(project_dir: Path) -> Path:
    """工程没有构建系统时补一份最小根 CMakeLists（只在缺失时新建）。

    spec-first 流程（``yuleosh pipeline run docs/spec.md``）与切片回灌得到的
    工程没有任何构建定义，此前本步骤直接以 "no root CMakeLists.txt" 跳过 →
    SWE.4 没有证据、覆盖率 0%、verify-loop 报 0/N SHALL 覆盖，一条"全绿"
    流水线其实什么都没验。这里补最小骨架（project + C99），被测库与测试
    可执行文件全部由 ``tests/CMakeLists.txt`` 提供，不与工程自有 target 冲突。
    """
    root = project_dir / "CMakeLists.txt"
    if root.is_file():
        return root
    name = re.sub(r"[^A-Za-z0-9_]", "_", project_dir.name) or "osh_project"
    if name[0].isdigit():
        name = "osh_" + name
    root.write_text(
        "# Auto-generated by yuleOSH test-codegen — no build system was "
        "present in this project.\n"
        "cmake_minimum_required(VERSION 3.16)\n"
        f"project({name} C)\n"
        "set(CMAKE_C_STANDARD 99)\n"
        "set(CMAKE_C_STANDARD_REQUIRED ON)\n",
        encoding="utf-8",
    )
    log.info("test-codegen: bootstrapped minimal root CMakeLists.txt")
    return root


def _write_tests_cmake(project_dir: Path, tests: list[Path],
                       app_sources: list[Path]) -> Path:
    """生成 ``tests/CMakeLists.txt``：被测源码打成静态库，每个测试一个可执行。"""
    include_dirs = " ".join(f'"{d}"' for d in _test_include_dirs(project_dir))
    lines = [
        "# Auto-generated by yuleOSH test-codegen — do not edit by hand.",
        "set(OSH_APP_SRCS",
    ]
    for src in app_sources:
        lines.append(f'  "{src.as_posix()}"')
    lines += [
        ")",
        "add_library(osh_app_under_test STATIC ${OSH_APP_SRCS})",
        f"target_include_directories(osh_app_under_test PUBLIC {include_dirs})",
        "",
    ]
    for test in tests:
        name = test.stem
        lines += [
            f'add_executable({name} "{test.as_posix()}")',
            f"target_link_libraries({name} PRIVATE osh_app_under_test)",
            f"target_include_directories({name} PRIVATE "
            f"{include_dirs} \"{test.parent.as_posix()}\")",
            f"add_test(NAME {name} COMMAND {name})",
            "",
        ]
    out = project_dir / TESTS_DIR / "CMakeLists.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def _run(cmd: list[str], cwd: Path, timeout: int = 300) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True,
                              text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except FileNotFoundError:
        return -1, f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return -1, f"timeout after {timeout}s: {' '.join(cmd)}"


def _build_and_run(project_dir: Path) -> tuple[bool, str]:
    build_dir = project_dir / BUILD_DIR
    rc, out = _run(["cmake", "-S", str(project_dir), "-B", str(build_dir),
                    "-DCMAKE_BUILD_TYPE=Debug"], project_dir, timeout=180)
    if rc != 0:
        return False, "=== cmake configure ===\n" + out[-4000:]
    rc, bout = _run(["cmake", "--build", str(build_dir), "-j4"],
                    project_dir, timeout=300)
    if rc != 0:
        return False, "=== build ===\n" + bout[-4000:]
    rc, tout = _run(["ctest", "--output-on-failure", "-j4"],
                    build_dir, timeout=300)
    return rc == 0, "=== ctest ===\n" + tout[-4000:]


# ── Prompt ───────────────────────────────────────────────────────────────

def _build_prompt(session: PipelineSession, requirements: list[tuple[str, str]],
                  scenarios: list[tuple[str, str]],
                  headers: list[tuple[str, str]],
                  harness: list[tuple[str, str]],
                  sources: list[Path], repair_note: str = "",
                  scenario_only: bool = False,
                  repair_only: list[Path] | None = None,
                  batch_label: str = "") -> tuple[str, str]:
    system_prompt = (
        "You are a senior embedded test engineer. Write executable C99 unit "
        "tests that prove the specification is met.\n"
        "Output format (strict): for every file emit\n"
        "### FILE: tests/<name>.c\n"
        "followed by a ```c fenced block with the full file.\n"
        "Rules:\n"
        "1. The FIRST line of every test file MUST be a requirement "
        "annotation: `// @req <ID>` (comma-separated IDs allowed). Use only "
        "IDs from the requirement list below.\n"
        "2. No third-party frameworks. Use <stdio.h>, <stdint.h> and the "
        "project headers only. Provide `int main(void)` returning 0 on "
        "success and non-zero on failure; print `FAIL <WHAT>` before returning "
        "non-zero.\n"
        "3. Include the module header(s) via `#include \"<header>.h\"`, never "
        "re-declare functions, never touch GPIO registers; use the HAL.\n"
        "4. Tests must be deterministic: control time by passing explicit "
        "timestamps; never sleep.\n"
        "5. Read the test-harness source below carefully. Any state the "
        "harness records (timestamps, counters) only changes when you call "
        "its own API — e.g. a host stub that records `s_now_ms` observes "
        "nothing unless you call `hal_host_set_time(t)` first. Keep the "
        "harness clock and the module's injected timestamp consistent.\n"
        "6. Cover every requirement ID with at least one assertion. Prefer "
        "several small focused test files over one giant file.\n"
        "7. Also exercise guard/boundary branches reachable through the "
        "public API (out-of-range pin, first/last toggle index, exactly-at-"
        "period vs one-millisecond-early). The pipeline enforces ASIL branch "
        "coverage thresholds, so happy-path-only tests will be rejected.\n"
        "8. Do not emit CMake files, build scripts or prose.\n"
        "9. SWE.6 acceptance: when GIVEN/WHEN/THEN scenarios are listed, "
        "emit ONE system-level test per scenario at "
        "`tests/system/test_scenario_<slug>.c`. Each such file MUST embed the "
        "full scenario text (GIVEN/WHEN/THEN lines) in a leading block "
        "comment, so qualification coverage can match it. Scenario tests also "
        "start with `// @req` and are otherwise plain C `main()` programs.\n"
        "10. Predicate APIs returning `Std_ReturnType` (`Is*`, `Has*`, "
        "`*_IsValid`) use `E_OK` for true and `E_NOT_OK` for false. Never "
        "compare a `Std_ReturnType` against `TRUE`/`FALSE` or `1`/`0` — that "
        "inverts the check whenever `E_OK != 0`.\n"
        "11. Assert only what the requirement text states. Do not invent "
        "stricter boundary probes (e.g. splitting a period into "
        "`Task(19)`+`Task(1)`) unless the requirement spells that split out.\n"
    )
    scenario_block = "\n\n".join(text for _, text in scenarios)
    req_lines = "\n".join(f"- {rid}: {text}" for rid, text in requirements)
    header_block = "\n\n".join(
        f"### HEADER {path}\n```c\n{body[:_MAX_SOURCE_CHARS]}\n```"
        for path, body in headers)
    harness_block = "\n\n".join(
        f"### TEST HARNESS {path}\n```c\n{body[:_MAX_SOURCE_CHARS]}\n```"
        for path, body in harness)
    src_list = "\n".join(f"- {p.relative_to(Path(session.project_dir))}"
                         for p in sources)
    user_prompt = (
        "## Requirements to cover\n" + (req_lines or "(none parsed)") +
        "\n\n## GIVEN/WHEN/THEN scenarios (SWE.6 acceptance)\n" +
        (scenario_block or "(none)") +
        "\n\n## Public headers (API contract)\n" + (header_block or "(none)") +
        "\n\n## Host test harness (how the stubs behave)\n" +
        (harness_block or "(none)") +
        "\n\n## Source files under test\n" + (src_list or "(none)") +
        "\n\n## Task\n"
    )
    if batch_label:
        user_prompt += (
            f"This is requirement batch {batch_label}. Emit at most 6 files, "
            "one per module under test; keep each file under 80 lines so the "
            "output is never truncated.\n")
    if scenario_only:
        user_prompt += (
            "Unit tests already exist and pass. Emit ONLY the SWE.6 system "
            "tests: one `tests/system/test_scenario_<slug>.c` per scenario "
            "listed above, each embedding the full GIVEN/WHEN/THEN text in a "
            "leading comment. Every file still starts with `// @req`.\n")
    elif repair_only:
        names = ", ".join(f"`{p.name}`" for p in repair_only)
        user_prompt += (
            "ONLY these test files failed and may be rewritten: " + names + ".\n"
            "Every other file under `tests/` already passes and MUST NOT be "
            "emitted — emitting them is discarded. Keep the file name, keep "
            "`// @req`, fix the failing assertions against the requirement "
            "text above (do not loosen the requirement to match the code).\n")
    else:
        user_prompt += (
            "Write `tests/*.c` files that verify the requirements above "
            "through the public API, plus one `tests/system/test_scenario_"
            "<slug>.c` per scenario when scenarios are listed. Every file "
            "starts with `// @req`.\n")
    if repair_note:
        user_prompt += "\n## Previous attempt failed — fix these errors\n" \
                       f"```\n{repair_note[-4000:]}\n```\n"
    return system_prompt, user_prompt


def _batches(requirements: list[tuple[str, str]],
             size: int = _REQ_BATCH) -> list[list[tuple[str, str]]]:
    """把需求切成小批（每批 ≤``size`` 条），用于分批生成测试。

    真跑证据：一次要求 12 个 C 文件时模型输出被截断，只有 4 个文件落盘，
    剩下的靠返修轮一轮一个文件地补 —— 预算全烧在补残缺文件上。
    """
    return [requirements[i:i + size]
            for i in range(0, len(requirements), size)] or [[]]


def _coverage_gap(project_dir: Path) -> dict | None:
    """读取上一次覆盖率报告，返回"分支缺口"（无缺口返回 None）。

    真跑 2027-01-02：单元测试 12/12 全绿，但分支覆盖 67.2% < QM 70%，覆盖率
    门禁在第 26 步硬失败。SWE.4 若只以"测试通过"收工，缺口永远没人补。
    """
    path = project_dir / ".yuleosh" / "reports" / "c-coverage.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    files = data.get("files") or []
    if isinstance(files, dict):
        files = list(files.values())
    total = hit = 0
    line_found = line_hit = 0
    hot: list[dict] = []
    for entry in files:
        if not isinstance(entry, dict):
            continue
        rel = str(entry.get("file") or "").replace("\\", "/")
        if not rel.startswith("src/") or "/tests/" in rel:
            continue
        missed: list[int] = []
        for line in entry.get("lines") or []:
            if not isinstance(line, dict):
                continue
            line_found += 1
            if line.get("count", 0) > 0:
                line_hit += 1
            for branch in line.get("branches") or []:
                total += 1
                if isinstance(branch, dict) and branch.get("count", 0) > 0:
                    hit += 1
                elif isinstance(branch, dict):
                    missed.append(int(branch.get("line_number")
                                      or line.get("line_number") or 0))
        if missed:
            hot.append({"file": rel, "lines": sorted(set(missed))[:12]})
    if total == 0:
        return None
    threshold = _branch_threshold(project_dir)
    branch_rate = round(100.0 * hit / total, 2)
    if branch_rate >= threshold:
        return None
    hot.sort(key=lambda item: -len(item["lines"]))
    return {
        "branch_rate": branch_rate,
        "line_rate": round(100.0 * line_hit / line_found, 2) if line_found else 0.0,
        "threshold": threshold,
        "branch_total": total,
        "branch_hit": hit,
        "files": hot[:5],
    }


def _branch_threshold(project_dir: Path) -> float:
    """分支覆盖阈值：ci-config 的 ``c_fail_under_branch``，缺省按 QM 70%。"""
    try:
        from yuleosh.ci.config import _get_ci_config

        cfg = _get_ci_config(str(project_dir))
        value = getattr(getattr(cfg, "coverage", None),
                        "c_fail_under_branch", None) if cfg else None
        if isinstance(value, (int, float)):
            return float(value)
    except Exception:  # noqa: BLE001 — 配置不可读时用工程默认
        pass
    return 70.0


def _refresh_coverage(project_dir: Path) -> bool:
    """用覆盖率构建重跑测试并重算 gcovr 报告（供缺口判断进入下一轮）。"""
    try:
        from yuleosh.pipeline.step_handlers.c_coverage_gate import (
            _phase_build_coverage, _phase_run_gcovr, _phase_run_tests,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("coverage refresh unavailable: %s", exc)
        return False
    results: dict = {"phases": {}, "errors": [], "warnings": []}
    # 各阶段通过 results["phases"] 传递 build_dir —— 必须写回，否则
    # _phase_run_tests 报 "No build directory from phase 1"（实测）。
    results["phases"]["build"] = _phase_build_coverage(str(project_dir), results)
    if not results["phases"]["build"].get("success"):
        log.warning("coverage refresh: build failed: %s",
                    results["phases"]["build"].get("error"))
        return False
    results["phases"]["test"] = _phase_run_tests(str(project_dir), results)
    results["phases"]["gcovr"] = _phase_run_gcovr(str(project_dir), results)
    ok = bool(results["phases"]["gcovr"].get("success"))
    if not ok:
        log.warning("coverage refresh: gcovr failed: %s",
                    results["phases"]["gcovr"].get("error"))
    return ok


def _augment_branch_tests(session: PipelineSession, project_dir: Path,
                          gap: dict) -> list[Path]:
    """按覆盖率缺口补一个"分支测试"文件（一次只针对一个热点文件）。"""
    from yuleosh.pipeline.stages import _call_llm

    headers = _header_texts(project_dir)
    if not headers or not gap.get("files"):
        return []
    target = gap["files"][0]
    header_block = "\n\n".join(
        f"### HEADER {path}\n```c\n{body[:_MAX_SOURCE_CHARS]}\n```"
        for path, body in headers)
    system_prompt = (
        "You are a senior C test engineer closing a branch-coverage gap in an "
        "embedded AUTOSAR-style project. Emit exactly ONE complete C test file "
        "with a `main()` that returns 0 on success and 1 on failure. "
        "Output format: `### FILE: tests/test_branch_coverage.c` followed by a "
        "```c fenced block. No prose, no CMake.")
    user_prompt = (
        f"Branch coverage is {gap['branch_rate']}% and the gate requires "
        f"{gap['threshold']}%.\n\n## Uncovered branches to hit\n"
        f"- {target['file']}: lines {target['lines']}\n\n"
        f"## Public headers (API contract)\n{header_block}\n\n## Task\n"
        "Write `tests/test_branch_coverage.c` (AT MOST 60 lines, one closing "
        "brace per function) that calls the public API of the module above so "
        "those branches are exercised: invalid arguments, NULL pointers, "
        "out-of-range values, boundary values and error paths. Start with "
        "`// @req <id>` lines. Never compare a `Std_ReturnType` against "
        "TRUE/FALSE — use `E_OK` for true.\n")
    result = _call_llm(session, system_prompt, user_prompt,
                       max_tokens=resolve_max_tokens("test-codegen", 20000))
    content = (result or {}).get("content", "") \
        if isinstance(result, dict) else str(result or "")
    written = [p for p in _write_test_files(project_dir, content)
               if p.name == "test_branch_coverage.c"]
    if not written:
        log.warning("test-codegen: branch top-up produced no test_branch_coverage.c")
        return []
    _write_tests_cmake(project_dir, _existing_tests(project_dir),
                       _app_sources(project_dir))
    print(f"  🌿 [test-codegen] 分支补测: {gap['branch_rate']}% → 目标 "
          f"{gap['threshold']}%（{target['file']}）")
    return written


def _strip_fence(text: str) -> str:
    """去掉 LLM 输出里残留的代码围栏行。

    2027-01-02 真跑：返修轮把结束的 ```` ``` ```` 也写进了文件，gcc 直接报
    ``stray '`' in program``，一个语法噪音就把整轮预算烧光。解析器已按
    ```` ```c ```` 切块，这里只兜住"多一层/重复围栏"的退化输出。
    """
    lines = text.splitlines()
    while lines and lines[0].strip().startswith("```"):
        lines.pop(0)
    while lines and lines[-1].strip().startswith("```"):
        lines.pop()
    body = "\n".join(lines)
    return body if body.endswith("\n") else body + "\n"


def _write_test_files(project_dir: Path, content: str,
                      allowed: set[Path] | None = None) -> list[Path]:
    """解析 LLM 输出并写入 tests/（只接受 tests/ 下的 .c 文件）。

    ``allowed`` 非空时只允许重写这些文件 —— 返修轮必须**只动失败文件**：
    实测第 1 轮 11/12 用例已通过，模型重写全部文件后把通过的改成语法错误
    （``return 1`` 缺分号、对 void 接口比较 E_OK），三轮预算全耗在自伤上。
    """
    from yuleosh.codegen.engine import parse_generated_files

    written: list[Path] = []
    for gf in parse_generated_files(content):
        rel = str(gf.path).replace("\\", "/").lstrip("./")
        if not rel.endswith(".c"):
            continue
        if not rel.startswith(TESTS_DIR + "/"):
            rel = f"{TESTS_DIR}/{Path(rel).name}"
        target = project_dir / rel
        if allowed is not None and target not in allowed:
            log.info("test-codegen: 返修轮忽略未失败文件 %s", rel)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_strip_fence(gf.content), encoding="utf-8")
        written.append(target)
    return written


def _annotation_coverage(tests: list[Path]) -> tuple[set[str], list[str]]:
    ids: set[str] = set()
    unannotated: list[str] = []
    for path in tests:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            unannotated.append(str(path))
            continue
        found = False
        for m in _REQ_ANNOTATION_RE.finditer(text):
            for rid in m.group(1).split(","):
                rid = rid.strip().upper()
                if rid:
                    ids.add(rid)
                    found = True
        if not found:
            unannotated.append(str(path))
    return ids, unannotated


# ── Step ─────────────────────────────────────────────────────────────────

def _report_path(session: PipelineSession) -> Path:
    return Path(session.session_dir) / "test-codegen.json"


def _prior_report_passed(session: PipelineSession) -> bool:
    """上一次本步骤报告是否为 passed（跨会话按项目目录回溯）。"""
    candidates = [Path(session.session_dir) / "test-codegen.json"]
    sessions_root = Path(getattr(session, "session_dir", "")).parent
    try:
        candidates += sorted(sessions_root.glob("*/test-codegen.json"),
                             key=lambda p: p.stat().st_mtime, reverse=True)[:5]
    except OSError:
        pass
    for path in candidates:
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if body.get("status") == "passed":
            return True
    return False


_CTEST_FAILED_RE = re.compile(r"^\s*\d+\s*-\s*(?P<name>\S+)\s+\(Failed\)\s*$",
                              re.MULTILINE)
#: 编译错误里的测试文件路径（绝对路径 ``/proj/tests/x.c`` 与相对 ``tests/x.c`` 都认）
_ERROR_FILE_RE = re.compile(r"(?:^|[\s(/])(tests/[\w./ -]*\.c)\b", re.MULTILINE)


def _failed_test_files(project_dir: Path, output: str) -> list[Path]:
    """从 ctest / 编译输出里定位**需要返修**的测试文件。

    ctest 的测试名就是文件 stem（``add_test(NAME <stem>)``），编译错误则直接
    带路径。两者都识别不出（例如链接错误）时返回空列表，调用方回退到"允许
    重写全部"的旧行为，避免卡死在无法归因的构建失败上。
    """
    found: list[Path] = []
    for match in _CTEST_FAILED_RE.finditer(output or ""):
        path = project_dir / TESTS_DIR / f"{match.group('name')}.c"
        if path.is_file():
            found.append(path)
    for match in _ERROR_FILE_RE.finditer(output or ""):
        path = project_dir / match.group(1).replace(" ", "")
        if path.is_file():
            found.append(path)
    return sorted(set(found))


def _failed_test_findings(output: str) -> list[dict]:
    """把 ctest 失败行转成 findings（供返工路由读取）。"""
    findings: list[dict] = []
    for line in (output or "").splitlines():
        if "***Failed" in line or line.startswith("FAIL "):
            findings.append({
                "rule": "TEST-FAIL",
                "severity": "critical",
                "message": line.strip()[:300],
                "file": TESTS_DIR,
            })
        if len(findings) >= 10:
            break
    return findings


def _write_report(session: PipelineSession, **body) -> Path:
    out = _report_path(session)
    body.setdefault("step", "test-codegen")
    body.setdefault("agent", "小克")
    body.setdefault("session", session.name)
    body.setdefault("timestamp", datetime.now().isoformat())
    out.write_text(json.dumps(body, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    session.artifacts["test-codegen"] = str(out)
    return out


def step_test_codegen(session: PipelineSession) -> str:
    """Step: 生成 + 构建 + 运行 C 单元测试（SWE.4）。

    Raises
    ------
    PipelineStepError
        生成的测试无需求注解、构建/运行失败且修复轮次用尽，或 LLM 未产出
        任何测试文件 —— 这些情况都意味着 SWE.4 证据缺失，必须让门禁红。
    """
    project_dir = _project_dir(session)
    requirements = _requirements(session)
    scenarios = _scenarios(session)
    sources = _app_sources(project_dir)
    has_cmake = (project_dir / "CMakeLists.txt").is_file()

    skip_reason = ""
    if getattr(session, "mock_mode", None) is True:
        skip_reason = "mock mode — no real code to test"
    elif not has_cmake and not sources:
        skip_reason = "no root CMakeLists.txt and no C sources — C build not applicable"
    elif not sources:
        skip_reason = "no C sources under src/ — nothing to test"
    elif not requirements:
        skip_reason = "no requirement IDs parsed from spec — tests cannot be traced"
    elif (_existing_tests(project_dir) and _prior_report_passed(session)
          and (not scenarios or _system_tests(project_dir))
          and _coverage_gap(project_dir) is None):
        # 覆盖率缺口存在时不跳：测试通过≠门禁通过，必须补分支覆盖。
        skip_reason = ("tests/*.c already present and passing — keeping "
                       "existing suite (idempotent, no regeneration)")

    if skip_reason:
        path = _write_report(session, status="skipped", reason=skip_reason,
                             requirements=len(requirements),
                             sources=len(sources))
        print(f"  ⏭️  [test-codegen] 跳过: {skip_reason}")
        log.info("test-codegen skipped: %s", skip_reason)
        return str(path)

    # 有源码但没有构建系统（spec-first / 切片回灌工程）→ 补最小骨架，
    # 否则 cmake 无从配置，单元测试无法真正执行。
    if not has_cmake:
        _bootstrap_root_cmake(project_dir)

    # 已有测试（上一轮生成/返工后）：先原地重跑。返工修好实现后应在这里
    # 变绿，而不是重新生成一套"迁就实现"的测试。SPEC 含场景时还要求
    # SWE.6 系统级测试已存在，否则 test-qualification 会判 incomplete。
    existing = _existing_tests(project_dir)
    if existing and (not scenarios or _system_tests(project_dir)):
        print(f"  🔁 [test-codegen] 发现已有 {len(existing)} 个测试文件，先重跑...")
        ok, output = _build_and_run(project_dir)
        if ok:
            # 测试全绿不等于门禁能过：ASIL/QM 还要求分支覆盖达标。真跑
            # 2027-01-02：行覆盖 83%、分支 67.2%，覆盖率门禁在第 26 步硬失败，
            # 而 SWE.4 这一步却因"既有测试通过"直接收工 —— 缺口没有人补。
            # 先自己算一次覆盖率（不依赖可能缺失/过期的历史报告）。
            if _refresh_coverage(project_dir):
                # 一轮只补一个热点文件的未覆盖分支，补完重算再决定下一轮：
                # 一次要求覆盖 5 个文件时模型写出 298 行并被截断（实测）。
                for _ in range(3):
                    gap = _coverage_gap(project_dir)
                    if not gap:
                        break
                    added = _augment_branch_tests(session, project_dir, gap)
                    if not added:
                        break
                    ok, output = _build_and_run(project_dir)
                    if not ok:
                        break
                    if not _refresh_coverage(project_dir):
                        break
                    existing = _existing_tests(project_dir)
            else:
                log.warning("test-codegen: coverage refresh unavailable — "
                            "branch gap not evaluated")
        if ok:
            ids, unannotated = _annotation_coverage(existing)
            covered = {rid for rid, _ in requirements} & ids
            path = _write_report(
                session, status="passed", attempts=0,
                reason="re-ran existing suite",
                tests=[str(t.relative_to(project_dir)) for t in existing],
                requirements=[rid for rid, _ in requirements],
                covered_requirements=sorted(covered),
                unannotated=sorted(unannotated),
                build_output_tail=output[-2000:],
            )
            print(f"  ✅ [test-codegen] 既有测试全部通过 "
                  f"（覆盖 {len(covered)}/{len(requirements)} 条需求）")
            return str(path)

    print(f"  🧪 [test-codegen] 生成单元测试 "
          f"({len(requirements)} 条需求 / {len(sources)} 个源文件)...")

    from yuleosh.pipeline.stages import _call_llm

    headers = _header_texts(project_dir)
    harness = _harness_texts(project_dir)
    repair_note = ""
    # 保留已存在的单元测试：本次只补 SWE.6 系统级场景测试。
    tests: list[Path] = list(existing)
    last_output = ""
    # 返修轮只重写"真的失败"的文件（首轮为空 → 允许全量生成）。
    repair_only: list[Path] = []

    if not existing:
        # 首轮按需求分批生成：一次要 12 个 C 文件时模型必然写到一半被截断
        # （实测只剩 4 个文件落盘、其余丢失，随后每轮都在补残缺文件）。
        # 每批 ≤_REQ_BATCH 条需求，输出短、可解析；场景测试单独一批。
        batches = _batches(requirements)
        for index, batch in enumerate(batches):
            system_prompt, user_prompt = _build_prompt(
                session, batch, [], headers, harness, sources, "",
                batch_label=f"{index + 1}/{len(batches)}")
            result = _call_llm(
                session, system_prompt, user_prompt,
                max_tokens=resolve_max_tokens("test-codegen", 20000))
            content = (result or {}).get("content", "") \
                if isinstance(result, dict) else str(result or "")
            written = _write_test_files(project_dir, content)
            tests = _existing_tests(project_dir)
            print(f"  📦 [test-codegen] 需求批次 {index + 1}/{len(batches)}: "
                  f"{len(batch)} 条需求 → {len(written)} 个测试文件")
        if scenarios:
            system_prompt, user_prompt = _build_prompt(
                session, requirements, scenarios, headers, harness, sources, "",
                scenario_only=True)
            result = _call_llm(
                session, system_prompt, user_prompt,
                max_tokens=resolve_max_tokens("test-codegen", 20000))
            content = (result or {}).get("content", "") \
                if isinstance(result, dict) else str(result or "")
            written = _write_test_files(project_dir, content)
            tests = _existing_tests(project_dir)
            print(f"  📦 [test-codegen] 场景批次: {len(scenarios)} 个场景 → "
                  f"{len(written)} 个系统级测试")

    for attempt in range(MAX_REPAIR_ROUNDS + 1):
        # 返修轮**一次只修一个**文件：一次要求输出多个文件时模型常写到一半被
        # 截断（实测同一份 `tests/system/xxx.c` 连挂两轮，`ScmPwr_Task(1U`
        # 括号都没闭合）。单文件输出短、可控，且强制聚焦到真正的失败点。
        # 第 0 轮只构建验证（首轮测试刚生成完），失败后再算"该修哪个文件"。
        repairing = repair_only[:1]
        if repairing:
            system_prompt, user_prompt = _build_prompt(
                session, requirements, scenarios, headers, harness, sources,
                repair_note, repair_only=repairing)
            result = _call_llm(
                session, system_prompt, user_prompt,
                max_tokens=resolve_max_tokens("test-codegen", 20000))
            content = (result or {}).get("content", "") \
                if isinstance(result, dict) else str(result or "")
            written = _write_test_files(project_dir, content,
                                        allowed=set(repairing))
            if not written:
                rel = repairing[0].relative_to(project_dir).as_posix()
                repair_note = (
                    f"Your output contained no parseable `### FILE: {rel}` "
                    "block — it was likely truncated. Emit exactly ONE "
                    "complete file, ending with a closing brace.")
                continue
            tests = sorted(set(tests) | set(written))

        if not tests:
            raise PipelineStepError(
                "test-codegen: no parseable `tests/**/*.c` output from the "
                "model — SWE.4 evidence cannot be produced")

        _write_tests_cmake(project_dir, tests, sources)
        root = project_dir / "CMakeLists.txt"
        text = root.read_text(encoding="utf-8", errors="replace")
        new_text = _ensure_test_wiring(_ensure_coverage_option(text))
        if new_text != text:
            root.write_text(new_text, encoding="utf-8")

        ok, last_output = _build_and_run(project_dir)
        ids, unannotated = _annotation_coverage(tests)
        if not ids:
            raise PipelineStepError(
                "test-codegen: generated tests carry no '@req' annotation — "
                "SWE.4 traceability missing (refusing untraceable tests)")
        if ok:
            covered = {rid for rid, _ in requirements} & ids
            path = _write_report(
                session, status="passed", attempts=attempt + 1,
                tests=[str(t.relative_to(project_dir)) for t in tests],
                requirements=[rid for rid, _ in requirements],
                covered_requirements=sorted(covered),
                unannotated=sorted(unannotated),
                build_output_tail=last_output[-2000:],
            )
            print(f"  ✅ [test-codegen] {len(tests)} 个测试文件构建并通过 "
                  f"ctest（覆盖 {len(covered)}/{len(requirements)} 条需求）")
            return str(path)

        repair_note = last_output
        repair_only = _failed_test_files(project_dir, last_output)
        log.warning("test-codegen attempt %d failed: %s", attempt + 1,
                    last_output[-800:])

    path = _write_report(
        session, status="failed", attempts=MAX_REPAIR_ROUNDS + 1,
        tests=[str(t.relative_to(project_dir)) for t in tests],
        requirements=[rid for rid, _ in requirements],
        findings=_failed_test_findings(last_output),
        build_output_tail=last_output[-3000:],
    )
    print("  ❌ [test-codegen] 生成的测试仍无法构建/通过 — SWE.4 证据缺失")
    raise PipelineStepError(
        "test-codegen: generated tests do not build or pass after "
        f"{MAX_REPAIR_ROUNDS + 1} attempts; see {path}")
