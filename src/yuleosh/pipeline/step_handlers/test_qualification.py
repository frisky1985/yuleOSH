#!/usr/bin/env python3

# @req SWR-001.2
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
Step (SWE.6): 小明 — 合格性测试。

系统级端到端测试，验证 spec 中定义的 GIVEN/WHEN/THEN 场景。
包含三个子阶段：
1. 需求覆盖检查 (场景→测试用例)
2. 系统级测试执行 (E2E 场景)
3. 验收判定 (通过/失败/未覆盖)

This step is the final gate before release. It confirms that all
specified scenarios pass end-to-end on the target or in simulation.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from yuleosh.pipeline.session import PipelineSession, PipelineStepError
from yuleosh.pipeline.safe_run import run_captured
from yuleosh.pipeline.stages import timed_step, _call_llm, _parse_spec

log = logging.getLogger("pipeline.step_handlers.test_qualification")

__all__ = ["step_test_qualification"]


def _record_step_verdict(session, verdict: str, artifact_paths: list) -> None:
    """Write step.verdict audit event non-fatally (Q1)."""
    try:
        import hashlib as _hl
        import os as _os
        from yuleosh.audit.model import AuditLog

        def _sha256(p: str) -> str:
            h = _hl.sha256()
            try:
                with open(p, "rb") as f:
                    for chunk in iter(lambda: f.read(65536), b""):
                        h.update(chunk)
            except OSError:
                return ""
            return h.hexdigest()

        artifact_hashes = {
            _os.path.basename(p): _sha256(p)
            for p in artifact_paths if p
        }
        audit_root = _os.environ.get("YULEOSH_AUDIT_ROOT")
        audit_log = AuditLog(data_root=audit_root)
        session_id = getattr(session, "name", "") or getattr(session, "session_id", "")
        audit_log.record(
            actor="system",
            action="step.verdict",
            target="step:test-qualification",
            tenant="",
            detail={
                "step": "test-qualification",
                "session_id": session_id,
                "verdict": verdict,
                "artifact_hashes": artifact_hashes,
            },
        )
    except Exception as _e:
        log.warning("_record_step_verdict failed (non-fatal): %s", _e)

# ── Scenario data model ─────────────────────────────────────────────────


class Scenario:
    """A GIVEN/WHEN/THEN scenario parsed from the spec."""

    def __init__(self, raw: str):
        self.raw = raw
        self.given: list[str] = []
        self.when: str = ""
        self.then: list[str] = []
        self._parse()

    def _parse(self):
        current_section = None
        for line in self.raw.split("\n"):
            stripped = line.strip()
            if stripped.upper().startswith("GIVEN"):
                current_section = "given"
                # rest of line after GIVEN
                rest = stripped[5:].strip().lstrip(":").strip()
                if rest:
                    self.given.append(rest)
            elif stripped.upper().startswith("WHEN"):
                current_section = "when"
                rest = stripped[4:].strip().lstrip(":").strip()
                self.when = rest
            elif stripped.upper().startswith("THEN"):
                current_section = "then"
                rest = stripped[4:].strip().lstrip(":").strip()
                if rest:
                    self.then.append(rest)
            elif current_section == "given" and stripped:
                self.given.append(stripped)
            elif current_section == "then" and stripped:
                self.then.append(stripped)
            elif current_section == "when" and not self.when and stripped:
                self.when = stripped

    @property
    def name(self) -> str:
        """Derive a readable name from the raw scenario.

        2027-01-02: 旧实现把非 ASCII 字符全删掉，``### Scenario: 冷启动进入 ACC``
        变成 ``Scenario  ACC`` —— 中文场景名全丢，报告里既看不出是哪个场景，
        也无法与用例表对应。这里改为取标题正文并去掉 ``Scenario:`` 前缀。
        """
        first = self.raw.strip().split("\n")[0][:120]
        title = re.sub(r"^#{1,6}\s*", "", first)
        title = re.sub(r"^(?:Scenario|场景)\s*[:：]\s*", "", title, flags=re.IGNORECASE)
        title = re.sub(r"[`*_]+", "", title).strip()
        return title or "unnamed-scenario"

    def to_dict(self) -> dict:
        return {
            "raw": self.raw,
            "given": self.given,
            "when": self.when,
            "then": self.then,
        }


# ── Test discovery ────────────────────────────────────────────────────────


