"""长 spec 切片（子 spec）单元测试。"""

from __future__ import annotations

import json

import pytest

from yuleosh.pipeline import spec_slicing
from yuleosh.pipeline.spec_slicing import (
    SubSpec,
    attach_scenarios,
    build_slices,
    classify_requirements,
    extract_blocks,
    render_subspec,
    slice_spec,
    write_subspecs,
)

SPEC = """# demo — Specification

## 1. Platform

### SCM-PLAT-001: System Initialization
- The system SHALL initialize BSW within 100 ms

### SCM-CAN-001: Command Reception
- The system SHALL receive command frames every 20 ms

## 2. Position

### SCM-POS-001: Slide Adjustment
- The system SHALL drive the slide motor

## 3. Memory

### SCM-MEM-001: Preset Recall
- The system SHALL recall a preset within 8 s

## 4. Scenarios

### Scenario: Slide End-Stop
- GIVEN RUN mode
- WHEN SCM-POS-001 is commanded
- THEN the motor SHALL stop
"""


def _reqs(ids):
    return [{"name": rid, "shall_statements": []} for rid in ids]


def _write_spec(tmp_path, text: str = SPEC):
    path = tmp_path / "spec.md"
    path.write_text(text, encoding="utf-8")
    return str(path)


# ── 解析与分类 ───────────────────────────────────────────────────────


def test_extract_blocks_splits_requirements_and_scenarios():
    reqs, scens = extract_blocks(SPEC)
    assert set(reqs) == {"SCM-PLAT-001", "SCM-CAN-001", "SCM-POS-001", "SCM-MEM-001"}
    assert "SCM-POS-001" in reqs["SCM-POS-001"]
    assert list(scens) == ["Slide End-Stop"]


def test_classify_contract_vs_feature():
    mapping = classify_requirements(
        _reqs(["SCM-PLAT-001", "SCM-CAN-001", "SCM-POS-001", "SCM-MEM-001"]), SPEC
    )
    assert mapping["SCM-PLAT-001"] == "contracts"
    assert mapping["SCM-CAN-001"] == "contracts"
    assert mapping["SCM-POS-001"] == "feature:POS"
    assert mapping["SCM-MEM-001"] == "feature:MEM"


def test_classify_without_segment_uses_keywords():
    text = "### SR-001: 诊断通信\n- SHALL support UDS\n"
    mapping = classify_requirements([{"name": "SR-001", "shall_statements": []}], text)
    assert mapping["SR-001"] == "contracts"


# ── 切片与拓扑 ───────────────────────────────────────────────────────


def test_contracts_slices_come_first_and_memory_depends_on_position():
    slices = build_slices(
        _reqs(["SCM-PLAT-001", "SCM-CAN-001", "SCM-POS-001", "SCM-MEM-001"]), SPEC
    )
    ids = [s.slice_id for s in slices]
    contract_ids = [s.slice_id for s in slices if s.kind == "contracts"]
    assert len(contract_ids) == 2, "契约切片按模块细分（PLAT / CAN 各一份）"
    assert ids[:2] == contract_ids, "契约切片必须排在功能切片之前"
    mem = next(s for s in slices if "mem" in s.slice_id)
    pos = next(s for s in slices if s.slice_id.endswith("pos"))
    for cid in contract_ids:
        assert cid in mem.depends_on
    assert pos.slice_id in mem.depends_on
    assert ids.index(pos.slice_id) < ids.index(mem.slice_id), "依赖必须排在前面"


def test_slice_coverage_must_be_exact(tmp_path):
    # 需求表里有 5 条，spec 正文只有 4 条 → 第 5 条无法归属，必须报错
    slices = build_slices(_reqs(["SCM-POS-001"]), SPEC)
    spec_slicing._assert_full_coverage(slices, ["SCM-POS-001"])
    with pytest.raises(ValueError, match="没有被分配到任何切片"):
        spec_slicing._assert_full_coverage(slices, ["SCM-POS-001", "SCM-NOPE-001"])


def test_duplicate_requirement_rejected():
    dup = [
        SubSpec("01-a", "A", "feature", requirement_ids=["SCM-POS-001"]),
        SubSpec("02-b", "B", "feature", requirement_ids=["SCM-POS-001"]),
    ]
    with pytest.raises(ValueError, match="必须互斥"):
        spec_slicing._assert_full_coverage(dup, ["SCM-POS-001"])


def test_attach_scenarios_binds_by_requirement_id():
    slices = build_slices(_reqs(["SCM-POS-001"]), SPEC)
    _, scens = extract_blocks(SPEC)
    unattributed = attach_scenarios(slices, scens)
    assert unattributed == []
    pos = next(s for s in slices if s.slice_id.endswith("pos"))
    assert pos.scenarios == ["Slide End-Stop"]


# ── 渲染 ─────────────────────────────────────────────────────────────


