"""spec 接口契约与状态所有权（确定性解析/渲染/审计）单元测试。"""

from __future__ import annotations

import json
from types import SimpleNamespace

from yuleosh.pipeline import spec_contract
from yuleosh.pipeline.spec_contract import (
    Interface,
    OwnedState,
    audit_headers,
    audit_layout,
    audit_ownership,
    parse_interfaces,
    parse_ownership,
    render_header,
    select_contracts,
    write_headers,
)

SPEC = """# 座椅控制器

## 2. 需求

### SCM-POS-001: 滑轨位置调节

- SHALL 支持前后调节

## 8. 接口契约

### INTERFACE: SeatPosition
```c
// @req SCM-POS-001
Std_ReturnType Seat_Pos_Init(const void *config);
sint16 Seat_Pos_GetPosition(void);
void Seat_Pos_MainFunction(void);
```

### INTERFACE: SeatMemory
```c
/* @req SCM-MEM-001 */
Std_ReturnType Seat_Mem_Init(const void *config);
```

## 9. 状态所有权

| 状态 | 类型 | 所有者 | 初值 | 需求 |
| --- | --- | --- | --- | --- |
| seat_position_mm | sint16 | SeatPosition | 0 | SCM-POS-001 |
| seat_memory_index | uint8 | SeatMemory | 0 | SCM-MEM-001 |
"""


def test_parse_interfaces_extracts_module_and_prototypes():
    interfaces = parse_interfaces(SPEC)

    assert [i.module for i in interfaces] == ["SeatPosition", "SeatMemory"]
    assert interfaces[0].prototypes == [
        "Std_ReturnType Seat_Pos_Init(const void *config);",
        "sint16 Seat_Pos_GetPosition(void);",
        "void Seat_Pos_MainFunction(void);",
    ]
    assert interfaces[0].requirement_ids == ["SCM-POS-001"]
    assert interfaces[0].header_path() == "SeatPosition/SeatPosition.h"


def test_parse_interfaces_ignores_comments_and_typedefs():
    text = """### INTERFACE: X
```c
/* 头部注释 */
typedef struct { int a; } X_Type;
#define X_MAX 3
void X_Init(void);
```
"""
    interfaces = parse_interfaces(text)

    assert len(interfaces) == 1
    assert interfaces[0].prototypes == ["void X_Init(void);"]


def test_parse_ownership_reads_table():
    states = parse_ownership(SPEC)

    assert [(s.state, s.owner) for s in states] == [
        ("seat_position_mm", "SeatPosition"),
        ("seat_memory_index", "SeatMemory"),
    ]
    assert states[0].type == "sint16"
    assert states[0].requirement_ids == ["SCM-POS-001"]


def test_render_header_is_deterministic_and_guarded():
    iface = parse_interfaces(SPEC)[0]

    first = render_header(iface)
    second = render_header(iface)

    assert first == second, "同一契约必须逐字节可复现"
    assert "#ifndef SEAT_POSITION_H" in first
    assert '#include "Std_Types.h"' in first
    assert "// @req SCM-POS-001" in first
    assert "void Seat_Pos_MainFunction(void);" in first


def test_render_header_can_skip_std_types():
    iface = Interface(module="Plain", prototypes=["void Plain_Init(void);"])

    text = render_header(iface, include_std_types=False)

    assert "Std_Types.h" not in text
    assert "#include <stdint.h>" in text


def test_write_headers_creates_module_dir(tmp_path):
    iface = parse_interfaces(SPEC)[0]

    written = write_headers([iface], tmp_path, include_std_types=False)

    assert "SeatPosition/SeatPosition.h" in written
    assert (tmp_path / "SeatPosition" / "SeatPosition.h").exists()


def test_audit_headers_detects_missing_prototype(tmp_path):
    iface = parse_interfaces(SPEC)[0]
    write_headers([iface], tmp_path, include_std_types=False)
    header = tmp_path / "SeatPosition" / "SeatPosition.h"
    header.write_text("void Seat_Pos_MainFunction(void);\n", encoding="utf-8")

    errors, _ = audit_headers([iface], tmp_path)

    assert any("Seat_Pos_Init" in e for e in errors), errors


def test_audit_layout_flags_missing_impl_and_stray_header(tmp_path):
    iface = parse_interfaces(SPEC)[0]
    write_headers([iface], tmp_path, include_std_types=False)
    (tmp_path / iface.header_name).write_text("// stray\n", encoding="utf-8")

    errors = audit_layout([iface], tmp_path)

    assert any("根目录" in e for e in errors), errors
    assert any("没有实现文件" in e for e in errors), errors


