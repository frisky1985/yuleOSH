#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""test-codegen: 生成可执行 C 单元测试（SWE.4 覆盖证据）。

2026-11-16 CL2 真跑暴露: 流水线只执行测试、从不生成测试 → 覆盖率恒为 0%，
G6/G7 永远红。本套测试锁定生成 + 构建 + 运行 + 追溯注解这条链。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from yuleosh.pipeline.session import PipelineStepError
from yuleosh.pipeline.step_handlers.test_codegen import (
    _ensure_coverage_option,
    _ensure_test_wiring,
    step_test_codegen,
)

CMAKE = """cmake_minimum_required(VERSION 3.16)
project(demo C)
set(CMAKE_C_STANDARD 99)
file(GLOB_RECURSE SRCS CONFIGURE_DEPENDS src/*.c)
add_library(demo STATIC ${SRCS})
target_include_directories(demo PUBLIC src/include)
"""

HEADER = "int demo_value(void);\n"
SOURCE = '#include "demo.h"\nint demo_value(void) { return 42; }\n'
SPEC = """# Demo

### RS-001: demo value

- The system SHALL expose `int demo_value(void)` returning 42.
"""

GOOD_TEST = """// @req RS-001
#include <stdio.h>
#include "demo.h"

int main(void) {
    if (demo_value() != 42) {
        printf("FAIL demo_value\\n");
        return 1;
    }
    printf("PASS demo_value\\n");
    return 0;
}
"""


def _project(tmp_path: Path, *, spec: str = SPEC) -> Path:
    (tmp_path / "CMakeLists.txt").write_text(CMAKE, encoding="utf-8")
    (tmp_path / "src" / "include").mkdir(parents=True)
    (tmp_path / "src" / "include" / "demo.h").write_text(HEADER, encoding="utf-8")
    (tmp_path / "src" / "demo.c").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "spec.md").write_text(spec, encoding="utf-8")
    return tmp_path


def _session(project: Path, llm) -> SimpleNamespace:
    session_dir = project / ".osh" / "sessions" / "S1"
    session_dir.mkdir(parents=True)
    return SimpleNamespace(
        name="S1",
        project_dir=str(project),
        spec_path=str(project / "docs" / "spec.md"),
        session_dir=session_dir,
        artifacts={},
        mock_mode=False,
        llm_client=llm,
        agent_constraints="",
        agent_constraints_by_role={},
        pipeline_knowledge_config={},
        pipeline_knowledge_step_key="",
    )


def _llm_returning(*payloads):
    calls = {"n": 0}

    def _client(system, user, **kwargs):
        idx = min(calls["n"], len(payloads) - 1)
        calls["n"] += 1
        return {"content": payloads[idx]}

    return _client, calls


def _wrap_c(path: str, body: str) -> str:
    return f"### FILE: {path}\n```c\n{body}\n```\n"


class TestWiring:
    def test_coverage_option_inserted_before_targets(self):
        text = _ensure_coverage_option(CMAKE)
        assert "ENABLE_COVERAGE" in text
        # 必须插在 add_library 之前，否则被测库没有 --coverage 插桩。
        assert text.index("add_compile_options") < text.index("add_library")

    def test_wiring_is_idempotent(self):
        once = _ensure_test_wiring(_ensure_coverage_option(CMAKE))
        twice = _ensure_test_wiring(_ensure_coverage_option(once))
        assert once == twice
        assert once.count("add_subdirectory(tests)") == 1


class TestSkip:
    def test_skip_without_cmake(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "spec.md").write_text(SPEC, encoding="utf-8")
        session = _session(tmp_path, lambda *a, **k: {"content": ""})
        report = json.loads(Path(step_test_codegen(session)).read_text())
        assert report["status"] == "skipped"
        assert "CMakeLists" in report["reason"]

    def test_existing_passing_suite_is_reused(self, tmp_path):
        project = _project(tmp_path)
        (project / "tests").mkdir()
        (project / "tests" / "test_demo.c").write_text(GOOD_TEST, encoding="utf-8")
        llm, calls = _llm_returning(_wrap_c("tests/test_demo.c", GOOD_TEST))
        session = _session(project, llm)
        report = json.loads(Path(step_test_codegen(session)).read_text())
        assert report["status"] == "passed"
        assert report["reason"] == "re-ran existing suite"
        assert calls["n"] == 0  # 已有测试通过 → 不调用 LLM 重新生成

    def test_skip_when_no_requirements(self, tmp_path):
        project = _project(tmp_path, spec="# Empty\n\nNo requirements here.\n")
        session = _session(project, lambda *a, **k: {"content": ""})
        report = json.loads(Path(step_test_codegen(session)).read_text())
        assert report["status"] == "skipped"
        assert "requirement" in report["reason"]