def _discover_scenarios(spec_path: str) -> list[Scenario]:
    """Parse the spec file to extract GIVEN/WHEN/THEN scenarios."""
    scenarios = []
    try:
        content = Path(spec_path).read_text()
    except OSError as e:
        log.warning(f"Cannot read spec file {spec_path}: {e}")
        return scenarios

    # Split on header lines (### or ##) that may introduce a scenario block.
    # A scenario block is recognized by containing GIVEN/WHEN/THEN keywords,
    # regardless of the heading level used by the spec author.
    blocks = re.split(r"\n(?=#{2,3}\s)", content)
    for block in blocks:
        if "GIVEN" in block.upper() and "WHEN" in block.upper():
            scenario = Scenario(block.strip())
            scenarios.append(scenario)

    # If no heading-delimited blocks matched, fall back to scanning the whole
    # text for contiguous GIVEN/WHEN/THEN runs (e.g. plain bullet scenarios).
    if not scenarios:
        for block in re.split(r"\n\s*\n", content):
            if "GIVEN" in block.upper() and "WHEN" in block.upper():
                scenario = Scenario(block.strip())
                scenarios.append(scenario)

    return scenarios


def _deploy_status(project_dir: Path) -> str:
    """读取 codegen-deploy 报告状态；报告缺失返回 ``absent``。

    用于区分"有代码但没测试"（实现问题，判 INCOMPLETE）与"本次 run 根本没
    部署代码"（规划档运行，合格性测试不适用）。
    """
    report = Path(project_dir) / ".yuleosh" / "reports" / "codegen-deploy.json"
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "absent"
    return str(data.get("status") or "absent")


def _discover_test_files(project_dir: Path) -> list[Path]:
    patterns = [
        "**/test_qualification*.py",
        "**/test_qualification*.c",
        "**/test_qualification*.cpp",
        "**/e2e_test*.py",
        "**/e2e_test*.c",
        "**/e2e_test*.cpp",
        "**/acceptance_test*.py",
        "**/acceptance_test*.c",
        "**/acceptance_test*.cpp",
        "**/scenario_test*.py",
        "**/scenario_test*.c",
        "**/scenario_test*.cpp",
        "**/tests/system/*.py",
        "**/tests/system/*.c",
        "**/tests/system/*.cpp",
        "**/tests/e2e/*.py",
        "**/tests/e2e/*.c",
        "**/tests/e2e/*.cpp",
    ]
    found: list[Path] = []
    for pat in patterns:
        for p in project_dir.glob(pat):
            if p.is_file():
                found.append(p)
    # Deduplicate
    seen = set()
    unique = []
    for p in found:
        rp = str(p.resolve())
        if rp not in seen:
            seen.add(rp)
            unique.append(p)
    return unique


# ── Coverage check ────────────────────────────────────────────────────────


