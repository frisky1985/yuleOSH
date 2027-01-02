"""Phase 3 — 切片派生测试（确定性，无 LLM）与故障注入自检。

派生测试只依赖冻结的接口契约：每个原型至少调用一次、``Std_ReturnType``
必须返回 ``E_OK``；编译 + 运行后失败即判红。故障注入用来反证测试有牙齿。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from yuleosh.pipeline.slice_ctest import (
    derive_test_source,
    fault_injection_selfcheck,
    run_slice_tests,
    write_slice_tests,
)
from yuleosh.pipeline.spec_contract import Interface

pytestmark = pytest.mark.skipif(
    shutil.which("gcc") is None, reason="需要宿主机 gcc"
)


def _iface(module="Calc", protos=None, reqs=None) -> Interface:
    return Interface(
        module=module,
        prototypes=list(protos or [
            "Std_ReturnType Calc_Init(void);",
            "Std_ReturnType Calc_Set(uint8_t level);",
            "Std_ReturnType Calc_Get(uint8_t *value);",
        ]),
        requirement_ids=list(reqs or ["SCM-CALC-001"]),
    )


def _write_header(root: Path, iface: Interface, body: str) -> None:
    target = root / iface.module / f"{iface.module}.h"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "#include <stdint.h>\n"
        "typedef unsigned char Std_ReturnType;\n"
        "#define E_OK 0u\n#define E_NOT_OK 1u\n"
        + body,
        encoding="utf-8",
    )


def _write_impl(root: Path, iface: Interface, body: str) -> None:
    target = root / iface.module / f"{iface.module}.c"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        f'#include "{iface.module}.h"\n\n' + body, encoding="utf-8"
    )


GOOD_IMPL = """
Std_ReturnType Calc_Init(void) { return E_OK; }
Std_ReturnType Calc_Set(uint8_t level) { (void)level; return E_OK; }
Std_ReturnType Calc_Get(uint8_t *value) { if (!value) { return E_NOT_OK; } *value = 0u; return E_OK; }
"""


def test_derive_calls_every_prototype_and_checks_return_code():
    source = derive_test_source(_iface())

    assert "Calc_Init()" in source
    assert "Calc_Set(arg1_0)" in source
    assert "Calc_Get(&arg2_0)" in source
    assert "== E_OK" in source
    assert "@req SCM-CALC-001" in source


def test_derive_inserts_std_types_shim_only_when_needed():
    assert "typedef unsigned char Std_ReturnType" not in derive_test_source(
        _iface(), needs_std_types_shim=False
    )
    assert "typedef unsigned char Std_ReturnType" in derive_test_source(
        _iface(), needs_std_types_shim=True
    )


def test_run_slice_tests_passes_on_correct_implementation(tmp_path):
    iface = _iface()
    _write_header(tmp_path, iface, (
        "Std_ReturnType Calc_Init(void);\n"
        "Std_ReturnType Calc_Set(uint8_t level);\n"
        "Std_ReturnType Calc_Get(uint8_t *value);\n"
    ))
    _write_impl(tmp_path, iface, GOOD_IMPL)
    write_slice_tests(tmp_path, [iface], needs_std_types_shim=False)

    errors, report = run_slice_tests(tmp_path, ["Calc"], needs_std_types_shim=False)

    assert errors == [], errors
    assert report["ran"] is True
    assert report["modules"][0]["returncode"] == 0


def test_run_slice_tests_turns_red_on_wrong_return_code(tmp_path):
    iface = _iface()
    _write_header(tmp_path, iface, (
        "Std_ReturnType Calc_Init(void);\n"
        "Std_ReturnType Calc_Set(uint8_t level);\n"
        "Std_ReturnType Calc_Get(uint8_t *value);\n"
    ))
    _write_impl(
        tmp_path, iface,
        GOOD_IMPL.replace("Calc_Init(void) { return E_OK; }",
                          "Calc_Init(void) { return E_NOT_OK; }"),
    )
    write_slice_tests(tmp_path, [iface], needs_std_types_shim=False)

    errors, _report = run_slice_tests(
        tmp_path, ["Calc"], needs_std_types_shim=False
    )

    assert errors, "返回码不是 E_OK 时必须判红"
    assert "Calc" in errors[0]


def test_missing_bsw_symbols_are_stubbed_not_failed(tmp_path):
    """宿主机没有 BSW：未定义符号必须弱桩兜底，而不是算实现错。"""
    iface = _iface("Calc", ["Std_ReturnType Calc_Init(void);"])
    _write_header(tmp_path, iface, "Std_ReturnType Calc_Init(void);\n")
    _write_impl(
        tmp_path, iface,
        "extern Std_ReturnType Bsw_Step(void);\n"
        "Std_ReturnType Calc_Init(void) { (void)Bsw_Step(); return E_OK; }\n",
    )
    write_slice_tests(tmp_path, [iface], needs_std_types_shim=False)

    errors, report = run_slice_tests(
        tmp_path, ["Calc"], needs_std_types_shim=False
    )

    assert errors == [], errors
    assert report["ran"] is True


def test_fault_injection_detects_toothless_tests(tmp_path):
    iface = _iface("Calc", ["Std_ReturnType Calc_Init(void);"])
    _write_header(tmp_path, iface, "Std_ReturnType Calc_Init(void);\n")
    _write_impl(tmp_path, iface, "Std_ReturnType Calc_Init(void) { return E_OK; }\n")
    write_slice_tests(tmp_path, [iface], needs_std_types_shim=False)

    outcome = fault_injection_selfcheck(
        tmp_path, ["Calc"], needs_std_types_shim=False
    )

    assert outcome["injected"] is True
    assert outcome["turned_red"] is True, outcome


def test_fault_injection_reports_skip_when_nothing_to_inject(tmp_path):
    iface = _iface("Calc", ["void Calc_Tick(void);"])
    _write_header(tmp_path, iface, "void Calc_Tick(void);\n")
    _write_impl(tmp_path, iface, "void Calc_Tick(void) { }\n")
    write_slice_tests(tmp_path, [iface], needs_std_types_shim=False)

    outcome = fault_injection_selfcheck(
        tmp_path, ["Calc"], needs_std_types_shim=False
    )

    assert outcome["injected"] is False
    assert "return E_OK" in outcome["reason"]


def test_scalar_arguments_are_not_zero_initialized(tmp_path):
    """length=0 / slot=0 在多数实现里是非法输入，不能当默认实参。"""
    iface = _iface("Calc", ["Std_ReturnType Calc_Set(uint8_t level);"])
    source = derive_test_source(iface)

    assert "uint8_t arg0_0 = 1u;" in source


def test_autosar_stub_defines_true_false():
    """最小 Std_Types.h 必须提供 TRUE/FALSE，否则正确实现也编不过。"""
    from pathlib import Path

    header = Path(__file__).resolve().parents[1] / "templates" / "autosar" / "include" / "Std_Types.h"
    text = header.read_text(encoding="utf-8")
    assert "#define TRUE" in text and "#define FALSE" in text


def test_command_apis_do_not_require_e_ok():
    """Request/Set 一类接口的前置条件不满足时返回 E_NOT_OK 是正确的。

    实测 ScmPlatform_RequestCrank() 在非 ACC 档返回 E_NOT_OK —— 断言 E_OK
    会把正确实现判红。命令型只校验返回码在合法枚举内。
    """
    source = derive_test_source(_iface("ScmPlatform", [
        "Std_ReturnType ScmPlatform_RequestCrank(void);",
        "Std_ReturnType ScmPlatform_Init(void);",
    ]))

    command_line = next(ln for ln in source.splitlines() if "RequestCrank" in ln)
    assert "E_OK || rc_ == E_NOT_OK" in command_line
    assert 'CHECK(ScmPlatform_Init() == E_OK' in source


def test_queries_with_preconditions_do_not_require_e_ok():
    """有前置条件的查询型接口同样不能断言 E_OK。

    实测 ScmCan_GetLastCommand（从未提交命令）、ScmCan_IsTimeout（未到
    200 ms）、ScmDiag_GetDtcByIndex（DTC 列表为空）按需求就该返回 E_NOT_OK，
    断言 E_OK 会把正确实现判红，连带阻断依赖它们的 4 个切片。
    """
    source = derive_test_source(_iface("ScmCan", [
        "Std_ReturnType ScmCan_GetLastCommand(uint8_t *command);",
        "Std_ReturnType ScmCan_IsTimeout(void);",
        "Std_ReturnType ScmCan_Init(void);",
    ]))

    for name in ("ScmCan_GetLastCommand", "ScmCan_IsTimeout"):
        line = next(ln for ln in source.splitlines() if name in ln)
        assert "E_OK || rc_ == E_NOT_OK" in line, line
    assert 'CHECK(ScmCan_Init() == E_OK' in source


def test_periodic_entry_points_are_not_required_to_return_e_ok():
    """MainFunction 一类周期入口无事件时返回 E_NOT_OK 是正确实现。"""
    source = derive_test_source(_iface("ScmCan", [
        "Std_ReturnType ScmCan_MainFunction(void);",
        "Std_ReturnType ScmCan_Init(void);",
    ]))

    main_line = next(ln for ln in source.splitlines() if "MainFunction" in ln)
    assert "E_OK || rc_ == E_NOT_OK" in main_line
    assert 'CHECK(ScmCan_Init() == E_OK' in source


def test_fault_injection_targets_query_api_not_command_api(tmp_path):
    """注入点必须是测试严格断言 E_OK 的查询型接口。

    往命令型/周期入口注入不会变红（测试只校验返回码枚举），会把"注入点选错"
    误报成"测试空转"（实测 05-pos / 07-mem）。
    """
    iface = _iface("Calc", [
        "Std_ReturnType Calc_RequestCrank(void);",
        "Std_ReturnType Calc_Init(void);",
    ])
    _write_header(tmp_path, iface,
                  "Std_ReturnType Calc_RequestCrank(void);\n"
                  "Std_ReturnType Calc_Init(void);\n")
    _write_impl(tmp_path, iface,
                "Std_ReturnType Calc_RequestCrank(void) { return E_OK; }\n"
                "Std_ReturnType Calc_Init(void) { return E_OK; }\n")
    write_slice_tests(tmp_path, [iface], needs_std_types_shim=False)

    outcome = fault_injection_selfcheck(
        tmp_path, ["Calc"], needs_std_types_shim=False
    )

    assert outcome["injected"] is True
    assert outcome["function"] == "Calc_Init"
    assert outcome["turned_red"] is True, outcome


def test_inject_prefers_query_api_in_same_file():
    from yuleosh.pipeline.slice_ctest import _inject_return_ok

    source = (
        "Std_ReturnType Calc_RequestCrank(void) { return E_OK; }\n"
        "Std_ReturnType Calc_Get(uint8_t *v) { return E_OK; }\n"
    )
    mutated, function = _inject_return_ok(source)

    assert function == "Calc_Get"
    assert mutated.count("return E_NOT_OK;") == 1


def test_injection_replaces_every_return_ok_in_the_function():
    """早退分支里的 return E_OK; 也要改，否则该分支未执行时不会变红。"""
    from yuleosh.pipeline.slice_ctest import _inject_return_ok

    source = (
        "Std_ReturnType Calc_Init(void) {\n"
        "    if (ready) {\n        return E_OK;\n    }\n"
        "    ready = 1;\n    return E_OK;\n}\n"
    )
    mutated, function = _inject_return_ok(source)

    assert function == "Calc_Init"
    assert "return E_OK;" not in mutated
    assert mutated.count("return E_NOT_OK;") == 2


def test_injection_skips_functions_the_test_does_not_assert(tmp_path):
    """内部 static 辅助函数的返回值没人断言，注入它不会变红。

    注入点必须限定在派生测试真正断言过 E_OK 的公开接口上。
    """
    iface = _iface("Calc", ["Std_ReturnType Calc_Init(void);"])
    _write_header(tmp_path, iface, "Std_ReturnType Calc_Init(void);\n")
    _write_impl(
        tmp_path, iface,
        "static Std_ReturnType Calc_Write(void) { return E_OK; }\n"
        "Std_ReturnType Calc_Init(void) { (void)Calc_Write(); return E_OK; }\n",
    )
    write_slice_tests(tmp_path, [iface], needs_std_types_shim=False)

    outcome = fault_injection_selfcheck(
        tmp_path, ["Calc"], needs_std_types_shim=False
    )

    assert outcome["injected"] is True
    assert outcome["function"] == "Calc_Init"
    assert outcome["turned_red"] is True, outcome