class TestRequirementFallback:
    """域前缀需求 ID（SCM-PLAT-001）必须能进入 SWE.4 证据链。"""

    SPEC = (
        "# Spec\n\n"
        "### SCM-PLAT-001: 平台模式状态机\n\n"
        "- The system SHALL enter ACC within 100ms.\n\n"
        "### SCM-SAF-002: 防夹保护\n\n"
        "- The system SHALL stop motion when current slope exceeds 3A/ms.\n"
    )

    def test_domain_prefixed_ids_are_extracted(self):
        from yuleosh.pipeline.step_handlers.test_codegen import (
            _requirements_from_headings,
        )

        reqs = _requirements_from_headings(self.SPEC)
        assert [rid for rid, _ in reqs] == ["SCM-PLAT-001", "SCM-SAF-002"]
        assert reqs[0][1].startswith("- The system SHALL")
        # 陈述不得串到下一节
        assert "防夹" not in reqs[0][1]

    def test_requirements_prefers_ssot_then_falls_back(self, tmp_path):
        from yuleosh.pipeline.step_handlers.test_codegen import _requirements

        spec = tmp_path / "spec.md"
        spec.write_text(self.SPEC, encoding="utf-8")
        session = SimpleNamespace(spec_path=str(spec), project_dir=str(tmp_path))
        assert [rid for rid, _ in _requirements(session)] == [
            "SCM-PLAT-001", "SCM-SAF-002"]


class TestCoverageGap:
    """覆盖率缺口驱动补测（分支覆盖不达标时 SWE.4 必须继续补）。"""

    def _report(self, tmp_path, branches):
        import json as _json

        reports = tmp_path / ".yuleosh" / "reports"
        reports.mkdir(parents=True)
        (reports / "c-coverage.json").write_text(_json.dumps({
            "files": [{
                "file": "src/demo/demo.c",
                "lines": [{
                    "line_number": n, "count": 1 if hit else 0,
                    "branches": [{"line_number": n, "count": 1 if hit else 0}],
                } for n, hit in branches],
            }],
        }), encoding="utf-8")

    def test_returns_none_without_report(self, tmp_path):
        from yuleosh.pipeline.step_handlers.test_codegen import _coverage_gap

        assert _coverage_gap(tmp_path) is None

    def test_reports_uncovered_branch_lines(self, tmp_path):
        from yuleosh.pipeline.step_handlers.test_codegen import _coverage_gap

        self._report(tmp_path, [(10, True), (20, False), (30, False)])

        gap = _coverage_gap(tmp_path)
        assert gap is not None
        assert gap["branch_rate"] < gap["threshold"]
        assert gap["files"][0]["file"] == "src/demo/demo.c"
        assert gap["files"][0]["lines"] == [20, 30]

    def test_returns_none_when_threshold_met(self, tmp_path):
        from yuleosh.pipeline.step_handlers.test_codegen import _coverage_gap

        self._report(tmp_path, [(n, True) for n in range(10)])

        assert _coverage_gap(tmp_path) is None


