#!/usr/bin/env python3
"""逐文件生成（codegen file-by-file）单元测试。

覆盖 2026-12-28 方案 B + A：
- 开启后先取文件清单，再逐文件各调用一次；
- 清单阶段必须带拆分约束（单 .c 单职责、行数上限）；
- 单文件被截断时带"压缩到 N 行"约束重试一次；
- 单文件完整但超出行数上限时保留首个结果，不整文件重生成；
- 清单超出文件上限时全量生成，不静默截断；
- 清单为空时回退单次生成（保持旧行为）；
- 环境变量与构造参数两种开启方式；
- 单文件输出为空时跳过该文件而不整体失败。
"""

from types import SimpleNamespace

from yuleosh.codegen.engine import CodegenEngine


def _resp(text: str) -> dict:
    return {"content": text}


def _fake_verifier(*args, **kwargs) -> dict:
    return {"ok": True, "command": "fake", "returncode": 0}


def _session(tmp_path) -> SimpleNamespace:
    spec = tmp_path / "spec.md"
    spec.write_text("# spec\n", encoding="utf-8")
    return SimpleNamespace(
        project_dir=str(tmp_path), name="t", spec_path=str(spec)
    )


def test_file_by_file_generates_each_file(tmp_path):
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp(
                "### FILE: src/seat.h — 座椅控制接口\n"
                "### FILE: src/seat.c — 座椅控制实现\n"
            )
        if "目标文件：src/seat.h" in user_prompt:
            return _resp(
                "### FILE: src/seat.h\n```c\n"
                "#ifndef SEAT_H\n#define SEAT_H\n#endif\n```\n"
            )
        return _resp(
            "### FILE: src/seat.c\n```c\n"
            "int seat_init(void) { return 0; }\n```\n"
        )

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert len(calls) == 3, "清单 1 次 + 每文件 1 次"
    assert "目标文件：src/seat.h" in calls[1]
    assert "目标文件：src/seat.c" in calls[2]
    assert (tmp_path / "out" / "src" / "seat.h").exists()
    assert (tmp_path / "out" / "src" / "seat.c").exists()
    assert len(result.files) == 2