def test_render_subspec_carries_contract_and_scope_guard():
    slices = build_slices(_reqs(["SCM-POS-001", "SCM-CAN-001"]), SPEC)
    req_blocks, scen_blocks = extract_blocks(SPEC)
    all_ids = [rid for s in slices for rid in s.requirement_ids]
    feature = next(s for s in slices if s.slice_id.endswith("pos"))

    text = render_subspec(
        feature,
        parent_spec_name="spec.md",
        requirements=req_blocks,
        scenarios=scen_blocks,
        all_ids=all_ids,
    )

    assert "父 Spec: spec.md" in text
    assert "依赖切片:" in text
    assert "禁止重定义" in text
    assert "不实现范围" in text
    assert "SCM-CAN-001" in text, "其它切片的需求必须列在禁止范围内"
    assert text.count("### SCM-POS-001") == 1, "需求段落不得重复标题"


# ── 落盘 ─────────────────────────────────────────────────────────────


def test_write_subspecs_creates_files_and_index(tmp_path):
    spec_path = _write_spec(tmp_path)
    index = write_subspecs(tmp_path, spec_path)

    assert index["slice_count"] == len(index["slices"])
    assert index["requirement_count"] == 4
    assert index["slices"][0]["kind"] == "contracts", "契约切片必须排在首位"
    for slice_id in index["order"]:
        assert (tmp_path / "subspecs" / slice_id / "spec.md").exists()
    on_disk = json.loads((tmp_path / "subspecs" / "index.json").read_text("utf-8"))
    assert on_disk["order"] == index["order"]


def test_slice_spec_returns_blocks(tmp_path):
    spec_path = _write_spec(tmp_path)
    slices, req_blocks, scen_blocks = slice_spec(spec_path)
    assert slices and req_blocks and scen_blocks


# ── 架构切片计划注入（Phase 2, 2027-01-02）────────────────────────────

CONTRACT_SPEC = """# demo — Specification

## 1. Requirements

### SCM-PLAT-001: 平台模式
- The system SHALL keep a platform mode state machine

### SCM-POS-001: 位置控制
- The system SHALL drive the slide motor

## 2. 接口契约

### ScmPlatform.h

```c
// @req SCM-PLAT-001
Std_ReturnType ScmPlatform_Init(void);
```

### ScmPosition.h

```c
// @req SCM-POS-001
Std_ReturnType ScmPosition_SetTarget(uint16_t target);
```

## 3. 状态所有权

| 状态 | 类型 | 所有者 | 初值 | 需求 |
| --- | --- | --- | --- | --- |
| platform_mode | uint8_t | ScmPlatform | 0 | SCM-PLAT-001 |
"""


def test_render_slice_plan_lists_headers_states_and_deps(tmp_path):
    spec_path = _write_spec(tmp_path, CONTRACT_SPEC)
    plan = spec_slicing.render_slice_plan(spec_path)

    assert plan, "切片计划不得为空"
    assert "SCM-PLAT-001" in plan and "SCM-POS-001" in plan
    assert "ScmPlatform.h" in plan, "冻结头必须进计划，架构据此写 Interfaces"
    assert "platform_mode" in plan, "状态所有权必须进计划"
    assert "依赖" in plan
    # 契约切片必须排在功能切片之前
    assert plan.index("SCM-PLAT-001") < plan.index("SCM-POS-001")


def test_render_slice_plan_returns_empty_on_bad_spec(tmp_path):
    spec_path = tmp_path / "spec.md"
    spec_path.write_text("# 空 spec\n", encoding="utf-8")
    assert spec_slicing.render_slice_plan(str(spec_path)) == ""


def test_write_subspecs_rejects_module_owned_by_two_slices(tmp_path):
    """一个头文件跨切片归属 → 两份实现 → 链接期 multiple definition。

    必须在切片阶段就报错（十几分钟的生成之后才发现太贵）。
    """
    spec = CONTRACT_SPEC.replace(
        """```c
// @req SCM-POS-001
Std_ReturnType ScmPosition_SetTarget(uint16_t target);
```""",
        """```c
// @req SCM-POS-001
Std_ReturnType ScmPosition_SetTarget(uint16_t target);
```""",
    )
    # 把 POS 的接口挪进 PLAT 的头文件：同一头文件跨两个切片
    mixed = CONTRACT_SPEC.replace(
        "### ScmPosition.h",
        "### ScmPlatform.h",
    ).replace(
        """### ScmPlatform.h

```c
// @req SCM-PLAT-001
Std_ReturnType ScmPlatform_Init(void);
```""",
        """### ScmPlatform.h

```c
// @req SCM-PLAT-001
Std_ReturnType ScmPlatform_Init(void);

// @req SCM-POS-001
Std_ReturnType ScmPosition_SetTarget(uint16_t target);
```""",
    )
    spec_path = tmp_path / "spec.md"
    spec_path.write_text(mixed, encoding="utf-8")

    with pytest.raises(ValueError) as exc:
        spec_slicing.write_subspecs(str(tmp_path), str(spec_path))
    assert "ScmPlatform.h" in str(exc.value)
    assert "拆到各自模块的头文件" in str(exc.value)