class TestGeneration:
    def test_strips_stray_code_fence(self):
        """多一层/重复围栏不能写进 .c（否则 gcc 报 stray '`'）。"""
        from yuleosh.pipeline.step_handlers.test_codegen import _strip_fence

        assert _strip_fence("```c\nint main(void) { return 0; }\n```") == (
            "int main(void) { return 0; }\n")
        assert _strip_fence("int x;\n```\n") == "int x;\n"

    def test_generates_builds_and_passes(self, tmp_path):
        project = _project(tmp_path)
        llm, calls = _llm_returning(_wrap_c("tests/test_demo.c", GOOD_TEST))
        session = _session(project, llm)

        report = json.loads(Path(step_test_codegen(session)).read_text())

        assert report["status"] == "passed"
        assert report["covered_requirements"] == ["RS-001"]
        assert report["tests"] == ["tests/test_demo.c"]
        assert calls["n"] == 1
        # 测试文件与构建接线都落盘
        assert (project / "tests" / "test_demo.c").is_file()
        assert "add_test(NAME test_demo" in (
            project / "tests" / "CMakeLists.txt").read_text()
        root = (project / "CMakeLists.txt").read_text()
        assert "enable_testing()" in root and "ENABLE_COVERAGE" in root

    def test_untraceable_tests_are_rejected(self, tmp_path):
        project = _project(tmp_path)
        no_annotation = GOOD_TEST.replace("// @req RS-001\n", "")
        llm, _ = _llm_returning(_wrap_c("tests/test_demo.c", no_annotation))
        session = _session(project, llm)
        with pytest.raises(PipelineStepError) as exc:
            step_test_codegen(session)
        assert "@req" in str(exc.value)

    def test_repairs_after_build_failure(self, tmp_path):
        project = _project(tmp_path)
        broken = "// @req RS-001\nthis is not C;\n"
        llm, calls = _llm_returning(
            _wrap_c("tests/test_demo.c", broken),
            _wrap_c("tests/test_demo.c", GOOD_TEST),
        )
        session = _session(project, llm)
        report = json.loads(Path(step_test_codegen(session)).read_text())
        assert report["status"] == "passed"
        assert report["attempts"] == 2
        assert calls["n"] == 2

    def test_fails_after_repair_budget(self, tmp_path):
        project = _project(tmp_path)
        broken = "// @req RS-001\nthis is not C;\n"
        llm, calls = _llm_returning(_wrap_c("tests/test_demo.c", broken))
        session = _session(project, llm)
        with pytest.raises(PipelineStepError):
            step_test_codegen(session)
        assert calls["n"] == 4  # 1 次生成 + 3 次修复（每次只修一个失败文件）

    def test_bootstraps_build_system_when_missing(self, tmp_path):
        """有源码但工程没有构建系统（spec-first / 切片回灌）→ 自动补骨架。"""
        project = _project(tmp_path)
        (project / "CMakeLists.txt").unlink()
        llm, _ = _llm_returning(_wrap_c("tests/test_demo.c", GOOD_TEST))
        session = _session(project, llm)

        report = json.loads(Path(step_test_codegen(session)).read_text())

        assert report["status"] == "passed"
        root = (project / "CMakeLists.txt").read_text()
        assert "cmake_minimum_required" in root
        assert "enable_testing()" in root and "ENABLE_COVERAGE" in root

    def test_headers_outside_src_include_are_visible(self, tmp_path):
        """头文件不在 ``src/include``（切片产物布局）时也要进 include 路径。"""
        project = _project(tmp_path)
        module = project / "src" / "demo_mod"
        module.mkdir()
        (module / "demo.h").write_text(HEADER, encoding="utf-8")
        (module / "demo.c").write_text(SOURCE, encoding="utf-8")
        (project / "src" / "demo.c").unlink()
        (project / "src" / "include" / "demo.h").unlink()
        llm, _ = _llm_returning(_wrap_c("tests/test_demo.c", GOOD_TEST))
        session = _session(project, llm)

        report = json.loads(Path(step_test_codegen(session)).read_text())

        assert report["status"] == "passed"
        wiring = (project / "tests" / "CMakeLists.txt").read_text()
        assert "src/demo_mod" in wiring

    def test_repair_round_only_rewrites_failed_files(self, tmp_path):
        """返修轮只重写失败文件，已通过的测试不能被改坏。

        2027-01-02 真跑：第 1 轮 11/12 通过，返修轮重写全部文件后把通过的
        改成语法错误（`return 1` 缺分号、对 void 接口比 E_OK），三轮预算
        全耗在自伤上，SWE.4 假红。
        """
        project = _project(tmp_path)
        failing = _wrap_c(
            "tests/test_a.c",
            "// @req RS-001\n#include <stdio.h>\n"
            "int main(void) { printf(\"FAIL a\\n\"); return 1; }\n",
        )
        idiomatic = _wrap_c(
            "tests/test_b.c",
            "// @req RS-001\n#include <stdio.h>\n"
            "int main(void) { printf(\"PASS b\\n\"); return 0; }\n",
        )
        # 第 2 轮试图把"已通过"的 test_b.c 也改坏 —— 必须被丢弃
        broken_b = _wrap_c(
            "tests/test_b.c",
            "// @req RS-001\n#include <stdio.h>\n"
            "int main(void) { return 0 }\n",
        )
        fixed_a = _wrap_c("tests/test_a.c", GOOD_TEST.replace("test_demo", "test_a"))
        llm, calls = _llm_returning(
            failing + idiomatic, broken_b + fixed_a, fixed_a + broken_b)
        session = _session(project, llm)

        step_test_codegen(session)

        assert calls["n"] >= 2
        content_b = (project / "tests" / "test_b.c").read_text()
        # 未被"改坏版本"（缺分号）覆盖，仍是原来那份通过的测试
        assert "return 0 }" not in content_b
        assert "PASS b" in content_b
