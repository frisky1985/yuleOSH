"""子 spec 逐份执行（subspec runner）单元测试。"""

from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest

from yuleosh.pipeline import subspec_runner


HEADER = """#ifndef SEAT_H
#define SEAT_H
void Seat_Init(void);
int Seat_GetPosition(void);
#endif
"""


def _prepare(tmp_path):
    """Create subspecs/index.json + two slice specs."""
    root = tmp_path / "subspecs"
    for slice_id in ("00-contracts", "01-pos"):
        (root / slice_id).mkdir(parents=True)
        (root / slice_id / "spec.md").write_text(
            f"# 子 Spec：{slice_id}\n\n## 1. 本切片需求\n\n### SCM-X-001: x\n- SHALL do\n",
            encoding="utf-8",
        )
    (root / "index.json").write_text(
        json.dumps({"order": ["00-contracts", "01-pos"], "slices": []}),
        encoding="utf-8",
    )
    return root


class _FakeEngine:
    def __init__(self, code_root, prompts, calls, slice_name, fail=False):
        self.code_root = code_root
        self.prompts = prompts
        self.calls = calls
        self.slice_name = slice_name
        self.fail = fail

    def generate(self, session, system_prompt, user_prompt):
        self.calls.append(session.name)
        self.prompts.append(user_prompt)
        if self.fail:
            raise RuntimeError("boom")
        out = self.code_root / "src" / "app"
        out.mkdir(parents=True, exist_ok=True)
        header = out / f"{session.name}.h"
        header.write_text(HEADER, encoding="utf-8")
        (out / f"{session.name}.c").write_text(
            "// @req SCM-X-001\nint x(void) { return 0; }\n", encoding="utf-8"
        )
        return SimpleNamespace(files=[SimpleNamespace(path=str(header))])


def test_interface_digest_collects_declarations(tmp_path):
    app = tmp_path / "src" / "app"
    app.mkdir(parents=True)
    (app / "Seat.h").write_text(HEADER, encoding="utf-8")

    digest = subspec_runner.interface_digest(tmp_path)

    assert "Seat.h" in digest
    assert "Seat_Init" in digest


def test_contract_gaps_surfaces_needs_markers(tmp_path):
    """实现自述缺失的接口要成为结构化证据（契约不完整的根因）。"""
    code_root = tmp_path / "code"
    (code_root / "ScmPosition").mkdir(parents=True)
    (code_root / "ScmPosition" / "ScmPosition.c").write_text(
        "// NEEDS: ScmPosition_ReadSensorPosition\n"
        "// NEEDS: ScmPosition_PeriodicControlEntry\n"
        "// NEEDS: ScmPosition_ReadSensorPosition\n"
        "// @req SCM-POS-001\n"
        "int ScmPosition_Init(void) { return 0; }\n",
        encoding="utf-8",
    )
    (code_root / "ScmPosition" / "ScmPosition.h").write_text(
        "int ScmPosition_Init(void);\n", encoding="utf-8")

    gaps = subspec_runner._contract_gaps(
        code_root, ["ScmPosition/ScmPosition.c"])

    assert gaps == ["ScmPosition_ReadSensorPosition",
                    "ScmPosition_PeriodicControlEntry"]


def test_run_subspecs_injects_prior_interfaces(tmp_path):
    _prepare(tmp_path)
    prompts: list[str] = []
    calls: list[str] = []

    def factory(code_root):
        return _FakeEngine(code_root, prompts, calls,
                           slice_name=calls[-1] if calls else "x")

    summary = subspec_runner.run_subspecs(
        tmp_path,
        engine_factory=factory,
        syntax_check=False,
    )

    assert summary["overall"] == "verified"
    assert calls == ["00-contracts", "01-pos"]
    assert "尚无已生成接口" in prompts[0]
    assert "Seat_Init" in prompts[1], "第二份必须看到前序切片导出的接口"
    on_disk = json.loads(
        (tmp_path / "artifacts" / "generated-code" / "subspec-run.json").read_text("utf-8")
    )
    assert on_disk["overall"] == "verified"


def test_failure_aborts_remaining_slices(tmp_path):
    _prepare(tmp_path)
    prompts: list[str] = []
    calls: list[str] = []

    def factory(code_root):
        fail = bool(calls)  # 第一份成功，第二份失败
        return _FakeEngine(code_root, prompts, calls, slice_name="x", fail=fail)

    summary = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False
    )

    assert summary["overall"] == "failed"
    assert [s["status"] for s in summary["slices"]] == ["verified", "failed"]


