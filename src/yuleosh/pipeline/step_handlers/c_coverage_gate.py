#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
C Coverage Gate — end-to-end C code coverage verification for yuleOSH pipelines.

Ensures the yuleASR project:
  1. Compiles with cmake -DENABLE_COVERAGE=ON
  2. Runs tests via ctest + gcovr
  3. Validates coverage against c_fail_under threshold using check_coverage_gate.py

Registered as pipeline step ``c-coverage-gate`` for L2 pipeline layer.

Usage::

    from yuleosh.pipeline.step_handlers.c_coverage_gate import coverage_gate_step

    result_path = coverage_gate_step(session)
"""

import json
import logging
import os
import shutil
import subprocess
from yuleosh.pipeline.safe_run import safe_subprocess_run
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from yuleosh.pipeline.session import PipelineSession, PipelineStepError

log = logging.getLogger("pipeline.step_handlers.c_coverage_gate")


def _gcovr_cmd_prefix() -> list[str]:
    """定位 gcovr：PATH 上没有时退回当前解释器的 ``-m gcovr``。

    2027-01-02 真跑：``pip install gcovr`` 后可执行文件在 venv/bin，不在 CI 的
    PATH 上，裸 ``gcovr`` 直接 "No such file" → c-coverage-gate 硬失败 →
    qemu-verify 中断整条流水线（覆盖率门禁根本没跑）。
    """
    exe = shutil.which("gcovr")
    if exe:
        return [exe]
    try:
        import gcovr  # noqa: F401

        return [sys.executable, "-m", "gcovr"]
    except ImportError:
        return ["gcovr"]


def _resolve_coverage_project_dir(session: PipelineSession) -> str:
    """Resolve the C project directory for the coverage gate.

    Derived from ``session.spec_path``, which is authoritative: a spec under
    ``<project>/docs/spec.md`` (or ``specs/``) means ``<project>``, while a spec
    sitting directly at the project root (``<project>/spec.md``) is already in
    the project directory and must not be walked up again — doing so lands on
    the project's *parent* and makes the gate look for ``CMakeLists.txt``
    outside the project.  Falls back to the legacy heuristic
    (``session_dir/../..`` = project) for sessions without a spec path.
    """
    spec = getattr(session, "spec_path", None)
    if spec:
        spec_dir = Path(spec).resolve().parent
        if spec_dir.name.lower() in ("docs", "doc", "specs", "spec"):
            return str(spec_dir.parent)
        return str(spec_dir)
    sd = getattr(session, "session_dir", None)
    if sd:
        return str(Path(sd).parent.parent.parent)
    return os.getcwd()


def _git_commit_short(project_dir: str) -> str:
    """Return the short git commit hash of the project (fallback 'unknown')."""
    try:
        proc = safe_subprocess_run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
            cwd=project_dir,
        )
        if proc.returncode == 0:
            return proc.stdout.strip() or "unknown"
    except Exception:
        pass
    return "unknown"


def _has_c_sources(project_dir: str) -> bool:
    """项目是否含**已部署**的 C/C++ 源码。

    2026-08-21 B dogfood: c-coverage-gate 对 Python 项目直接跑 cmake build
    失败 → 必须与 qemu-run (无 .elf skip) / autosar (无 .c/.cpp skip) 同
    模式: 无 C 源码时记录 skipped 报告而非报错。

    2026-11-16 (AUD-ASPICE-001 F-01): 排除 ``artifacts/``。codegen 暂存区里
    的 .c 文件在部署被护栏拒绝后**并不是工程代码**，却让本函数误判"有源码"，
    随后在无 CMakeLists.txt 的工程根跑 cmake → hard-fail 拖垮整条流水线。
    """
    root = Path(project_dir)
    if not root.is_dir():
        return False
    _SKIP_DIRS = {"third_party", "build", ".git", "__pycache__",
                  ".osh", ".venv", "venv", "node_modules",
                  "artifacts", "cmake-build-coverage", "cmake-build-unit"}
    _C_EXTS = (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp")
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for fn in filenames:
            if fn.endswith(_C_EXTS):
                return True
    return False


def _has_build_definition(project_dir: str) -> bool:
    """工程根是否有覆盖率构建定义（CMakeLists.txt）。

    覆盖率门禁只能测「按工程构建系统真实构建出来的代码」。没有构建定义时
    无法产出覆盖率证据 —— 这时必须记 skipped（gate_passed=False），而不是
    hard-fail 中断流水线（AUD-ASPICE-001 F-01）。
    """
    return (Path(project_dir) / "CMakeLists.txt").is_file()


def coverage_gate_step(session: PipelineSession) -> str:
    """Run C coverage pipeline verification end-to-end.

    Workflow:
      1. Check for coverage-enabled build or rebuild with ENABLE_COVERAGE=ON
      2. Run ctest for test execution
      3. Run gcovr to generate coverage JSON report
      4. Call check_coverage_gate.py to validate against thresholds
      5. Generate structured result report

    Parameters
    ----------
    session : PipelineSession
        Active pipeline session with project_dir context.

    Returns
    -------
    str
        Path to the coverage gate result JSON file.

    Raises
    ------
    PipelineStepError
        If coverage gate blocks the pipeline (line rate < c_fail_under).
    """
    project_dir = _resolve_coverage_project_dir(session)
    log.info("C Coverage Gate: project_dir=%s", project_dir)

    # ── Mock mode: skip real gate ──────────────────────────────────
    # In --mock runs the LLM emits placeholder code; a coverage build of
    # that code would fail and produce a false P0 block. Record a SKIPPED
    # report and pass. Strict `is True` keeps MagicMock sessions honest.
    if getattr(session, "mock_mode", None) is True:
        log.info("⏭️  C Coverage Gate skipped — mock mode (no real code to measure)")
        results = {
            "session": session.name,
            "step": "c-coverage-gate",
            "timestamp": datetime.now().isoformat(),
            "project_dir": project_dir,
            "phases": {},
            # 假绿修复 (2026-08-07)：mock 报告不再伪装 gate_passed=True。
            # 覆盖率门禁报告是证据产物，mock 未做真实构建/测量 → gate_passed=False，
            # 下游不得把 mock 产物当"覆盖率门禁通过"证据。
            "gate_passed": False,
            "skipped": True,
            "reason": "mock mode — LLM outputs are placeholders, no real code to measure",
            "c_fail_under": 70,
            "line_rate": 0.0,
            "branch_rate": 0.0,
            "errors": [],
            "warnings": ["Mock mode — coverage gate skipped (no real build artifacts)"],
        }
        log.info("C Coverage Gate skipped (mock mode)")
        print("  ⏭️  [小克] C 覆盖率门禁跳过 (mock 模式，无真实构建产物)")
        return _write_results(session, results)

    # ── 无 C/C++ 源码项目 (Python 等): C coverage 不适用, 记录 skipped ──
    # 2026-08-21 B dogfood: Python 项目无 CMakeLists.txt, cmake build 必然失败
    # → 与 qemu-run/autosar 同模式 skip, 不阻断 pipeline (Python coverage 由
    # ci/stages/test.py 的 coverage stage 单独处理)
    # 2026-11-16 (AUD-ASPICE-001 F-01): 有源码但无构建定义时同样 skip ——
    # 覆盖率门禁不能因为「测不了」而 hard-fail 整条流水线；同时 gate_passed
    # 保持 False，避免把"没测"伪装成"通过"。
    skip_reason = ""
    if not _has_c_sources(project_dir):
        skip_reason = "No deployed C/C++ sources — C coverage gate not applicable"
    elif not _has_build_definition(project_dir):
        skip_reason = ("No CMakeLists.txt at project root — coverage build "
                       "definition missing; coverage evidence not produced")
    if skip_reason:
        log.info("⏭️  C Coverage Gate skipped — %s", skip_reason)
        results = {
            "session": session.name,
            "step": "c-coverage-gate",
            "timestamp": datetime.now().isoformat(),
            "project_dir": project_dir,
            "phases": {},
            "gate_passed": False,
            "skipped": True,
            "reason": skip_reason,
            "c_fail_under": 70,
            "line_rate": 0.0,
            "branch_rate": 0.0,
            "errors": [],
            "warnings": [skip_reason],
        }
        log.info("C Coverage Gate skipped (%s)", skip_reason)
        print(f"  ⏭️  [小克] C 覆盖率门禁跳过 ({skip_reason})")
        return _write_results(session, results)

    results = {
        "session": session.name,
        "step": "c-coverage-gate",
        "timestamp": datetime.now().isoformat(),
        "project_dir": project_dir,
        "phases": {},
        "gate_passed": False,
        "c_fail_under": 70,
        "line_rate": 0.0,
        "branch_rate": 0.0,
        "errors": [],
        "warnings": [],
    }

    try:
        # Phase 1: Build with coverage enabled
        results["phases"]["build"] = _phase_build_coverage(project_dir, results)

        if not results["phases"]["build"]["success"]:
            results["errors"].append("Coverage build failed")
            _write_results(session, results)
            raise PipelineStepError("C coverage: build phase failed")

        # Phase 2: Run tests to generate .gcda files
        results["phases"]["test"] = _phase_run_tests(project_dir, results)

        if not results["phases"]["test"]["success"]:
            results["warnings"].append("Some tests failed — coverage data may be incomplete")

        # Phase 3: Generate coverage report via gcovr
        results["phases"]["gcovr"] = _phase_run_gcovr(project_dir, results)

        if not results["phases"]["gcovr"]["success"]:
            results["errors"].append("gcovr coverage report generation failed")
            _write_results(session, results)
            raise PipelineStepError("C coverage: gcovr phase failed")

        # Phase 4: Validate coverage gate via check_coverage_gate.py
        results["phases"]["gate"] = _phase_check_gate(project_dir, results)

        all_ok = all(
            results["phases"][p].get("success", False)
            for p in results["phases"]
        )

        # AUD-ASPICE-001 NC-06: ASIL 分级硬门禁（行/分支双阈值）
        _asil = _asil_level(project_dir)
        _min_line, _min_branch = _asil_policy(project_dir)
        results["asil_level"] = _asil
        results["min_line_rate"] = _min_line
        results["min_branch_rate"] = _min_branch
        _line = float(results.get("line_rate") or 0.0)
        _branch = float(results.get("branch_rate") or 0.0)
        if _line > 0 or _branch > 0:
            if _line < _min_line or _branch < _min_branch:
                results["errors"].append(
                    f"ASIL {_asil} coverage below threshold: "
                    f"line {_line}%/{_min_line}%, branch {_branch}%/{_min_branch}%")
                all_ok = False
        elif _asil != "QM":
            results["errors"].append(
                f"ASIL {_asil} requires coverage evidence, but none was produced")
            all_ok = False

        results["gate_passed"] = all_ok

        if not all_ok:
            _write_results(session, results)
            errors = [e for p in results["phases"].values() if p.get("error") for e in [p["error"]]]
            raise PipelineStepError(f"C coverage gate: {', '.join(errors) if errors else 'gate failed'}")

        log.info("C Coverage Gate PASSED: line_rate=%.1f%%", results.get("line_rate", 0))
        return _write_results(session, results)

    except PipelineStepError:
        _write_results(session, results)
        raise
    except Exception as e:
        log.error("C Coverage Gate unexpected error: %s", e)
        results["errors"].append(str(e))
        _write_results(session, results)
        raise PipelineStepError(f"C coverage gate failed: {e}")


# ── Phase helpers ──


def _coverage_build_stale(project_dir: Path, coverage_build_dir: Path) -> bool:
    """True if any src/tests file is newer than the newest coverage object.

    The "existing coverage build" shortcut silently measures stale gcno/gcda
    after codegen-deploy replaces src/ — mixed old/new coverage data also
    breaks gcovr's gcda↔gcno merge.  Rebuild fresh whenever sources moved.
    """
    newest_obj = 0.0
    for f in coverage_build_dir.rglob("*.gcno"):
        try:
            newest_obj = max(newest_obj, f.stat().st_mtime)
        except OSError:
            continue
    if newest_obj == 0.0:
        return True
    # 2026-11-16 真跑复盘: CMakeLists 自身变更（例如 test-codegen 注入
    # ENABLE_COVERAGE / add_subdirectory(tests)）也必须触发重建。否则
    # "Existing coverage build found" 会复用未插桩的旧对象 → gcda 里
    # 没有分支数据 → branch_rate 恒 0。
    roots = [project_dir / "src", project_dir / "tests"]
    for cmake_file in ("CMakeLists.txt",):
        probe = project_dir / cmake_file
        if probe.is_file():
            try:
                if probe.stat().st_mtime > newest_obj:
                    return True
            except OSError:
                pass
    for root in roots:
        if not root.exists():
            continue
        for src_file in root.rglob("*"):
            if not src_file.is_file():
                continue
            if src_file.suffix in {".c", ".h", ".txt", ".cmake"}:
                try:
                    if src_file.stat().st_mtime > newest_obj:
                        return True
                except OSError:
                    continue
    return False


def _phase_build_coverage(project_dir: str, results: dict) -> dict:
    """Phase 1: Build with coverage enabled.

    Checks for an existing coverage build, or creates one with
    cmake -DENABLE_COVERAGE=ON.
    """
    build_dir = Path(project_dir) / "build"
    coverage_build_dir = Path(project_dir) / "cmake-build-coverage"

    # Check if coverage build already exists
    if coverage_build_dir.exists():
        gcda_files = list(coverage_build_dir.rglob("*.gcda")) + \
                     list(coverage_build_dir.rglob("*.gcno"))
        if gcda_files:
            if _coverage_build_stale(Path(project_dir), coverage_build_dir):
                log.info("Coverage build stale (src/tests changed) — rebuilding fresh")
                shutil.rmtree(coverage_build_dir, ignore_errors=True)
            else:
                log.info("Coverage build found: %s (%d gcda/gcno files)",
                         coverage_build_dir, len(gcda_files))
                results["c_fail_under"] = _get_fail_under(project_dir)
                return {
                    "success": True,
                    "build_dir": str(coverage_build_dir),
                    "note": "Existing coverage build found",
                    "gcno_count": len(gcda_files),
                }

    # Try to detect/use existing build
    if build_dir.exists():
        gcda_files = list(build_dir.rglob("*.gcda")) + list(build_dir.rglob("*.gcno"))
        if gcda_files:
            log.info("Using existing build dir with coverage data: %s", build_dir)
            results["c_fail_under"] = _get_fail_under(project_dir)
            return {
                "success": True,
                "build_dir": str(build_dir),
                "note": "Using existing build",
                "gcno_count": len(gcda_files),
            }

    # Attempt cmake build with ENABLE_COVERAGE=ON
    cd = str(coverage_build_dir)
    try:
        log.info("Building with ENABLE_COVERAGE=ON in %s...", cd)
        cmake_cmd = [
            "cmake", "-S", project_dir, "-B", cd,
            "-DENABLE_COVERAGE=ON",
            "-DCMAKE_BUILD_TYPE=Debug",
        ]
        cmake_result = safe_subprocess_run(cmake_cmd, capture_output=True, text=True,
                                      timeout=120, cwd=project_dir, check=False)

        # 2026-08-14 (headlamp dogfood #3): cmake configure 失败 (如 CMakeLists
        # 引用缺失源文件) 时必须显式失败并带出 configure 错误 — 之前裸 build
        # 报 "Makefile: No such file" 掩盖了真正根因。
        if cmake_result.returncode != 0:
            return {
                "success": False,
                "build_dir": cd,
                "error": "CMake configure failed",
                "stdout": cmake_result.stdout[-1000:],
                "stderr": cmake_result.stderr[-1000:],
            }

        # Build
        build_cmd = ["cmake", "--build", cd, "-j4"]
        build_result = safe_subprocess_run(build_cmd, capture_output=True, text=True,
                                       timeout=300, cwd=project_dir, check=False)

        if build_result.returncode != 0:
            return {
                "success": False,
                "build_dir": cd,
                "error": f"Build failed (rc={build_result.returncode})",
                "stdout": build_result.stdout[-1000:],
                "stderr": build_result.stderr[-1000:],
            }

        results["c_fail_under"] = _get_fail_under(project_dir)
        return {
            "success": True,
            "build_dir": cd,
            "note": "Fresh coverage build",
        }

    except subprocess.TimeoutExpired:
        return {"success": False, "build_dir": cd, "error": "Build timed out (300s)"}
    except FileNotFoundError as e:
        return {"success": False, "build_dir": cd, "error": f"CMake not found: {e}"}
    except Exception as e:
        return {"success": False, "build_dir": cd, "error": str(e)}


def _phase_run_tests(project_dir: str, results: dict) -> dict:
    """Phase 2: Run tests to generate .gcda files.

    Runs ctest in the coverage build directory.
    Falls back to running pytest/tests directly if no ctest.
    """
    build_dir = results.get("phases", {}).get("build", {}).get("build_dir", "")

    if not build_dir or not Path(build_dir).exists():
        return {"success": False, "error": "No build directory from phase 1"}

    # Try ctest first
    try:
        log.info("Running ctest in %s...", build_dir)
        ctest_result = safe_subprocess_run(
            ["ctest", "--output-on-failure", "-j4"],
            capture_output=True, text=True,
            timeout=300, cwd=build_dir, check=False,
        )
        if ctest_result.returncode == 0:
            return {
                "success": True,
                "method": "ctest",
                "stdout": ctest_result.stdout[-1000:],
            }
        else:
            log.warning("ctest returned %d, coverage may be partial", ctest_result.returncode)

            # Even if some tests fail, gcda files may still exist
            gcda_files = list(Path(build_dir).rglob("*.gcda"))
            if gcda_files:
                return {
                    "success": True,
                    "method": "ctest_partial",
                    "warning": f"ctest returned {ctest_result.returncode} but {len(gcda_files)} .gcda files found",
                    "stdout": ctest_result.stdout[-1000:],
                }

            return {
                "success": False,
                "method": "ctest",
                "error": f"ctest failed (rc={ctest_result.returncode})",
                "stdout": ctest_result.stdout[-1000:],
                "stderr": ctest_result.stderr[-500:],
            }

    except FileNotFoundError:
        # No ctest found — fall back to pytest
        log.info("ctest not found, trying pytest...")
        try:
            pytest_result = safe_subprocess_run(
                [sys.executable, "-m", "pytest", "-x", "--tb=short", "-q"],
                capture_output=True, text=True,
                timeout=120, cwd=project_dir,
            )
            return {
                "success": pytest_result.returncode == 0,
                "method": "pytest",
                "stdout": pytest_result.stdout[-1000:] if pytest_result.stdout else "",
            }
        except Exception as e:
            return {"success": False, "method": "fallback", "error": str(e)}

    except subprocess.TimeoutExpired:
        return {"success": False, "method": "ctest", "error": "ctest timed out (300s)"}

    except Exception as e:
        return {"success": False, "method": "ctest", "error": str(e)}


def _phase_run_gcovr(project_dir: str, results: dict) -> dict:
    """Phase 3: Generate coverage JSON report using gcovr.

    Searches for .gcda files in build directory and runs gcovr
    to produce a structured JSON report.
    """
    build_dir = results.get("phases", {}).get("build", {}).get("build_dir", "")
    reports_dir = Path(project_dir) / ".yuleosh" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / "c-coverage.json"

    if not build_dir or not Path(build_dir).exists():
        # Fallback: try running the existing coverage script
        for script_name in ["tools/run_c_coverage.sh", "tools/rebuild_coverage.sh"]:
            script_path = Path(project_dir) / script_name
            if script_path.exists():
                try:
                    log.info("Running %s...", script_name)
                    result = safe_subprocess_run(
                        ["bash", str(script_path)],
                        capture_output=True, text=True,
                        timeout=600, cwd=project_dir,
                    )
                    if result.returncode == 0 and json_path.exists():
                        return {"success": True, "method": script_name,
                                "json_path": str(json_path),
                                "stdout": result.stdout[-500:]}
                except Exception as e:
                    log.warning("Script %s failed: %s", script_name, e)

        return {"success": False, "error": "No build dir available for gcovr"}

    # Use yuleOSH's built-in coverage generator
    try:
        from yuleosh.ci.gcov_coverage import generate_c_coverage_report
        generated = generate_c_coverage_report(build_dir=build_dir)
        if generated and Path(generated).exists():
            return {"success": True, "method": "yuleosh_gcov_coverage",
                    "json_path": str(generated)}
    except (ImportError, Exception) as e:
        log.info("yuleosh gcov_coverage fallback: %s", e)

    # Direct gcovr invocation
    try:
        # Find source and object directories
        src_dirs = [str(build_dir)]
        for root, dirs, _ in os.walk(build_dir):
            if "CMakeFiles" in dirs or any(f.endswith(".dir") for f in dirs):
                src_dirs.append(root)

        gcovr_cmd = [
            *_gcovr_cmd_prefix(),
            "--root", project_dir,
            "--object-directory", build_dir,
            "--filter", "src/.*",
            "--exclude", "tests/.*",
            "--exclude", "third_party/.*",
            # 主机仿真桩不是产品代码（HOST_SIM 下的 GPIO/时钟替身），
            # 计入覆盖率只会稀释真实模块指标（2026-11-16 真跑: led_blink
            # 90.9% 被 hal_host 28 行拖到 92.1%，分支 75% 被拖到 62.5%）。
            "--exclude", ".*[_-]host\\.c",
            "--exclude", ".*[_-]host\\.h",
            "--json", str(json_path),
            "--json-pretty",
            # AUD-ASPICE-001 NC-06 真跑复盘（2026-11-16）: 不带 --branch 时
            # gcovr 不输出 branch data，branch_rate 恒为 0.0 → ASIL 双阈值
            # 永远判红（行 92.1% 却被分支 0% 拖死）。必须显式开启分支统计。
            "--branch",
            "--exclude-unreachable-branches",
            "--gcov-ignore-errors=source_not_found",
        ]

        log.info("Running gcovr...")
        gcovr_result = safe_subprocess_run(
            gcovr_cmd, capture_output=True, text=True,
            timeout=120, cwd=project_dir, check=False,
        )

        if json_path.exists() and json_path.stat().st_size > 50:
            return {
                "success": True,
                "method": "gcovr",
                "json_path": str(json_path),
                "stdout": gcovr_result.stdout[-500:],
            }

        # Try without filter for broader coverage
        gcovr_cmd.remove("--filter")
        gcovr_cmd.remove("src/.*")
        gcovr_cmd.extend(["--filter", ".*"])

        gcovr_result2 = safe_subprocess_run(
            gcovr_cmd, capture_output=True, text=True,
            timeout=120, cwd=project_dir, check=False,
        )

        if json_path.exists():
            return {
                "success": True,
                "method": "gcovr_broad",
                "json_path": str(json_path),
                "stdout": gcovr_result2.stdout[-500:],
            }

        return {"success": False, "error": "gcovr produced no output file",
                "stdout": (gcovr_result.stdout + gcovr_result2.stdout)[-1000:]}

    except FileNotFoundError:
        return {"success": False, "error": "gcovr not installed"}
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "gcovr timed out (120s)"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _phase_check_gate(project_dir: str, results: dict) -> dict:
    """Phase 4: Validate coverage against gate threshold.

    Calls check_coverage_gate.py from yuleASR tools or the yuleOSH
    check_coverage_gate logic directly.
    """
    # Try yuleASR's check_coverage_gate.py first
    for gate_path in [
        Path(project_dir) / "tools" / "check_coverage_gate.py",
        Path(project_dir) / "tools" / "check_coverage_gate.py",
    ]:
        if gate_path.exists():
            try:
                log.info("Running %s...", gate_path)
                result = safe_subprocess_run(
                    [sys.executable, str(gate_path)],
                    capture_output=True, text=True,
                    timeout=60, cwd=project_dir, check=False,
                )
                passed = result.returncode == 0
                # Parse line and branch rates from output
                line_rate = 0.0
                branch_rate = 0.0
                for line in result.stdout.split("\n"):
                    if "Lines:" in line or "line" in line.lower() and "%" in line:
                        import re
                        m = re.search(r'([\d.]+)%', line)
                        if m:
                            line_rate = float(m.group(1))
                    if "Branches:" in line or "branch" in line.lower() and "%" in line:
                        m = re.search(r'([\d.]+)%', line)
                        if m:
                            branch_rate = float(m.group(1))
                results["line_rate"] = line_rate
                results["branch_rate"] = branch_rate
                return {
                    "success": passed,
                    "method": str(gate_path),
                    "line_rate": line_rate,
                    "branch_rate": branch_rate,
                    "stdout": result.stdout[-1000:],
                    "error": result.stderr[-500:] if not passed else None,
                }
            except Exception as e:
                log.warning("Coverage gate script failed: %s", e)
            break  # Only try the first found

    # Fallback: use yuleOSH's built-in C coverage gate check
    try:
        from yuleosh.ci.stages import run_c_coverage_check
        from yuleosh.ci.result import CIResult

        ci = CIResult(layer=2, commit_hash=_git_commit_short(project_dir))
        success = run_c_coverage_check(project_dir, ci)

        # Extract line rate from CI result
        # 2026-08-16 记录 bug 修复：CIResult.add_stage 写入的字段是 "name"，
        # 旧代码用 stage.get("key") 永远匹配不到 → line_rate 恒 0.0（判定对、
        # 记录错，污染证据/趋势）。另加 c-coverage.json 回读兜底，禁止
        # 解析失败时默认 0.0 静默写入。
        stages = getattr(ci, "stages", [])
        line_rate = 0.0
        branch_rate = 0.0
        c_fail_under = 70
        for stage in stages:
            if stage.get("name") == "c-coverage-gate":
                detail = stage.get("detail", "")
                import re
                m = re.search(r'line_rate=([\d.]+)', detail)
                if m:
                    line_rate = float(m.group(1))
                    branch_m = re.search(r'branch_rate=([\d.]+)', detail)
                    if branch_m:
                        branch_rate = float(branch_m.group(1))
                break

        if line_rate == 0.0 or branch_rate == 0.0:
            # 回读真实报告（禁止默认 0.0 污染证据）。2026-11-16 真跑:
            # stage detail 只带 line_rate → branch_rate 丢成 0.0，ASIL 双阈值
            # 误判"分支覆盖不足"。line/branch 任一缺失都回读报告补齐。
            report_path = Path(project_dir) / ".yuleosh" / "reports" / "c-coverage.json"
            try:
                if report_path.exists():
                    with open(report_path, encoding="utf-8") as f:
                        report_data = json.load(f)
                    rl = report_data.get("line_rate")
                    if isinstance(rl, (int, float)) and rl > 0:
                        line_rate = round(float(rl), 2)
                    br = report_data.get("branch_rate")
                    if isinstance(br, (int, float)) and br > 0:
                        branch_rate = round(float(br), 2)
                    elif branch_rate == 0.0:
                        # gcovr JSON 无根级 branch_rate：从
                        # files[].lines[].branches[] 直接汇总（与 CI 阶段
                        # 同一算法）。缺数据时保持 0.0 —— 由门禁判红，绝不
                        # 默认"通过"。
                        found = hit = 0
                        for f_entry in report_data.get("files", []) or []:
                            if not isinstance(f_entry, dict):
                                continue
                            for ln in f_entry.get("lines", []) or []:
                                if not isinstance(ln, dict):
                                    continue
                                for b in ln.get("branches", []) or []:
                                    found += 1
                                    if isinstance(b, dict) and b.get("count", 0) > 0:
                                        hit += 1
                        if found:
                            branch_rate = round(100.0 * hit / found, 2)
                    log.warning(
                        "c-coverage-gate record: stage detail unparsable, "
                        "fell back to report values line_rate=%s branch_rate=%s",
                        line_rate, branch_rate,
                    )
            except (OSError, json.JSONDecodeError) as e:
                log.warning("c-coverage-gate record fallback failed: %s", e)

        results["line_rate"] = line_rate
        results["branch_rate"] = branch_rate
        return {
            "success": success,
            "method": "yuleosh_ci_c_coverage_check",
            "line_rate": line_rate,
            "branch_rate": branch_rate,
        }
    except ImportError as e:
        return {"success": False, "error": f"yuleOSH CI module not available: {e}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _get_fail_under(project_dir: str) -> int:
    """Read c_fail_under from project configuration.

    Checks .yuleosh/ci-config.yaml and .yuleosh.yaml.
    ASIL 未显式配置覆盖率阈值时，按 ASIL 等级取默认行覆盖率阈值
    （AUD-ASPICE-001 NC-06：SDD §4.2(3) QM 80 / ASIL-A 100 / ASIL-B+ 100）。
    """
    for config_path in [
        Path(project_dir) / ".yuleosh" / "ci-config.yaml",
        Path(project_dir) / ".yuleosh.yaml",
    ]:
        if config_path.exists():
            try:
                import yaml
                raw = yaml.safe_load(config_path.read_text())
                if not raw:
                    continue
                # Check coverage.c_fail_under
                coverage = raw.get("coverage", {})
                if isinstance(coverage, dict) and "c_fail_under" in coverage:
                    return int(coverage["c_fail_under"])
                # Check ci-config style
                ci = raw.get("ci", {})
                if isinstance(ci, dict):
                    cov = ci.get("coverage", {})
                    if isinstance(cov, dict) and "c_fail_under" in cov:
                        return int(cov["c_fail_under"])
            except Exception:
                continue
    return int(_asil_policy(project_dir)[0])


#: ASIL → (行覆盖率下限, 分支覆盖率下限)，来源 SDD §4.2(3)
_ASIL_POLICY: dict[str, tuple[float, float]] = {
    "QM": (80.0, 70.0),
    "ASIL-A": (100.0, 90.0),
    "ASIL-B": (100.0, 100.0),
    "ASIL-C": (100.0, 100.0),
    "ASIL-D": (100.0, 100.0),
}


def _asil_level(project_dir: str) -> str:
    """解析 ASIL 等级：环境变量 > .yuleosh.yaml > 默认 QM。"""
    raw = os.environ.get("OSH_ASIL_LEVEL", "").strip().upper()
    if not raw:
        for name in (".yuleosh.yaml", ".yuleosh/ci-config.yaml"):
            cfg = Path(project_dir) / name
            if not cfg.is_file():
                continue
            try:
                import yaml
                data = yaml.safe_load(cfg.read_text()) or {}
                raw = str(
                    data.get("asil_level")
                    or (data.get("project") or {}).get("asil_level")
                    or (data.get("safety") or {}).get("asil_level")
                    or ""
                ).strip().upper()
            except Exception:
                continue
            if raw:
                break
    raw = raw.replace("_", "-")
    if raw in ("A", "B", "C", "D"):
        raw = f"ASIL-{raw}"
    return raw if raw in _ASIL_POLICY else "QM"


def _asil_policy(project_dir: str) -> tuple[float, float]:
    return _ASIL_POLICY[_asil_level(project_dir)]


def _write_results(session: PipelineSession, results: dict) -> str:
    """Write coverage gate results to session output file."""
    out_path = session.session_dir / "c-coverage-gate.json"
    out_path.write_text(json.dumps(results, indent=2, default=str))
    return str(out_path)