def test_audit_layout_passes_when_module_has_c(tmp_path):
    iface = parse_interfaces(SPEC)[0]
    write_headers([iface], tmp_path, include_std_types=False)
    (tmp_path / "SeatPosition" / "Seat_Pos.c").write_text("", encoding="utf-8")

    assert audit_layout([iface], tmp_path) == []


def test_audit_ownership_flags_second_holder(tmp_path):
    (tmp_path / "SeatPosition").mkdir()
    (tmp_path / "SeatMemory").mkdir()
    (tmp_path / "SeatPosition" / "a.c").write_text(
        "static sint16 seat_position_mm;\n", encoding="utf-8"
    )
    (tmp_path / "SeatMemory" / "b.c").write_text(
        "sint16 seat_position_mm_copy(void) { return seat_position_mm; }\n",
        encoding="utf-8",
    )
    states = [
        OwnedState("seat_position_mm", "sint16", "SeatPosition", "0", ["SCM-POS-001"])
    ]

    errors = audit_ownership(states, tmp_path)

    assert any("多个模块持有" in e for e in errors), errors


def test_audit_ownership_flags_missing_state(tmp_path):
    (tmp_path / "SeatPosition").mkdir()
    (tmp_path / "SeatPosition" / "a.c").write_text("void x(void) {}\n", encoding="utf-8")
    states = [
        OwnedState("seat_position_mm", "sint16", "SeatPosition", "0", ["SCM-POS-001"])
    ]

    errors = audit_ownership(states, tmp_path)

    assert any("未落实" in e for e in errors), errors


def test_select_contracts_by_requirement():
    interfaces = parse_interfaces(SPEC)
    states = parse_ownership(SPEC)

    picked_ifaces, picked_states = select_contracts(
        interfaces, states, ["SCM-MEM-001"]
    )

    assert [i.module for i in picked_ifaces] == ["SeatMemory"]
    assert [s.state for s in picked_states] == ["seat_memory_index"]


# ── 与切片流水线的集成（write_subspecs → runner 冻结）─────────────────


def test_write_subspecs_embeds_frozen_contract(tmp_path):
    from yuleosh.pipeline.spec_slicing import write_subspecs

    spec_path = tmp_path / "spec.md"
    spec_path.write_text(SPEC, encoding="utf-8")

    index = write_subspecs(tmp_path, str(spec_path), include_std_types=False)

    assert [i["module"] for i in index["interfaces"]] == ["SeatPosition", "SeatMemory"]
    assert index["ownership"][0]["state"] == "seat_position_mm"
    subspec = next(
        s for s in index["slices"] if "SCM-POS-001" in s["requirement_ids"]
    )
    body = (tmp_path / "subspecs" / subspec["slice_id"] / "spec.md").read_text("utf-8")
    assert "已冻结的接口契约" in body
    assert "SeatPosition/SeatPosition.h" in body
    assert subspec["interfaces"] == ["SeatPosition"]
    assert subspec["owned_states"] == ["seat_position_mm"]


def _prepare_contract_project(tmp_path) -> None:
    (tmp_path / "src" / "bsw").mkdir(parents=True)
    (tmp_path / "src" / "bsw" / "Std_Types.h").write_text(
        "typedef unsigned char uint8; typedef signed short sint16;\n"
        "typedef unsigned char Std_ReturnType;\n",
        encoding="utf-8",
    )
    root = tmp_path / "subspecs" / "01-pos"
    root.mkdir(parents=True)
    (root / "spec.md").write_text(
        "# 子 Spec\n\n### SCM-POS-001: 滑轨位置调节\n- SHALL foo\n", encoding="utf-8"
    )
    (tmp_path / "subspecs" / "index.json").write_text(
        json.dumps({
            "order": ["01-pos"],
            "slices": [{"slice_id": "01-pos", "requirement_ids": ["SCM-POS-001"]}],
            "interfaces": [{
                "module": "SeatPosition",
                "header_path": "SeatPosition/SeatPosition.h",
                "prototypes": ["void Seat_Pos_MainFunction(void);"],
                "requirement_ids": ["SCM-POS-001"],
            }],
            "ownership": [],
        }),
        encoding="utf-8",
    )


