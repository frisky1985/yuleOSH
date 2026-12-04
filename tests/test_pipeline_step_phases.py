# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Pipeline 阶段映射（V 模型 / ASPICE）契约测试。

映射只影响界面展示，但必须覆盖全部注册步骤：任何新增 step 若忘记归类，
会从看板上"消失"，因此这里把完整性作为硬约束。
"""

from yuleosh.api.pipeline_steps import handle_pipeline_steps
from yuleosh.pipeline.step_handlers import PIPELINE_STEPS
from yuleosh.pipeline.step_phases import (
    PHASE_IDS,
    PHASES,
    aspice_for,
    phase_for,
    step_phase_meta,
)

STEP_KEYS = [s[0] for s in PIPELINE_STEPS]


def test_every_step_has_known_aspice_and_phase():
    unmapped = [key for key in STEP_KEYS if not aspice_for(key)]
    assert not unmapped, f"未归类的 step: {unmapped}"

    invalid = [key for key in STEP_KEYS if phase_for(key) not in PHASE_IDS]
    assert not invalid, f"阶段 id 不在 PHASES 中: {invalid}"


def test_phase_ids_are_unique_and_core_chain_is_ordered():
    ids = [p["id"] for p in PHASES]
    assert len(ids) == len(set(ids))

    # V 模型主链顺序：左半 → 单元 → 右半
    main_chain = [p["id"] for p in PHASES if p["branch"] != "support"]
    assert main_chain == ["sys", "swe1", "swe2", "swe3", "swe4", "swe5", "swe6", "val", "release"]


def test_core_steps_map_to_expected_process():
    expected = {
        "sys-requirements": ("SYS.1", "sys"),
        "prd": ("SWE.1", "swe1"),
        "architecture": ("SWE.2", "swe2"),
        "development": ("SWE.3", "swe3"),
        "c-unit-test": ("SWE.4", "swe4"),
        "integration-test": ("SWE.5", "swe5"),
        "test-qualification": ("SWE.6", "swe6"),
        "val-validation": ("VAL.1", "val"),
        "final-report": ("SPL.2", "release"),
        "hwe2-design": ("HWE.2", "support"),
    }
    for key, (aspice, phase) in expected.items():
        assert step_phase_meta(key) == {"phase": phase, "aspice": aspice}


def test_steps_endpoint_exposes_phase_metadata():
    body, status = handle_pipeline_steps("GET")

    assert status == 200
    data = body["data"]
    assert data["count"] == len(STEP_KEYS)
    assert [p["id"] for p in data["phases"]] == [p["id"] for p in PHASES]
    for step in data["steps"]:
        assert step["phase"] in PHASE_IDS
        assert step["aspice"]