def test_failure_only_blocks_dependents(tmp_path):
    """Phase 4 失败隔离：一个切片失败只阻断其下游，独立切片继续执行。

    旧行为是 ``aborted=True`` 一路中止 —— 01-can 失败会把毫不相关的 05-pos
    也记成 skipped，既浪费生成，也看不清到底哪儿坏了。
    """
    root = _prepare(tmp_path)
    index = json.loads((root / "index.json").read_text("utf-8"))
    index["order"] = ["00-contracts", "01-pos", "02-mem"]
    index["slices"] = [
        {"slice_id": "00-contracts", "depends_on": []},
        {"slice_id": "01-pos", "depends_on": ["00-contracts"]},
        {"slice_id": "02-mem", "depends_on": []},
    ]
    for slice_id in ("01-pos", "02-mem"):
        (root / slice_id).mkdir(exist_ok=True)
        (root / slice_id / "spec.md").write_text(
            f"# 子 Spec：{slice_id}\n\n### SCM-X-001: x\n- SHALL do\n",
            encoding="utf-8",
        )
    (root / "index.json").write_text(json.dumps(index), encoding="utf-8")

    prompts: list[str] = []
    calls: list[str] = []

    class _SelectiveEngine(_FakeEngine):
        def generate(self, session, system_prompt, user_prompt):
            if session.name == "00-contracts":
                self.calls.append(session.name)
                raise RuntimeError("boom")
            return super().generate(session, system_prompt, user_prompt)

    def factory(code_root):
        return _SelectiveEngine(code_root, prompts, calls, slice_name="x")

    summary = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False
    )

    statuses = {s["slice_id"]: s["status"] for s in summary["slices"]}
    assert statuses["00-contracts"] == "failed"
    assert statuses["01-pos"] == "skipped", "依赖失败的切片必须跳过"
    assert statuses["02-mem"] == "verified", "独立切片不受前序失败影响"
    assert "00-contracts" in summary["slices"][1]["errors"][0]


def test_missing_index_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="spec slice"):
        subspec_runner.run_subspecs(tmp_path, syntax_check=False)


def test_resume_keeps_files_of_skipped_slices(tmp_path):
    """--resume 跳过的切片必须继承上次记录的累积产物（不得记成 []）。"""
    _prepare(tmp_path)
    prompts: list[str] = []
    calls: list[str] = []

    def factory(code_root):
        return _FakeEngine(code_root, prompts, calls, slice_name="x")

    first = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False
    )
    assert first["overall"] == "verified"

    calls.clear()
    second = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False, resume=True
    )

    assert calls == [], "全部已 verified，不应再调用引擎"
    for entry in second["slices"]:
        assert entry["files"], f"{entry['slice_id']} 的产物清单不得为空"
        assert any(f.endswith(".c") for f in entry["files"])
    on_disk = json.loads(
        (tmp_path / "artifacts" / "generated-code" / "subspec-run.json").read_text("utf-8")
    )
    assert all(s["files"] for s in on_disk["slices"]), "落盘记录同样不得为空"


def test_slice_requirement_ids_parsed_from_headings():
    text = "# 子 Spec\n\n### SCM-POS-001: 位置调节\n- SHALL foo\n\n" \
           "#### SCM-MEM-002.1: 记忆\n- SHALL bar\n\n### 1. 非需求标题\n"
    assert subspec_runner.slice_requirement_ids(text) == [
        "SCM-POS-001", "SCM-MEM-002.1",
    ]


def test_uncovered_requirement_fails_slice(tmp_path):
    """切片声明的需求没有 @req 落地时必须判失败，不得假装 verified。"""
    _prepare(tmp_path)
    (tmp_path / "subspecs" / "01-pos" / "spec.md").write_text(
        "# 子 Spec：01-pos\n\n### SCM-XX-002: 代码里从未注解的需求\n- SHALL foo\n",
        encoding="utf-8",
    )
    prompts: list[str] = []
    calls: list[str] = []

    def factory(code_root):
        return _FakeEngine(code_root, prompts, calls, slice_name="x")

    summary = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False
    )

    assert [s["status"] for s in summary["slices"]] == ["verified", "failed"]
    err = summary["slices"][1]["errors"][0]
    assert "SCM-XX-002" in err and "未覆盖" in err


def test_requirement_audit_can_be_disabled(tmp_path):
    _prepare(tmp_path)
    (tmp_path / "subspecs" / "01-pos" / "spec.md").write_text(
        "# 子 Spec：01-pos\n\n### SCM-XX-002: 未注解的需求\n- SHALL foo\n",
        encoding="utf-8",
    )
    prompts: list[str] = []
    calls: list[str] = []

    def factory(code_root):
        return _FakeEngine(code_root, prompts, calls, slice_name="x")

    summary = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False,
        audit_requirements=False,
    )

    assert summary["overall"] == "verified"


# ── 链接级验证（2026-12-31）──────────────────────────────────────────

needs_gcc = pytest.mark.skipif(
    shutil.which("gcc") is None or shutil.which("nm") is None,
    reason="需要 gcc + nm",
)


@needs_gcc
def test_link_check_catches_duplicate_symbol(tmp_path):
    """两个文件定义同一全局函数：各自语法都合法，链接必须报重复定义。"""
    code = tmp_path / "out"
    (code / "a").mkdir(parents=True)
    (code / "b").mkdir()
    (code / "a" / "X.h").write_text(
        "#ifndef X_H\n#define X_H\nvoid X_Init(void);\n#endif\n", encoding="utf-8"
    )
    (code / "a" / "X.c").write_text(
        '#include "X.h"\nvoid X_Init(void) { }\n', encoding="utf-8"
    )
    (code / "b" / "Y.c").write_text("void X_Init(void) { }\n", encoding="utf-8")

    errors = subspec_runner._verify_generated(code)

    assert any("multiple definition" in e for e in errors), errors