class _Engine:
    def __init__(self, code_root, header_body, write_c=True, write_header=False):
        self.code_root = code_root
        self.header_body = header_body
        self.write_c = write_c
        self.write_header = write_header
        self.prompts: list[str] = []

    def generate(self, session, system_prompt, user_prompt):
        self.prompts.append(user_prompt)
        module = self.code_root / "SeatPosition"
        module.mkdir(parents=True, exist_ok=True)
        if self.write_header:
            (module / "SeatPosition.h").write_text(self.header_body, encoding="utf-8")
        files = []
        if self.write_c:
            target = module / "Seat_Pos.c"
            target.write_text(
                '// @req SCM-POS-001\nvoid Seat_Pos_MainFunction(void) { }\n',
                encoding="utf-8",
            )
            files.append(str(target))
        return SimpleNamespace(files=files, status="verified")


def test_runner_freezes_header_before_codegen(tmp_path):
    from yuleosh.pipeline import subspec_runner

    _prepare_contract_project(tmp_path)
    holder = {}

    def factory(code_root):
        engine = _Engine(code_root, header_body="", write_header=False)
        holder["engine"] = engine
        return engine

    summary = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False
    )

    assert summary["overall"] == "verified", summary
    header = tmp_path / "artifacts" / "generated-code" / "subspecs" / "SeatPosition" / "SeatPosition.h"
    assert "void Seat_Pos_MainFunction(void);" in header.read_text("utf-8")
    assert "冻结头文件" in holder["engine"].prompts[0]


def test_runner_fails_when_header_prototype_is_rewritten(tmp_path):
    from yuleosh.pipeline import subspec_runner

    _prepare_contract_project(tmp_path)

    def factory(code_root):
        return _Engine(
            code_root,
            header_body="#ifndef X\n#define X\nvoid Seat_Pos_Other(void);\n#endif\n",
            write_header=True,
        )

    summary = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False
    )

    assert summary["overall"] == "failed"
    errors = summary["slices"][0]["errors"]
    assert any("Seat_Pos_MainFunction" in e for e in errors), errors
    # 无论是否判失败，磁盘上都必须是契约版本
    header = tmp_path / "artifacts" / "generated-code" / "subspecs" / "SeatPosition" / "SeatPosition.h"
    assert "Seat_Pos_MainFunction" in header.read_text("utf-8")


def test_runner_fails_when_contract_module_has_no_impl(tmp_path):
    from yuleosh.pipeline import subspec_runner

    _prepare_contract_project(tmp_path)

    def factory(code_root):
        return _Engine(code_root, header_body="", write_c=False)

    summary = subspec_runner.run_subspecs(
        tmp_path, engine_factory=factory, syntax_check=False
    )

    assert summary["overall"] == "failed"
    assert any("没有实现文件" in e for e in summary["slices"][0]["errors"])


def test_contract_apis_exported():
    for name in ("render_header", "parse_interfaces", "parse_ownership"):
        assert callable(getattr(spec_contract, name))


def test_audit_slice_scope_flags_foreign_module():
    """平台切片里顺手实现 CAN 模块必须判越界（实测会把后续切片全带崩）。"""
    from yuleosh.pipeline.subspec_runner import audit_slice_scope

    errors = audit_slice_scope(
        ["ScmCan/ScmCan.c", "ScmPlatform/ScmPlatform.c"],
        current_modules={"ScmPlatform"},
        owner_by_module={"ScmPlatform": "00-plat", "ScmCan": "01-can"},
        slice_id="00-plat",
    )

    assert len(errors) == 1
    assert "ScmCan/ScmCan.c" in errors[0] and "01-can" in errors[0]


def test_audit_slice_scope_allows_own_and_unowned_modules():
    from yuleosh.pipeline.subspec_runner import audit_slice_scope

    assert audit_slice_scope(
        ["ScmPlatform/x.c", "Misc/Utils.c"],
        current_modules={"ScmPlatform"},
        owner_by_module={"ScmPlatform": "00-plat", "ScmCan": "01-can"},
        slice_id="00-plat",
    ) == []


def test_parse_interfaces_accepts_header_style_headings():
    """仓库既有约定 `### name.h` 与 `### INTERFACE: Module` 都要能解析。"""
    text = """### hal_motor.h
```c
// @req SWR-001.1
void Hal_Motor_Init(void);
```
"""
    interfaces = parse_interfaces(text)

    assert [i.module for i in interfaces] == ["hal_motor"]
    assert interfaces[0].header_path() == "hal_motor/hal_motor.h"
    assert interfaces[0].requirement_ids == ["SWR-001.1"]