def _check_scenario_coverage(
    scenarios: list[Scenario],
    test_files: list[Path],
) -> dict:
    """Check which scenarios have corresponding test implementations."""
    coverage = {
        "total_scenarios": len(scenarios),
        "covered": [],
        "uncovered": [],
        "coverage_pct": 0.0,
    }

    if not scenarios:
        # 提前返回也必须补齐 count 字段, 否则 _build_qualification_report
        # 访问 coverage["covered_count"/"uncovered_count"] 会 KeyError
        # (2026-09-18 座椅控制器占位 spec 实测: 空场景 + 无测试文件 →
        # 步骤抛异常 → test-qualification=failed → G10 误判红)。
        coverage["covered_count"] = 0
        coverage["uncovered_count"] = 0
        return coverage

    # Build keyword index from test file contents
    test_index: dict[str, set[str]] = {}  # scenario_name -> set of test file paths

    for scenario in scenarios:
        keywords = set()
        # Extract significant words from scenario
        for word in re.findall(r"[a-zA-Z_][a-zA-Z0-9_]{2,}", scenario.raw):
            if word.upper() not in ("GIVEN", "WHEN", "THEN", "THE", "AND", "A", "AN"):
                keywords.add(word.lower())
        test_index[scenario.name] = keywords

    for scenario in scenarios:
        keywords = test_index.get(scenario.name, set())
        matched_files = []

        for tf in test_files:
            try:
                content = tf.read_text(errors="replace").lower()
            except OSError:
                continue

            # Count how many keywords appear in the test file
            match_count = sum(1 for kw in keywords if kw in content)
            threshold = max(2, len(keywords) // 3)
            if match_count >= threshold:
                matched_files.append(str(tf))

        if matched_files:
            coverage["covered"].append({
                "scenario": scenario.name,
                "raw": scenario.raw,
                "test_files": matched_files,
                "match_score": len(matched_files),
            })
        else:
            coverage["uncovered"].append({
                "scenario": scenario.name,
                "raw": scenario.raw,
            })

    coverage["covered_count"] = len(coverage["covered"])
    coverage["uncovered_count"] = len(coverage["uncovered"])
    coverage["coverage_pct"] = (
        (coverage["covered_count"] / coverage["total_scenarios"]) * 100
        if coverage["total_scenarios"] > 0 else 0.0
    )

    return coverage


# ── Test execution ────────────────────────────────────────────────────────


def _find_c_test_binary(test_file: Path, project_dir: Path):
    """Find the compiled binary for a C test source file.

    CMake build dirs (build/, cmake-build-*) place test executables under
    ``<build>/<rel_dir>/<stem>`` — e.g. ``tests/system/test_x.c`` →
    ``cmake-build-coverage/tests/system/test_x``.  Search all candidate
    build dirs and return the first executable found.

    2026-08-14 (headlamp dogfood #8b): CMake target 名可能与源文件 stem
    不同 (``add_executable(headlamp_qualification system/test_x.c)`` →
    二进制 ``build/tests/headlamp_qualification``) — 兜底扫描
    ``<build>/tests/`` 下的可执行文件, 匹配包含源 stem 或 test 关键字的。
    """
    stem = test_file.stem
    rel_dir = test_file.parent.relative_to(project_dir) if test_file.parent != project_dir else Path(".")
    # 2026-08-16 复发防护：旧实现固定优先 build/ → build/ 残留旧二进制时
    # 误选（8/13 window-anti-pinch 19/109 FAILED 根因）。改为收集所有候选
    # 后按 mtime 选最新，杜绝"删 build/ 治标、cmake 重建后又复发"。
    # glob 用 cmake-build*（匹配 cmake-build 与 cmake-build-coverage）——
    # cmake-build-* 漏掉无后缀的 cmake-build/（window-anti-pinch 实际目录）。
    # 构建系统无关搜索: 覆盖 CMake(build/, cmake-build*)、Makefile 常见产出
    # (tests/build, build_sys, out) 以及源同级二进制。
    build_dirs = (
        sorted(project_dir.glob("build"))
        + sorted(project_dir.glob("cmake-build*"))
        + sorted(project_dir.glob("tests/build"))
        + sorted(project_dir.glob("build_sys"))
        + sorted(project_dir.glob("out"))
    )
    candidates: list[Path] = []
    for build_dir in build_dirs:
        if not build_dir.is_dir():
            continue
        candidates.append(build_dir / rel_dir / stem)
        # 某些 CMake 配置把可执行文件放在 build/tests/ 下
        candidates.append(build_dir / "tests" / stem)
        candidates.append(build_dir / stem)
    # 兜底: build/tests/ 下可执行文件, 名称包含源 stem 或 "qualification"
    for build_dir in build_dirs:
        tests_dir = build_dir / "tests"
        if not tests_dir.is_dir():
            continue
        for cand in sorted(tests_dir.iterdir()):
            if not cand.is_file() or not os.access(cand, os.X_OK):
                continue
            if stem in cand.name or "qualification" in cand.name or "system" in cand.name:
                candidates.append(cand)
    # 通用兜底: 递归搜 project_dir 下(depth<=4)名称含 stem / qualification /
    # system / scenario / e2e / acceptance 的可执行文件 —— 让 Makefile 或其它
    # 构建系统产出的系统测试二进制也能被发现, 不再强依赖 CMake build/ 约定。
    # 但必须排除门禁自身生成的临时产物 (.yuleosh) 与 VCS/缓存 (.osh/.git/...),
    # 否则会复用到上任运行时残留的旧二进制而不重新编译 (表现为「改了源码仍跑旧行为」)。
    _skip_parts = (".yuleosh", ".osh", ".git", "__pycache__", "node_modules")
    qual_keywords = ("qualification", "system", "scenario", "e2e", "acceptance")
    for cand in project_dir.rglob("*"):
        rel_parts = cand.relative_to(project_dir).parts
        if any(p in _skip_parts for p in rel_parts):
            continue
        if not cand.is_file() or not os.access(cand, os.X_OK):
            continue
        if len(rel_parts) > 4:
            continue
        low = cand.name.lower()
        if stem.lower() in low or any(k in low for k in qual_keywords):
            candidates.append(cand)
    # 去重 + 只保留存在且可执行的候选，按 mtime 选最新
    executable_candidates = [
        cand for cand in dict.fromkeys(candidates)
        if cand.is_file() and os.access(cand, os.X_OK)
    ]
    if not executable_candidates:
        return None
    return max(executable_candidates, key=lambda p: p.stat().st_mtime)


def _try_compile_c_test(test_file: Path, project_dir: Path) -> Path | None:
    """即时编译 fallback —— 构建系统无关的最后一环。

    当 ``_find_c_test_binary`` 在 build/ 等目录都找不到已编译的系统测试二进制时,
    尝试用主机编译器直接编译**自包含**(主机可模拟)的 system 测试源文件, 产出
    可执行文件供门禁执行。

    这是「统一新项目验证流程」的关键: 无论模板用 CMake 还是 Makefile, 只要
    提供了可独立编译的 system 测试源(如 ``tests/system/scenario_test.c``), 门禁
    就能发现→编译→执行→判定, 不再强依赖特定 ``build/`` 目录约定。

    编译失败(依赖硬件寄存器 / 需交叉编译)时返回 ``None`` —— 调用方据此保持
    ``incomplete`` 语义, 不会误判为 passed。
    """
    is_cpp = test_file.suffix in (".cpp", ".cxx", ".cc")
    compiler = "g++" if is_cpp else "cc"
    # 优先探测可用主机编译器; 某些环境 cc 不存在但有 gcc/c++
    if shutil.which(compiler) is None:
        compiler = "c++" if is_cpp else "gcc"
    if shutil.which(compiler) is None:
        return None

    out_dir = project_dir / ".yuleosh" / "qualification"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_bin = out_dir / test_file.stem

    include_dirs = [
        project_dir / "src",
        project_dir / "src" / "include",
        project_dir / "include",
        test_file.parent,
        project_dir / "tests",
    ]
    inc_flags = [f"-I{p}" for p in include_dirs if p.is_dir()]

    cmd = [
        compiler,
        "-std=c++17" if is_cpp else "-std=c11",
        "-O0", "-g", *inc_flags, "-o", str(out_bin), str(test_file),
    ]
    try:
        _res = run_captured(cmd, cwd=str(project_dir), timeout=120,
                            label="qualif-compile")
        rc = _res.returncode
        out = _res.stdout
    except OSError as e:
        log.warning(f"  host-sim compile error for {test_file.name}: {e}")
        return None
    if rc is None:
        log.warning(f"  host-sim compile timed out for {test_file.name}")
        return None
    if rc != 0:
        log.warning(f"  host-sim compile failed for {test_file.name}: "
                    f"{out.strip()[:300]}")
        return None
    if not out_bin.is_file() or not os.access(out_bin, os.X_OK):
        return None
    log.info(f"  host-sim compiled {test_file.name} -> {out_bin}")
    return out_bin


def _junit_report_path(project_dir: Path, test_file: Path) -> Path:
    """JUnit XML 输出路径 — 放 .yuleosh/reports/junit-<testfile>.xml。

    review_selftest._discover_junit_xml 会扫 .yuleosh/reports/ 与 session
    目录, 此路径确保带测试名的 JUnit 报告可被发现。
    """
    report_dir = project_dir / ".yuleosh" / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    return report_dir / f"junit-{test_file.stem}.xml"


def _run_system_tests(
    test_files: list[Path],
    project_dir: Path,
    timeout_s: int = 120,
) -> dict:
    """Execute system-level test files and collect results."""
    results = {
        "executed": 0,
        "passed": 0,
        "failed": 0,
        "errors": [],
        "details": [],
    }

    for tf in test_files:
        if tf.suffix == ".py":
            try:
                log.info(f"  Running system test: {tf.name}")
                # 2026-08-20 r22 real-4: 加 --junit-xml — selftest-review 因
                # JUnit XML 无测试名无法做 SHALL→用例映射 (43 SHALL 全标
                # 'no evidence' → verify-loop failed)。pytest 的 junit 输出
                # 带 testcase name (test_scenario_qualified[场景名]), 供
                # review_selftest 解析与最终报告引用。
                junit_path = _junit_report_path(project_dir, tf)
                _res = run_captured(
                    [sys.executable, "-m", "pytest", str(tf), "-v", "--tb=short",
                     "--junit-xml", str(junit_path)],
                    cwd=str(project_dir),
                    timeout=timeout_s,
                    label="qualif-pytest",
                )
                rc = _res.returncode
                out = _res.stdout
                if rc is None:
                    results["executed"] += 1
                    results["failed"] += 1
                    results["errors"].append({
                        "file": str(tf),
                        "exit_code": -1,
                        "stdout_tail": "(timeout)",
                        "stderr_tail": f"Test exceeded {timeout_s}s timeout",
                    })
                    results["details"].append({
                        "file": str(tf),
                        "succeeded": False,
                        "returncode": -1,
                        "stdout_len": 0,
                        "stderr_len": 0,
                    })
                    continue
                succeeded = rc == 0
                results["executed"] += 1
                if succeeded:
                    results["passed"] += 1
                else:
                    results["failed"] += 1
                    results["errors"].append({
                        "file": str(tf),
                        "exit_code": rc,
                        "stdout_tail": out[-500:] if out else "",
                        "stderr_tail": out[-500:] if out else "",
                    })

                results["details"].append({
                    "file": str(tf),
                    "succeeded": succeeded,
                    "returncode": rc,
                    "stdout_len": len(out or ""),
                    "stderr_len": len(out or ""),
                    "junit_xml": str(junit_path) if succeeded else "",
                })
            except FileNotFoundError as e:
                log.warning(f"pytest path error for {tf.name}: {e}")
            except FileNotFoundError:
                log.warning(f"pytest not found — trying python unittest for {tf.name}")
                try:
                    _res = run_captured(
                        [sys.executable, str(tf)],
                        cwd=str(project_dir),
                        timeout=timeout_s,
                        label="qualif-python",
                    )
                    rc = _res.returncode
                    out = _res.stdout
                    succeeded = rc == 0
                    results["executed"] += 1
                    if succeeded:
                        results["passed"] += 1
                    else:
                        results["failed"] += 1
                        results["errors"].append({
                            "file": str(tf),
                            "exit_code": rc if rc is not None else -1,
                            "stderr_tail": out[-500:] if out else "",
                        })
                except Exception as e2:
                    log.error(f"Cannot run {tf.name}: {e2}")

        elif tf.suffix in (".c", ".cpp"):
            # C/C++ test files need to be compiled first — the pipeline's
            # ctest/build steps compile them (CMake add_executable). Look for
            # the built binary in common build dirs and execute it.
            # 2026-08-14 (headlamp dogfood #8): 之前只记录 "requires
            # compilation — skipped" → C 项目永远 INCOMPLETE。现在从
            # build 目录查找已编译产物并执行。
            binary = _find_c_test_binary(tf, project_dir)
            if binary is None:
                # 构建系统无关兜底: 尝试主机即时编译自包含 system 测试源
                binary = _try_compile_c_test(tf, project_dir)
            if binary is None:
                results["details"].append({
                    "file": str(tf),
                    "succeeded": False,
                    "message": "C/C++ system test found but no built binary and "
                               "host-sim compilation failed — provide a build step "
                               "or a self-contained (host-simulatable) test source",
                })
                continue
            try:
                log.info(f"  Running system test binary: {binary}")
                _res = run_captured(
                    [str(binary)],
                    cwd=str(project_dir),
                    timeout=timeout_s,
                    label="qualif-cbinary",
                )
                rc = _res.returncode
                out = _res.stdout
                if rc is None:
                    results["executed"] += 1
                    results["failed"] += 1
                    results["errors"].append({
                        "file": str(tf),
                        "exit_code": -1,
                        "stdout_tail": "(timeout)",
                        "stderr_tail": f"Test exceeded {timeout_s}s timeout",
                    })
                    results["details"].append({
                        "file": str(tf),
                        "binary": str(binary),
                        "succeeded": False,
                        "returncode": -1,
                    })
                    continue
                succeeded = rc == 0
                results["executed"] += 1
                if succeeded:
                    results["passed"] += 1
                else:
                    results["failed"] += 1
                    results["errors"].append({
                        "file": str(tf),
                        "exit_code": rc,
                        "stdout_tail": out[-500:] if out else "",
                        "stderr_tail": out[-500:] if out else "",
                    })
                results["details"].append({
                    "file": str(tf),
                    "binary": str(binary),
                    "succeeded": succeeded,
                    "returncode": rc,
                })
            except subprocess.TimeoutExpired:
                results["executed"] += 1
                results["failed"] += 1
                results["errors"].append({
                    "file": str(tf),
                    "exit_code": -1,
                    "stdout_tail": "(timeout)",
                    "stderr_tail": f"Test exceeded {timeout_s}s timeout",
                })

    return results


# ── HIL / target-environment execution ───────────────────────────────────────


def _discover_firmware_artifact(project_dir: Path) -> str | None:
    """查找可用于 HIL 刷写的真实固件产物 (.elf)。

    在常见构建/产物目录查找 .elf；排除 demo 自检用的 hello/sample 固件
    （与 ComplianceChecker._has_sil_results 口径一致，避免把示范固件当作
    真实产品模块 evidence）。返回首个匹配路径，无则 None。
    """
    _skip_parts = (".yuleosh", ".osh", ".git", "__pycache__", "node_modules")
    for elf in sorted(project_dir.glob("**/*.elf")):
        rel = elf.relative_to(project_dir).parts
        if any(p in _skip_parts for p in rel):
            continue
        low = elf.name.lower()
        if "hello" in low or "sample" in low:
            continue
        return str(elf)
    return None


def _run_hil_qualification(
    project_dir: Path,
    firmware: str | None,
    *,
    job_id: str = "swe6-qualification",
    hil_timeout: float = 120.0,
) -> dict:
    """在目标/等效环境 (HIL) 执行合格性测试并落盘 SIL 证据。

    反假绿红线（每条都对应 checker ``SWE.6.BP2`` 的判定）：
    - 无可用 HIL 设备 (device 层无 ONLINE+空闲) → attempted=False，**绝不写证据**。
    - 有设备但无真实固件产物 → attempted=False，**绝不写证据**。
    - 有设备+固件但真实执行失败 → 不写 all_passed=True 的证据（只记录诊断，
      供人工排查），checker 据此判 RED 而非假绿。
    - 仅当 HIL 真实执行 passed==True 才写 ``.osh/ci/sil-<product>.json``
      (all_passed=True + 真实模块名)，使 SWE.6.BP2 判 GREEN。

    Returns
    -------
    dict with keys: attempted, executed, passed, reason, sil_path
    """
    outcome = {
        "attempted": False,
        "executed": False,
        "passed": False,
        "reason": "not attempted",
        "sil_path": None,
    }

    # 1. 探测 HIL 设备层（lazy import，避免无硬件环境强依赖硬件栈）
    try:
        from yuleosh.device import DeviceManager
        mgr = DeviceManager()
        devices = mgr.list_devices()
        available = [d for d in devices if d.is_available()]
    except Exception as e:  # 设备层不可用（无 db / 导入失败）→ 诚实降级
        log.warning("HIL device layer unavailable: %s", e)
        outcome["reason"] = f"device layer error: {e}"
        return outcome

    if not available:
        outcome["reason"] = "no HIL device available (registered & online)"
        return outcome

    if not firmware or not Path(firmware).is_file():
        outcome["reason"] = "no firmware artifact to flash on HIL"
        return outcome

    # 2. 申请设备并在真实硬件上执行
    dev = None
    try:
        dev = mgr.allocator.acquire(
            platform=available[0].platform, job_id=job_id, timeout=10.0,
        )
        if dev is None:
            outcome["reason"] = "HIL device acquire timed out"
            return outcome
        from yuleosh.cross import HilTestRunner
        runner = HilTestRunner(target=dev.platform)
        result = runner.run(firmware, timeout=hil_timeout)
    except Exception as e:
        log.warning("HIL execution error: %s", e)
        outcome["reason"] = f"HIL execution error: {e}"
        return outcome
    finally:
        if dev is not None:
            try:
                mgr.allocator.release(dev.id, job_id=job_id)
            except Exception:
                pass

    # 3. 仅真实通过才落盘证据；失败只记诊断，不造假绿
    if not getattr(result, "passed", False):
        outcome["attempted"] = True
        outcome["executed"] = True
        outcome["reason"] = getattr(result, "error", None) or "HIL test failed"
        return outcome

    ci_dir = project_dir / ".osh" / "ci"
    ci_dir.mkdir(parents=True, exist_ok=True)
    sil = {
        "all_passed": True,
        "results": [{
            "elf": Path(firmware).name,
            "passed": True,
            "device": dev.name if dev else None,
            "test_log": getattr(result, "test_log", "") or "",
        }],
        "generated_by": "yuleosh.swe6.hil",
        "timestamp": datetime.now().isoformat(),
    }
    sil_path = ci_dir / f"sil-{Path(firmware).stem}.json"
    try:
        sil_path.write_text(json.dumps(sil, indent=2, ensure_ascii=False),
                            encoding="utf-8")
    except OSError as e:
        log.error("Cannot write SIL evidence: %s", e)
        outcome["reason"] = f"SIL evidence write error: {e}"
        return outcome

    outcome.update({
        "attempted": True,
        "executed": True,
        "passed": True,
        "reason": "HIL qualification passed",
        "sil_path": str(sil_path),
    })
    return outcome


def _build_qualification_report(
    spec_path: str,
    project_dir: Path,
    scenarios: list[Scenario],
    coverage: dict,
    test_results: dict,
) -> dict:
    """Build the full qualification test report."""
    # Determine overall verdict
    all_scenarios_covered = coverage["uncovered_count"] == 0
    all_tests_passed = test_results["failed"] == 0
    has_executed_tests = test_results["executed"] > 0

    if not scenarios:
        verdict = "not-applicable"
        verdict_reason = "No GIVEN/WHEN/THEN scenarios found in spec"
    elif not has_executed_tests:
        verdict = "incomplete"
        verdict_reason = "No system-level test files found to execute"
    elif all_scenarios_covered and all_tests_passed:
        verdict = "passed"
        verdict_reason = (
            f"All {coverage['total_scenarios']} scenarios covered "
            f"and {test_results['passed']}/{test_results['executed']} tests passed"
        )
    elif not all_scenarios_covered and all_tests_passed:
        verdict = "partial"
        verdict_reason = (
            f"{coverage['uncovered_count']} scenario(s) lack test implementation; "
            f"executed tests all passed"
        )
    else:
        verdict = "failed"
        verdict_reason = (
            f"{test_results['failed']}/{test_results['executed']} test(s) failed; "
            f"{coverage['uncovered_count']} scenario(s) uncovered"
        )

    return {
        "session": None,  # filled by caller
        "reviewer": "小明",
        "step": "test-qualification",
        "timestamp": datetime.now().isoformat(),
        "status": verdict,
        "verdict": verdict,
        "verdict_reason": verdict_reason,
        "spec_path": spec_path,
        "project_dir": str(project_dir),
        "scenarios": [s.to_dict() for s in scenarios],
        "scenario_count": len(scenarios),
        "coverage": coverage,
        "test_results": test_results,
        "summary": (
            f"合格性测试: {verdict.upper()} — "
            f"场景={coverage['total_scenarios']}, "
            f"覆盖={coverage['covered_count']}/{coverage['total_scenarios']}, "
            f"通过={test_results['passed']}/{test_results['executed']}, "
            f"失败={test_results['failed']}/{test_results['executed']}"
        ),
    }


# ── Step handler ──────────────────────────────────────────────────────────


@timed_step
def step_test_qualification(session: PipelineSession) -> str:
    """Step: 小明 — 合格性测试 (SWE.6).

    System-level end-to-end qualification testing:
    1. Parse GIVEN/WHEN/THEN scenarios from the spec
    2. Check test coverage against discovered test files
    3. Execute system-level tests
    4. Produce acceptance verdict (passed / failed / partial / incomplete)
    """
    try:
        print("  🏁 [小明] 合格性测试开始...")
        log.info("Running qualification testing (SWE.6)")

        project_dir = Path(os.environ.get("OSH_HOME", ".")).resolve()
        spec_path = session.spec_path

        # ── Mock mode: skip real qualification ──────────────────────
        # In --mock runs the spec may not carry OpenSpec scenarios and
        # the test corpus is placeholder; a coverage computation would
        # crash with KeyError and block the demo. Record a SKIPPED
        # report and pass. Strict `is True` keeps MagicMock sessions honest.
        if getattr(session, "mock_mode", None) is True:
            report = {
                "step": "test-qualification",
                "agent": "小明",
                "session": session.name,
                "timestamp": __import__("datetime").datetime.now().isoformat(),
                "status": "skipped",
                "reason": "mock mode — no real code/tests to qualify",
                "scenario_count": 0,
                "verdict": "skipped",
            }
            out_path = session.session_dir / "test-qualification.json"
            with open(out_path, "w") as f:
                json.dump(report, f, indent=2, ensure_ascii=False)
            print("  ⏭️  [小明] 合格性测试跳过 — mock 模式")
            log.info("Qualification test skipped: mock mode")
            return str(out_path)

        # ── Phase 1: Scenario discovery ──
        log.info("Phase 1: Discovering GIVEN/WHEN/THEN scenarios from spec...")
        scenarios = _discover_scenarios(spec_path)
        log.info(f"  Found {len(scenarios)} scenario(s)")

        if not scenarios:
            print("  ⚠️  [小明] 未发现 GIVEN/WHEN/THEN 场景")
        else:
            for s in scenarios:
                print(f"  📋 场景: {s.name}")

        # ── Phase 2: Test coverage check ──
        log.info("Phase 2: Checking test coverage...")
        test_files = _discover_test_files(project_dir)
        coverage = _check_scenario_coverage(scenarios, test_files)

        coverage_pct = coverage.get("coverage_pct", 0)
        print(f"  📊 场景覆盖: {coverage['covered_count']}/{coverage['total_scenarios']} "
              f"({coverage_pct:.0f}%)")
        if coverage["uncovered"]:
            for u in coverage["uncovered"]:
                print(f"  ⚠️  未覆盖场景: {u['scenario']}")

        # ── Fail-fast (2026-08-12): 无系统级测试文件 → 立即判定 INCOMPLETE ──
        # 旧行为: 继续跑 _run_system_tests (0 executed) 到 Phase 4 才 INCOMPLETE,
        # 且 verdict 不被 _propagate_step_verdict 识别 → 假绿。现在提前判定,
        # verdict=incomplete 会被 orchestrator 按 gate 强度处置 (block → 中断)。
        #
        # 2027-01-02: 但"本次 run 压根没有部署代码"是另一回事 —— 规划档运行
        # （未开启 generate-code）不存在可执行的系统级测试，判 INCOMPLETE 只会
        # 把一条规划流水线整段阻断。这种情况如实记 skipped（没有东西可合格性
        # 测试），而不是既不说失败也不说跳过的糊状态。
        if not test_files:
            deploy_status = _deploy_status(project_dir)
            if deploy_status in {"skipped", "skipped_codegen_failed", "absent"}:
                # 报告结构沿用完整报告（scenarios/coverage 等字段保留），
                # 只把判定改成"不适用/跳过"并写明原因。
                report = _build_qualification_report(
                    spec_path, project_dir, scenarios, coverage,
                    {"executed": 0, "passed": 0, "failed": 0, "error": ""},
                )
                report["session"] = session.name
                if not scenarios:
                    report["verdict"] = report["status"] = "not-applicable"
                    report["verdict_reason"] = (
                        "spec 中没有 GIVEN/WHEN/THEN 场景 — 合格性测试不适用"
                    )
                else:
                    report["verdict"] = report["status"] = "skipped"
                    report["verdict_reason"] = (
                        f"本次 run 无部署代码（codegen-deploy={deploy_status}）"
                        "— 没有可执行的系统级测试，合格性测试不适用"
                    )
                report["reason"] = report["verdict_reason"]
                out_path = session.session_dir / "qualification-test.json"
                try:
                    with open(out_path, "w") as f:
                        json.dump(report, f, indent=2, ensure_ascii=False)
                except OSError as e:
                    log.error(f"Cannot write qualification test report: {e}")
                    raise PipelineStepError(
                        f"Cannot write qualification test report: {e}"
                    )
                print(f"  ⏭️  [小明] 合格性测试判定: {report['verdict']}"
                      " — 本次 run 无部署代码")
                _record_step_verdict(session, report["verdict"], [str(out_path)])
                return str(out_path)
            print("  ⚠️  [小明] 未发现系统级测试文件 — 判定 INCOMPLETE (fail-fast)")
            log.warning("No system-level test files found — qualification INCOMPLETE")
            test_results = {
                "executed": 0, "passed": 0, "failed": 0,
                "error": "No system-level test files found to execute",
            }
            report = _build_qualification_report(
                spec_path, project_dir, scenarios, coverage, test_results,
            )
            report["session"] = session.name
            print(f"  🔄 [小明] 合格性测试判定: INCOMPLETE")
            print(f"    {report['verdict_reason']}")
            out_path = session.session_dir / "qualification-test.json"
            try:
                with open(out_path, "w") as f:
                    json.dump(report, f, indent=2, ensure_ascii=False)
            except OSError as e:
                log.error(f"Cannot write qualification test report: {e}")
                raise PipelineStepError(f"Cannot write qualification test report: {e}")
            log.info("Qualification testing completed (fail-fast): incomplete")
            _record_step_verdict(session, "incomplete", [str(out_path)])
            return str(out_path)

        # ── Phase 3: Test execution ──
        log.info("Phase 3: Running system-level tests...")
        test_results = _run_system_tests(test_files, project_dir)

        print(f"  🧪 测试执行: {test_results['executed']} executed, "
              f"{test_results['passed']} passed, "
              f"{test_results['failed']} failed")

        # ── Phase 3.5: Target/equivalent environment (HIL) execution ──
        # 独立子证据：仅在真实 HIL 设备可用且固件存在时才尝试；无 HIL 时
        # 不影响 host-sim 主 verdict（诚实降级，不写假 evidence）。结果供
        # ComplianceChecker SWE.6.BP2 (target/equivalent environment) 独立判定。
        firmware = _discover_firmware_artifact(project_dir)
        hil_result = _run_hil_qualification(
            project_dir, firmware,
            job_id=f"swe6-{session.name}",
            hil_timeout=120.0,
        )
        print(f"  🔌 [小明] 目标环境(HIL)执行: attempted={hil_result['attempted']} "
              f"passed={hil_result['passed']} — {hil_result['reason']}")
        if hil_result["passed"]:
            print(f"    ✅ SIL evidence: {hil_result['sil_path']}")
        elif hil_result["attempted"]:
            print("    ❌ HIL 执行未通过（未生成假绿证据）")
        else:
            print(f"    ⚠️  HIL 不可用：{hil_result['reason']}")

        # ── Phase 4: Acceptance verdict ──
        report = _build_qualification_report(
            spec_path, project_dir, scenarios, coverage, test_results,
        )
        report["session"] = session.name
        report["target_environment_execution"] = hil_result["reason"]
        report["target_environment_passed"] = hil_result["passed"]

        verdict = report["verdict"]
        verdict_icon = {
            "passed": "✅",
            "failed": "❌",
            "partial": "⚠️",
            "incomplete": "🔄",
            "not-applicable": "⏭️",
        }
        print(f"  {verdict_icon.get(verdict, '❓')} [小明] 合格性测试判定: {verdict.upper()}")
        print(f"    {report['verdict_reason']}")

        # ── Write output ──
        out_path = session.session_dir / "qualification-test.json"
        try:
            with open(out_path, "w") as f:
                json.dump(report, f, indent=2, ensure_ascii=False)
        except OSError as e:
            log.error(f"Cannot write qualification test report: {e}")
            raise PipelineStepError(f"Cannot write qualification test report: {e}")

        log.info(f"Qualification testing completed: {verdict}")
        junit_paths = [
            d.get("junit_xml", "")
            for d in test_results.get("details", [])
            if d.get("junit_xml")
        ]
        _record_step_verdict(session, verdict, [str(out_path)] + junit_paths)
        return str(out_path)

    except PipelineStepError:
        raise
    except Exception as e:
        log.error(f"Qualification test step failed: {e}")
        raise PipelineStepError(f"Qualification test step failed: {e}")