def test_plan_prompt_requires_single_responsibility_split(tmp_path):
    seen: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        seen.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp("### FILE: src/a.c — 甲\n")
        return _resp("### FILE: src/a.c\n```c\nint a(void) { return 0; }\n```\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    engine.generate(_session(tmp_path), "sys", "需求上下文")

    plan_prompt = seen[0]
    assert "一个功能职责" in plan_prompt
    assert "300 行以内" in plan_prompt, "清单阶段必须限制单文件行数"


def test_truncated_single_file_retries_with_tighter_budget(tmp_path):
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp("### FILE: src/big.c — 大文件\n")
        if "修正要求" in user_prompt:
            # 重试后返回完整文件
            return _resp(
                "### FILE: src/big.c\n```c\nint big(void) { return 1; }\n```\n"
            )
        # 首次返回花括号不平衡的截断内容
        return _resp("### FILE: src/big.c\n```c\nint big(void) {\n  if (x) {\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert len(calls) >= 3, "清单 + 首次 + 截断重试"
    assert any("压缩到 300 行以内" in c for c in calls), "截断重试必须带压缩约束"
    written = (tmp_path / "out" / "src" / "big.c").read_text(encoding="utf-8")
    assert "return 1" in written, "必须写盘重试后的完整内容"


def test_too_long_but_complete_file_is_kept_without_retry(tmp_path, monkeypatch):
    """完整但超行数上限时保留首个结果，不再整文件重生成（2026-12-30）。

    行数上限只是拆分指导；"压缩重试"会把本来完整的实现压成半截，
    既白花一次调用又更容易失败。
    """
    monkeypatch.setenv("YULEOSH_CODEGEN_MAX_LINES", "5")
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp("### FILE: src/long.c — 长文件\n")
        if "修正要求" in user_prompt:
            return _resp("### FILE: src/long.c\n```c\nint f(void){return 0;}\n```\n")
        body = "\n".join(f"int v{i} = {i};" for i in range(10))
        return _resp(f"### FILE: src/long.c\n```c\n{body}\nint f(void){{return 0;}}\n```\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert len(calls) == 3, "清单 + 自动补齐的同名 .h + 单文件，超长但完整不重试"
    assert not any("修正要求" in c for c in calls), "完整内容不得触发压缩重试"
    written = (tmp_path / "out" / "src" / "long.c").read_text(encoding="utf-8")
    assert "int v9 = 9;" in written, "必须保留完整的首次输出"


def test_falls_back_to_single_shot_when_plan_empty(tmp_path):
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp("")
        return _resp(
            "### FILE: src/only.c\n```c\nint only(void) { return 1; }\n```\n"
        )

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert len(calls) == 2, "清单为空后回退单次生成"
    assert (tmp_path / "out" / "src" / "only.c").exists()


def test_skips_file_with_empty_single_output(tmp_path):
    def client(system_prompt, user_prompt, **kwargs):
        if "只输出文件清单" in user_prompt:
            return _resp(
                "### FILE: src/a.c — 甲\n### FILE: src/b.c — 乙\n"
            )
        if "目标文件：src/a.c" in user_prompt:
            return _resp("")
        return _resp("### FILE: src/b.c\n```c\nint b(void) { return 2; }\n```\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert (tmp_path / "out" / "src" / "b.c").exists()
    assert not (tmp_path / "out" / "src" / "a.c").exists()


def test_env_var_enables_file_by_file(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_CODEGEN_FILE_BY_FILE", "1")
    engine = CodegenEngine(output_dir=tmp_path / "out")
    assert engine.file_by_file is True


def test_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("YULEOSH_CODEGEN_FILE_BY_FILE", raising=False)
    engine = CodegenEngine(output_dir=tmp_path / "out")
    assert engine.file_by_file is False


def test_c_file_gets_sibling_header_contract(tmp_path):
    """生成 .c 时必须注入已生成同名 .h 的内容，避免签名漂移。"""
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp(
                "### FILE: src/seat.h — 接口\n### FILE: src/seat.c — 实现\n"
            )
        if "目标文件：src/seat.h" in user_prompt:
            return _resp(
                "### FILE: src/seat.h\n```c\n"
                "#ifndef SEAT_H\n#define SEAT_H\n"
                "void Seat_Init(void);\nint Seat_GetPosition(void);\n#endif\n```\n"
            )
        return _resp(
            "### FILE: src/seat.c\n```c\n"
            "void Seat_Init(void) { }\nint Seat_GetPosition(void) { return 0; }\n```\n"
        )

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    engine.generate(_session(tmp_path), "sys", "需求上下文")

    c_prompt = calls[2]
    assert "头文件契约" in c_prompt
    assert "void Seat_Init(void);" in c_prompt, "头文件声明必须注入 .c 的 prompt"
    assert "禁止改动" in c_prompt


def test_missing_header_is_created_before_c(tmp_path):
    """清单只给 .c 时，自动补齐同名 .h 并先生成（否则 #include 找不到头）。"""
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp("### FILE: src/a.c — 实现\n")
        if "目标文件：src/a.h" in user_prompt:
            return _resp("### FILE: src/a.h\n```c\nvoid A_Init(void);\n```\n")
        return _resp("### FILE: src/a.c\n```c\nvoid A_Init(void) { }\n```\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert "目标文件：src/a.h" in calls[1], "头文件必须先于 .c 生成"
    assert "目标文件：src/a.c" in calls[2]
    assert (tmp_path / "out" / "src" / "a.h").exists()


def test_plan_beyond_max_files_is_not_silently_dropped(tmp_path, monkeypatch):
    """清单超出上限时全量生成，不再静默截断（2026-12-30）。

    旧逻辑按文件数截断，配合"头文件前置"会把清单剪成只剩一组实现，
    却仍语法全绿 → 切片被误判 verified。
    """
    monkeypatch.setenv("YULEOSH_CODEGEN_MAX_FILES", "1")
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp(
                "### FILE: src/a.c — 甲\n### FILE: src/b.c — 乙\n"
            )
        if "目标文件：src/a.h" in user_prompt:
            return _resp("### FILE: src/a.h\n```c\nint a(void);\n```\n")
        if "目标文件：src/b.h" in user_prompt:
            return _resp("### FILE: src/b.h\n```c\nint b(void);\n```\n")
        if "目标文件：src/a.c" in user_prompt:
            return _resp("### FILE: src/a.c\n```c\nint a(void) { return 0; }\n```\n")
        return _resp("### FILE: src/b.c\n```c\nint b(void) { return 2; }\n```\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert (tmp_path / "out" / "src" / "a.c").exists()
    assert (tmp_path / "out" / "src" / "b.c").exists(), "超出上限的文件也必须生成"
    assert (tmp_path / "out" / "src" / "a.h").exists()
    assert (tmp_path / "out" / "src" / "b.h").exists()
    assert len(calls) == 5, "清单 1 次 + 每个文件 1 次（共 4 个文件）"


def test_pure_type_header_is_generated(tmp_path):
    """纯类型头（没有同名 .c）必须生成，不得当成孤立头丢掉。

    这类头（如 Scm_Contract_Types.h）常被其它文件 #include，丢掉会让
    实现文件 `fatal error: ... No such file`，只能靠 repair 轮兜回来。
    """
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp(
                "### FILE: src/types.h — 公共类型\n### FILE: src/a.c — 实现\n"
            )
        if "目标文件：src/types.h" in user_prompt:
            return _resp("### FILE: src/types.h\n```c\ntypedef int A_Type;\n```\n")
        if "目标文件：src/a.h" in user_prompt:
            return _resp("### FILE: src/a.h\n```c\nvoid A_Init(void);\n```\n")
        return _resp("### FILE: src/a.c\n```c\nvoid A_Init(void) { }\n```\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert (tmp_path / "out" / "src" / "types.h").exists(), "纯类型头必须落盘"


def test_finish_reason_length_triggers_retry(tmp_path):
    """finish_reason=length 是权威截断信号：即使花括号平衡也必须重试。"""
    calls: list[str] = []
    complete = "### FILE: src/a.c\n```c\nint a(void) { return 0; }\n```\n"

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return {"content": "### FILE: src/a.c — 实现\n", "finish_reason": "stop"}
        if "修正要求" in user_prompt:
            return {"content": complete, "finish_reason": "stop"}
        # 正文完全闭合、看起来"完整"，但服务端说撞到 max_tokens
        return {"content": complete, "finish_reason": "length"}

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert any("修正要求" in c for c in calls), "权威信号命中也必须走压缩重试"


def test_no_retry_when_finish_reason_is_stop(tmp_path):
    """服务端说正常结束且正文完整时不重试（避免无谓调用）。"""
    calls: list[str] = []
    complete = "### FILE: src/a.c\n```c\nint a(void) { return 0; }\n```\n"

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return {"content": "### FILE: src/a.c — 实现\n", "finish_reason": "stop"}
        return {"content": complete, "finish_reason": "stop"}

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert not any("修正要求" in c for c in calls)


def test_plan_entry_without_suffix_is_ignored(tmp_path):
    """清单里的无扩展名路径（实测出现过 `### FILE: 00`）必须丢弃。

    否则会落盘成一个名叫 `00` 的文件，验证器判"无源文件"直接假绿。
    """
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp("### FILE: 00 — 垃圾行\n### FILE: src/a.c — 实现\n")
        if "目标文件：src/a.h" in user_prompt:
            return _resp("### FILE: src/a.h\n```c\nint a(void);\n```\n")
        return _resp("### FILE: src/a.c\n```c\nint a(void) { return 0; }\n```\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert not (tmp_path / "out" / "00").exists(), "无扩展名的清单行不得落盘"
    assert (tmp_path / "out" / "src" / "a.c").exists()


# ── 上下文分片（2026-12-29 方案 B）────────────────────────────────────


def _long_context() -> str:
    """构造超长需求上下文：6 个需求段落，每段约 300 字符。"""
    blocks = []
    for i in range(1, 7):
        body = "。".join(
            [f"SCM-REQ-00{i} 的第{j}条约束：系统应在规定时间内完成动作" for j in range(8)]
        )
        blocks.append(f"### SCM-REQ-00{i}: 需求 {i}\n- {body}\n")
    return "# 座椅控制器规格\n\n" + "\n".join(blocks)


def test_truncate_context_keeps_relevant_blocks(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_CODEGEN_CONTEXT_CHARS", "1200")
    engine = CodegenEngine(output_dir=tmp_path / "out")
    context = _long_context()
    assert len(context) > engine.file_by_file_context_chars

    prompt = engine._truncate_context(context, focus="src/Seat_Memory.c 记忆功能")

    assert "上下文已截断以满足单文件输出预算" in prompt
    assert "SCM-REQ-006" in prompt, "相关需求段落必须保留"
    assert "省略" in prompt, "被省略的段落必须显式列出，便于审计"
    assert len(prompt) < len(context)


def test_truncate_context_falls_back_without_headings(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_CODEGEN_CONTEXT_CHARS", "200")
    engine = CodegenEngine(output_dir=tmp_path / "out")

    prompt = engine._truncate_context("无标题的长文本 " * 100, focus="src/a.c")

    assert "上下文已截断以满足单文件输出预算" in prompt
    assert len(prompt) <= 200 + 100


def test_truncate_context_leaves_short_prompt_untouched(tmp_path, monkeypatch):
    monkeypatch.setenv("YULEOSH_CODEGEN_CONTEXT_CHARS", "12000")
    engine = CodegenEngine(output_dir=tmp_path / "out")
    context = "### SCM-REQ-001: 短上下文\n- 只有一条\n"

    assert engine._truncate_context(context, focus="src/a.c") == context



def test_frozen_paths_are_never_generated_or_overwritten(tmp_path):
    """契约头由工具生成：清单里出现也必须跳过，模型输出也必须丢弃。"""
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return _resp("### FILE: src/a.h — 契约头\n### FILE: src/a.c — 实现\n")
        if "目标文件：src/a.c" in user_prompt:
            # 模型顺手改写冻结头 + 给出实现
            return _resp(
                "### FILE: src/a.h\n```c\n#ifndef A_H\n#define A_H\n"
                "#include \"a.h\"\n#endif\n```\n"
                "### FILE: src/a.c\n```c\n// @req SCM-X-001\nint a(void) { return 0; }\n```\n"
            )
        return _resp("")

    contract = tmp_path / "out" / "src" / "a.h"
    contract.parent.mkdir(parents=True)
    contract.write_text("#ifndef A_H\n#define A_H\nint a(void);\n#endif\n", encoding="utf-8")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
        frozen_paths=["src/a.h"],
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert not any("目标文件：src/a.h" in p for p in calls), "冻结文件不应进入生成清单"
    assert contract.read_text("utf-8") == (
        "#ifndef A_H\n#define A_H\nint a(void);\n#endif\n"
    ), "冻结头不得被模型改写"
    assert (tmp_path / "out" / "src" / "a.c").exists()
    assert result.status == "verified"


def test_scope_dirs_drop_out_of_slice_writes(tmp_path):
    """越界实现（平台切片顺手写 CAN 模块）必须被硬丢弃，不能写盘。"""
    def client(system_prompt, user_prompt, **kwargs):
        if "只输出文件清单" in user_prompt:
            return _resp("### FILE: ScmCan/ScmCan.c — 越界\n")
        if "目标文件：ScmCan/ScmCan.c" in user_prompt:
            return _resp("### FILE: a.c\n```c\nint a(void) { return 0; }\n```\n")
        return _resp("### FILE: ScmCan/ScmCan.c\n```c\nint a(void) { return 0; }\n```\n")

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
        scope_dirs=["ScmPlatform"],
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert not (tmp_path / "out" / "ScmCan" / "ScmCan.c").exists()
    assert result.status != "verified"


def test_in_scope_handles_absolute_paths(tmp_path):
    """单轮回退会给绝对路径：必须相对 output_dir 判断，否则本切片文件被误丢。"""
    engine = CodegenEngine(
        output_dir=tmp_path / "out", file_by_file=True, scope_dirs=["ScmPlatform"],
    )
    inside = str((tmp_path / "out" / "ScmPlatform" / "A.c").resolve())
    outside = str((tmp_path / "out" / "ScmCan" / "B.c").resolve())

    assert engine._in_scope(inside)
    assert not engine._in_scope("ScmCan/B.c")
    assert engine._in_scope(inside), "切片内绝对路径不得被误判越界"


def test_unparseable_output_retries_once(tmp_path):
    """模型只回说明文字时不静默丢文件，按格式错误重试一次。"""
    calls: list[str] = []

    def client(system_prompt, user_prompt, **kwargs):
        calls.append(user_prompt)
        if "只输出文件清单" in user_prompt:
            return {"content": "### FILE: src/a.c — 实现\n", "finish_reason": "stop"}
        if "格式修正" in user_prompt:
            return {
                "content": "### FILE: src/a.c\n```c\nint a(void) { return 0; }\n```\n",
                "finish_reason": "stop",
            }
        return {"content": "好的，我来实现这个文件。", "finish_reason": "stop"}

    engine = CodegenEngine(
        output_dir=tmp_path / "out",
        llm_client=client,
        verifier=_fake_verifier,
        file_by_file=True,
    )
    result = engine.generate(_session(tmp_path), "sys", "需求上下文")

    assert result.status == "verified"
    assert (tmp_path / "out" / "src" / "a.c").exists()
    assert any("格式修正" in c for c in calls)