@needs_gcc
def test_link_check_catches_declared_but_unimplemented(tmp_path):
    """头里声明了接口、没有任何 .c 实现 → 必须报链接级缺口。"""
    code = tmp_path / "out"
    code.mkdir()
    (code / "X.h").write_text(
        "#ifndef X_H\n#define X_H\nvoid X_Init(void);\n#endif\n", encoding="utf-8"
    )
    (code / "X.c").write_text("int x_unused(void) { return 0; }\n", encoding="utf-8")

    errors = subspec_runner._verify_generated(code)

    assert any("X_Init" in e for e in errors), errors


@needs_gcc
def test_link_check_passes_when_interface_is_implemented(tmp_path):
    code = tmp_path / "out"
    code.mkdir()
    (code / "X.h").write_text(
        "#ifndef X_H\n#define X_H\nvoid X_Init(void);\n#endif\n", encoding="utf-8"
    )
    (code / "X.c").write_text(
        '#include "X.h"\nvoid X_Init(void) { }\n', encoding="utf-8"
    )

    assert subspec_runner._verify_generated(code) == []


def test_declared_functions_handles_multiline_prototypes(tmp_path):
    """多行原型也必须算"已声明"，否则漏报"声明了没实现"。"""
    (tmp_path / "X.h").write_text(
        "#ifndef X_H\n#define X_H\n"
        "Std_ReturnType X_Parse(uint8_t frame,\n"
        "                       uint8_t dlc);\n"
        "void X_MainFunction(void);\n"
        "#endif\n",
        encoding="utf-8",
    )

    assert subspec_runner._declared_functions(tmp_path) == {
        "X_Parse", "X_MainFunction",
    }


def test_declared_functions_ignores_typedefs_and_comments(tmp_path):
    (tmp_path / "X.h").write_text(
        "/* void X_Ghost(void); */\n"
        "typedef void (*X_CallbackType)(uint8_t);\n"
        "static inline void X_Inline(void) { }\n"
        "void X_Real(void);\n",
        encoding="utf-8",
    )

    assert subspec_runner._declared_functions(tmp_path) == {"X_Real"}


def test_bsw_api_digest_includes_struct_fields(tmp_path):
    """只给类型名不够：模型会猜字段名（Can_PduType 的 id vs Id）。"""
    bsw = tmp_path / "src" / "bsw"
    bsw.mkdir(parents=True)
    (bsw / "Can.h").write_text(
        "typedef uint8 Can_ControllerType;\n"
        "typedef struct\n{\n    uint32 Id;\n    uint8  Length;\n    uint8  Data[8];\n"
        "} Can_PduType;\n"
        "typedef enum\n{\n    CAN_CS_UNINIT = 0,\n    CAN_CS_STARTED = 1\n"
        "} Can_ControllerStateType;\n"
        "Std_ReturnType Can_Write(Can_ControllerType Controller, const Can_PduType *PduInfo);\n",
        encoding="utf-8",
    )

    digest = subspec_runner._bsw_api_digest(tmp_path)

    assert "Can_PduType{Id, Length, Data[8]}" in digest, "数组维度必须保留"
    assert "Can_ControllerStateType{CAN_CS_UNINIT, CAN_CS_STARTED}" in digest
    assert "Can_Write" in digest


@needs_gcc
def test_ownership_violation_fails_even_with_link_check(tmp_path):
    """回归：链接检查曾用 `errors =` 覆盖契约/所有权错误，导致假绿。"""
    root = _prepare(tmp_path)
    (root / "index.json").write_text(
        json.dumps({
            "order": ["00-contracts"],
            "slices": [{
                "slice_id": "00-contracts",
                "requirement_ids": ["SCM-X-001"],
            }],
            "ownership": [{
                "state": "platform_mode",
                "type": "uint8_t",
                "owner": "X",
                "init": "0",
                "requirement_ids": ["SCM-X-001"],
            }],
        }),
        encoding="utf-8",
    )

    summary = subspec_runner.run_subspecs(
        tmp_path,
        engine_factory=lambda code_root: _FakeEngine(
            code_root, [], [], slice_name="x"
        ),
        max_slices=1,
        syntax_check=True,
        audit_requirements=False,
    )

    assert summary["overall"] == "failed"
    assert "platform_mode" in json.dumps(summary, ensure_ascii=False)


def test_ownership_accepts_common_c_naming():
    """spec 写 platform_mode，C 里写 Scm_Platform_Mode 也算落实。"""
    from yuleosh.pipeline.spec_contract import _state_pattern

    assert _state_pattern("platform_mode").search("static uint8_t Scm_Platform_Mode;")
    assert _state_pattern("platform_mode").search("s_platform_mode = 1;")
    assert _state_pattern("platform_mode").search("PlatformMode = 1;")
    assert _state_pattern("platform_mode").search("static uint8_t ScmPlatform_Mode;")
    assert not _state_pattern("platform_mode").search("platform_mode_cnt = 1;")
