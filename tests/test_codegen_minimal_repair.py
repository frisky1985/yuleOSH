"""repair 轮最小改动范围（2026-12-29）单元测试。

目标：验证失败时只重写错误点名的文件，其余文件在磁盘上保持不变；
错误无法解析出文件时回退整轮生成。
"""

from __future__ import annotations

import pytest

from yuleosh.codegen.engine import CodegenEngine, GeneratedFile


def _resp(text: str) -> dict:
    return {"content": text, "usage": {"total_tokens": 10}}


def _session(tmp_path):
    from types import SimpleNamespace

    spec = tmp_path / "spec.md"
    spec.write_text("### SCM-POS-001: x\n- The system SHALL work.\n", encoding="utf-8")
    return SimpleNamespace(
        project_dir=str(tmp_path),
        name="seat",
        spec_path=str(spec),
    )


PLAN = (
    "### FILE: src/a.h — 接口\n"
    "### FILE: src/a.c — 实现\n"
    "### FILE: src/b.h — 接口\n"
    "### FILE: src/b.c — 实现\n"
)


def _make_client(calls: list[str], *, repair_payload: str | None = None):
    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp(PLAN)
        if "只修复这一个文件" in user_prompt:
            return _resp(repair_payload if repair_payload is not None else (
                "### FILE: src/a.c\n```c\n/* fixed */\nint a(void) { return 1; }\n```\n"
            ))
        if "目标文件：src/a.h" in user_prompt:
            return _resp("### FILE: src/a.h\n```c\nint a(void);\n```\n")
        if "目标文件：src/b.h" in user_prompt:
            return _resp("### FILE: src/b.h\n```c\nint b(void);\n```\n")
        if "目标文件：src/a.c" in user_prompt:
            return _resp("### FILE: src/a.c\n```c\nint a(void) { return 0; }\n```\n")
        return _resp("### FILE: src/b.c\n```c\nint b(void) { return 0; }\n```\n")

    return client


def test_repair_only_touches_error_file(tmp_path):
    calls: list[str] = []
    verify_calls = [0]

    def verifier(files, **kwargs):
        verify_calls[0] += 1
        if verify_calls[0] == 1:
            return {"ok": False, "command": "gcc",
                    "errors": "src/a.c:1:5: error: expected ';' before '}'"}
        return {"ok": True, "command": "gcc", "errors": ""}

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=_make_client(calls),
        verifier=verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    repair_calls = [c for c in calls if "只修复这一个文件" in c]
    assert len(repair_calls) == 2, "同模块 .h 与 .c 各修一次（先 .h 后 .c）"
    assert any("文件：src/a.h" in c for c in repair_calls)
    assert any("文件：src/a.c" in c for c in repair_calls)
    assert "### FILE: src/a.h" in repair_calls[0], "先修头文件"
    assert "### FILE: src/a.c" in repair_calls[1], "再修实现"

    fixed = (tmp_path / "out" / "src" / "a.c").read_text(encoding="utf-8")
    untouched = (tmp_path / "out" / "src" / "b.c").read_text(encoding="utf-8")
    assert "fixed" in fixed
    assert "fixed" not in untouched, "未报错的文件必须保持冻结"
    assert result.status == "verified"


def test_repair_falls_back_when_error_has_no_path(tmp_path):
    calls: list[str] = []
    verify_calls = [0]

    def verifier(files, **kwargs):
        verify_calls[0] += 1
        if verify_calls[0] == 1:
            return {"ok": False, "command": "gcc",
                    "errors": "linker failed: undefined reference to `foo'"}
        return {"ok": True, "command": "gcc", "errors": ""}

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=_make_client(calls),
        verifier=verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert not [c for c in calls if "只修复这一个文件" in c], "解析不到文件时回退整轮"
    assert result.status == "verified"


def test_minimal_repair_can_be_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_CODEGEN_MINIMAL_REPAIR", "0")
    calls: list[str] = []
    verify_calls = [0]

    def verifier(files, **kwargs):
        verify_calls[0] += 1
        if verify_calls[0] == 1:
            return {"ok": False, "command": "gcc", "errors": "src/a.c:1: error: x"}
        return {"ok": True, "command": "gcc", "errors": ""}

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=_make_client(calls),
        verifier=verifier,
        file_by_file=True,
    )
    engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert not [c for c in calls if "只修复这一个文件" in c]


def test_repair_targets_resolution(tmp_path):
    out = tmp_path / "out" / "src"
    out.mkdir(parents=True)
    (out / "seat.c").write_text("int x;", encoding="utf-8")
    engine = CodegenEngine(output_dir=tmp_path / "out")

    errors = "src/seat.c:12:3: error: expected ';'\n/tmp/out/src/seat.c:14: error: y"
    assert engine._repair_targets(errors, tmp_path / "out") == ["src/seat.c"]
    assert engine._repair_targets("no paths here", tmp_path / "out") == []
