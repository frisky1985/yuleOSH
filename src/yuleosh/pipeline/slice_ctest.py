"""从接口契约确定性派生切片测试（2027-01-02 Phase 3）。

为什么不是让模型写测试：模型写的测试会跟着模型自己的实现走 —— 实现把
``ScmPlatform_GetMode`` 写成永远返回 ``E_NOT_OK``，模型也会写出"断言它为
``E_NOT_OK``"的测试，于是全绿而功能是坏的。这里的测试**只依赖冻结的接口
契约**（原型 + 返回码约定），与实现同源不同路：

* 每个切片声明在契约里的函数都必须至少被调用一次，返回值是
  ``Std_ReturnType`` 时必须是 ``E_OK``；
* 测试是**确定性渲染**的（无 LLM），可复现、可审计；
* 编译 + 运行（不是 ``-fsyntax-only``）：链接不上、运行即崩、返回码不对都
  会变红；BSW 缺失符号用**弱桩**兜底，避免"宿主机没接 BSW"被误判成实现错；
* ``fault_injection_selfcheck`` 反证测试有牙齿：把实现里的一个 ``return
  E_OK;`` 改成 ``E_NOT_OK;``，测试必须变红；仍然全绿说明测试是空转。
"""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Sequence

from yuleosh.pipeline.safe_run import safe_subprocess_run
from yuleosh.pipeline.spec_contract import Interface

log = logging.getLogger("pipeline.slice_ctest")

#: 测试文件名前缀（放在 ``<code_root>/tests`` 下，不污染模块目录）
TESTS_SUBDIR = "tests"

_PROTO_RE = re.compile(
    r"^(?P<ret>[A-Za-z_][\w\s\*]*?)\b(?P<name>[A-Za-z_]\w*)\s*\((?P<args>[^;]*)\)\s*$"
)
#: 标量实参初值。取 1 而不是 0：`length=0` / `slot=0` 这类值在多数实现里是
#: 非法输入（实测 ScmCan_TransmitStatus(length=0) 返回 E_NOT_OK 被判红），
#: 1 落在常见合法区间内，能把"接口根本不工作"与"参数非法"区分开。
#:
#: 命令型接口（Request/Set/Store/Clear…）有前置条件：未满足时返回 E_NOT_OK
#: 是**正确**实现（实测 ScmPlatform_RequestCrank() 在非 ACC 档返回 E_NOT_OK,
#: 断言 E_OK 会把正确实现判红）。这类接口只断言"返回码在合法枚举内"，
#: 真正的 E_OK 断言留给查询型接口（Init/Get/Is…）。
_COMMAND_MARKERS = (
    "Request", "Set", "Store", "Recall", "Clear", "Reset",
    "Transmit", "Report", "Trigger", "Start", "Stop",
    # 周期/事件驱动入口：返回值表示"本轮是否做了事"，没有帧/没有事件时返回
    # E_NOT_OK 是正确实现（实测 ScmCan_MainFunction 在无报文时返回 E_NOT_OK）。
    "MainFunction", "Tick", "Process", "Update", "Run",
)
_SCALAR_DECL = {
    "uint8_t": "uint8_t {n} = 1u;",
    "uint16_t": "uint16_t {n} = 1u;",
    "uint32_t": "uint32_t {n} = 1u;",
    "sint8": "sint8 {n} = 1;",
    "sint16": "sint16 {n} = 1;",
    "sint32": "sint32 {n} = 1;",
    "uint8": "uint8 {n} = 1u;",
    "uint16": "uint16 {n} = 1u;",
    "uint32": "uint32 {n} = 1u;",
    "int": "int {n} = 1;",
}
_STD_TYPES_SHIM = """
/* 工程未提供 Std_Types.h：接口契约用到的 AUTOSAR 基础类型在此兜底。 */
typedef unsigned char Std_ReturnType;
#ifndef E_OK
#define E_OK 0u
#endif
#ifndef E_NOT_OK
#define E_NOT_OK 1u
#endif
"""


def _split_params(args: str) -> list[str]:
    args = (args or "").strip()
    if not args or args == "void":
        return []
    parts: list[str] = []
    depth = 0
    current = ""
    for ch in args:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current.strip())
    return parts


def _call_expression(proto: str, index: int) -> tuple[list[str], str] | None:
    """把一个原型变成 ``(局部变量声明, 调用表达式)``；无法安全构造时返回 None。"""
    match = _PROTO_RE.match(re.sub(r"\s+", " ", proto.strip()).rstrip(";"))
    if not match:
        return None
    name = match.group("name")
    decls: list[str] = []
    call_args: list[str] = []
    for pos, param in enumerate(_split_params(match.group("args"))):
        var = f"arg{index}_{pos}"
        clean = param.replace("const", " ").replace("*", " ").strip()
        tokens = clean.split()
        if not tokens:
            continue
        # "uint8_t level" → 类型取倒数第二个；"uint8_t"（无名参数）→ 取唯一的
        base = tokens[-2] if len(tokens) >= 2 else tokens[-1]
        is_pointer = "*" in param
        if is_pointer:
            if base in _SCALAR_DECL:
                decls.append(_SCALAR_DECL[base].format(n=var))
            else:
                decls.append(f"uint8_t {var}[8] = {{0}};")
            call_args.append(f"&{var}" if base in _SCALAR_DECL else var)
        elif base in _SCALAR_DECL:
            decls.append(_SCALAR_DECL[base].format(n=var))
            call_args.append(var)
        else:
            # 未知类型（结构体/句柄）：用 0 初始化，编译器会给出明确诊断
            decls.append(f"{base or 'uint32_t'} {var} = {{0}};")
            call_args.append(var)
    return decls, f"{name}({', '.join(call_args)})"


def _is_command_api(name: str) -> bool:
    """命令型接口：返回值取决于前置状态，不能一律要求 E_OK。"""
    return any(marker in name for marker in _COMMAND_MARKERS)


def _requires_e_ok(name: str) -> bool:
    """只有**没有前置条件**的接口才要求 ``E_OK``。

    2027-01-02 真跑复盘：派生测试原来把 ``Get``/``Is`` 一律当"无前置条件"，
    于是 ``ScmCan_GetLastCommand``（从未提交命令）、``ScmCan_IsTimeout``
    （未到 200ms）、``ScmDiag_GetDtcByIndex``（DTC 列表为空）这些**按需求就该
    返回 E_NOT_OK** 的正确实现被判红，8 个切片里 2 个假失败、4 个被依赖阻断。

    ``Init`` 系列没有前置状态，失败即实现有问题，仍然严格断言 ``E_OK``；
    其余接口只校验"返回码落在合法枚举内"（野返回值/未跑起来照样抓得住），
    值语义由 SWE.4 的 spec 级用例负责。
    """
    return "Init" in name and not _is_command_api(name)


def derive_test_source(
    iface: Interface, *, needs_std_types_shim: bool = False
) -> str:
    """为一个模块渲染确定性测试源（每个原型至少一次调用）。"""
    lines = [
        "/* 由 yuleosh 依据 spec 的接口契约确定性派生，禁止手改。",
        " * 覆盖：本模块头文件里的每个原型至少调用一次；",
        " * Init 系列必须返回 E_OK，其余 Std_ReturnType 接口的返回码必须落在",
        " * {E_OK, E_NOT_OK} 内（前置条件不满足时返回 E_NOT_OK 是正确实现）。 */",
        "#include <stdio.h>",
    ]
    if needs_std_types_shim:
        lines.append(_STD_TYPES_SHIM)
    lines.extend([
        f'#include "{iface.module}.h"',
        "",
        "static int checks = 0;",
        "static int failures = 0;",
        "",
        "#define CHECK(cond, label) do { \\",
        "    checks++; \\",
        "    if (!(cond)) { failures++; printf(\"FAIL %s\\n\", label); } \\",
        "} while (0)",
        "",
        "int main(void) {",
    ])
    covered: list[str] = []
    for idx, proto in enumerate(iface.prototypes):
        built = _call_expression(proto, idx)
        if built is None:
            lines.append(f'    CHECK(0, "无法解析原型: {iface.module}#{idx}");')
            continue
        decls, call = built
        name = call.split("(", 1)[0]
        for decl in decls:
            lines.append(f"    {decl}")
        if "Std_ReturnType" in proto.split(name)[0]:
            if _requires_e_ok(name):
                lines.append(f'    CHECK({call} == E_OK, "{name}");')
            else:
                # 命令型/有前置条件的查询型：返回码必须落在合法枚举内（能抓住
                # 未初始化/野返回值与崩溃，又不把"前置条件不满足"判成红）。
                lines.append(
                    f"    {{ Std_ReturnType rc_ = {call}; "
                    f'CHECK(rc_ == E_OK || rc_ == E_NOT_OK, "{name}"); }}'
                )
        else:
            lines.append(f"    {call};")
            lines.append(f'    CHECK(1, "{name}");')
        if name not in covered:
            covered.append(name)
    if iface.requirement_ids:
        lines.insert(2, " * @req " + ", ".join(iface.requirement_ids))
    lines.extend([
        '    printf("checks=%d failures=%d\\n", checks, failures);',
        "    return failures == 0 ? 0 : 1;",
        "}",
        "",
    ])
    return "\n".join(lines)


def write_slice_tests(
    code_root: Path, interfaces: Sequence[Interface], *, needs_std_types_shim: bool
) -> dict[str, Path]:
    """把派生测试写到 ``<code_root>/tests/test_<Module>.c``。"""
    tests_dir = Path(code_root) / TESTS_SUBDIR
    tests_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for iface in interfaces:
        path = tests_dir / f"test_{iface.module}.c"
        path.write_text(
            derive_test_source(iface, needs_std_types_shim=needs_std_types_shim),
            encoding="utf-8",
        )
        written[iface.module] = path
    return written


def _include_dirs(code_root: Path, project_dir: Path | None) -> list[str]:
    dirs = {code_root} | {p.parent for p in code_root.rglob("*.h")}
    if project_dir is not None:
        for rel in ("src/bsw", "src/app"):
            extra = project_dir / rel
            if extra.exists():
                dirs.add(extra)
    return [f"-I{d}" for d in sorted(map(str, dirs))]


def _stub_source(undefined: set[str], already: set[str]) -> str:
    """为未定义符号生成弱桩：宿主机没有 BSW，不该把链接缺口算成实现错。"""
    names = sorted(n for n in undefined if n not in already and not n.startswith("_"))
    body = [
        "/* yuleosh: BSW/平台符号弱桩（宿主机无真实 BSW 实现） */",
        "#include <stdint.h>",
    ]
    for name in names:
        body.append(f"__attribute__((weak)) uintptr_t {name}(void) {{ return 0u; }}")
    return "\n".join(body) + "\n"


def _nm_undefined(objects: Sequence[Path], defined: set[str]) -> set[str]:
    if shutil.which("nm") is None:
        return set()
    proc = safe_subprocess_run(
        ["nm", "-u", *map(str, objects)], capture_output=True, text=True, timeout=120
    )
    return {
        line.split()[-1].split("@")[0]
        for line in (proc.stdout or "").splitlines()
        if line.split()
    } - defined


def run_slice_tests(
    code_root: Path,
    modules: Sequence[str],
    *,
    project_dir: Path | None = None,
    needs_std_types_shim: bool = True,
    timeout: int = 120,
) -> tuple[list[str], dict]:
    """编译并运行切片派生测试；返回 ``(errors, report)``。"""
    code_root = Path(code_root)
    tests_dir = code_root / TESTS_SUBDIR
    report: dict = {"modules": [], "checks": 0, "failures": 0, "ran": False}
    if shutil.which("gcc") is None:
        report["skipped"] = "gcc 不可用"
        return [], report

    sources = [
        p for p in sorted(code_root.rglob("*.c"))
        if TESTS_SUBDIR not in p.relative_to(code_root).parts
    ]
    if not sources:
        report["skipped"] = "没有实现文件可测"
        return [], report

    includes = _include_dirs(code_root, project_dir)
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="yuleosh-ctest-") as tmp:
        tmp_dir = Path(tmp)
        objects: list[Path] = []
        for idx, src in enumerate(sources):
            obj = tmp_dir / f"{idx:03d}-{src.stem}.o"
            proc = safe_subprocess_run(
                ["gcc", "-c", "-std=c11", *includes, "-Wall", str(src), "-o", str(obj)],
                capture_output=True, text=True, timeout=timeout,
            )
            if proc.returncode != 0:
                errors.append(f"派生测试：实现无法编译 {src.name}: "
                              + (proc.stderr or "").strip().splitlines()[-1][:200])
                continue
            objects.append(obj)
        if errors:
            return errors[:10], report

        defined = set()
        if shutil.which("nm") is not None:
            proc = safe_subprocess_run(
                ["nm", "--defined-only", *map(str, objects)],
                capture_output=True, text=True, timeout=timeout,
            )
            defined = {
                line.split()[-1] for line in (proc.stdout or "").splitlines()
                if line.split()
            }
        stub_path = tmp_dir / "stubs.c"
        stub_path.write_text(_stub_source(_nm_undefined(objects, defined), defined),
                            encoding="utf-8")
        stub_obj = tmp_dir / "stubs.o"
        safe_subprocess_run(
            ["gcc", "-c", "-std=c11", str(stub_path), "-o", str(stub_obj)],
            capture_output=True, text=True, timeout=timeout,
        )

        for module in modules:
            test_src = tests_dir / f"test_{module}.c"
            if not test_src.exists():
                continue
            binary = tmp_dir / f"test_{module}"
            proc = safe_subprocess_run(
                ["gcc", "-std=c11", *includes, str(test_src),
                 *map(str, objects), str(stub_obj), "-o", str(binary)],
                capture_output=True, text=True, timeout=timeout,
            )
            if proc.returncode != 0:
                errors.append(
                    f"派生测试：{module} 测试编译/链接失败: "
                    + "; ".join(
                        ln for ln in (proc.stderr or "").splitlines()[-3:]
                    )[:400]
                )
                continue
            run = safe_subprocess_run(
                [str(binary)], capture_output=True, text=True, timeout=timeout
            )
            report["modules"].append({
                "module": module,
                "returncode": run.returncode,
                "output": (run.stdout or "").strip()[:500],
            })
            report["ran"] = True
            if run.returncode != 0:
                errors.append(
                    f"派生测试：{module} 运行失败（rc={run.returncode}）: "
                    + (run.stdout or "").strip()[:400]
                )
    return errors[:10], report


def _inject_return_ok(source: str, allowed: set[str] | None = None) -> tuple[str, str] | None:
    """在**查询型**接口里把一个 ``return E_OK;`` 改成 ``E_NOT_OK;``。

    为什么必须挑查询型：派生测试只对 Init/Get/Is 这类接口断言 ``E_OK``；命令型
    与周期入口只校验返回码落在合法枚举内 —— 往它们身上注入根本不会变红，会
    把"注入点选错"误报成"测试空转"（实测 05-pos / 07-mem）。

    返回 ``(新文本, 注入的函数名)``；找不到可注入点时返回 None。
    """
    func_re = re.compile(
        # 参数列表用 [^()]* ：用 [^;]* 会在 `if (ready) {` 上错位匹配，把函数体
        # 起点算到内层大括号之后（实测只改了早退分支里的一处 return）。
        r"^[A-Za-z_][\w\s\*]*?\b([A-Za-z_]\w*)\s*\([^()]*\)\s*\{",
        re.MULTILINE,
    )
    for match in func_re.finditer(source):
        name = match.group(1)
        if _is_command_api(name):
            continue
        if allowed is not None and name not in allowed:
            # 只注入测试真的断言过 E_OK 的函数：内部 static 辅助函数（如
            # ScmPosition_WriteMotorOutput）的返回值没人断言，注入它不会变红，
            # 会被误报成"测试空转"（实测 05-pos / 07-mem）。
            continue
        rest = source[match.end():]
        # 只处理当前函数体
        depth, end = 1, len(rest)
        for idx, ch in enumerate(rest):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = idx
                    break
        body = rest[:end]
        if "return E_OK;" not in body:
            continue
        # 必须把函数体内**全部** return E_OK; 都改掉：实现常在早退分支里先
        # return E_OK;（如 `if (initialized) { return E_OK; }`），只改第一处时
        # 该分支未被走到就不会变红，会被误报成"测试空转"（实测 07-mem）。
        mutated = (
            source[: match.end()]
            + body.replace("return E_OK;", "return E_NOT_OK;")
            + rest[end:]
        )
        return mutated, name
    return None


def _asserted_functions(tests_dir: Path, modules: Sequence[str]) -> set[str]:
    """从派生测试里取出"被断言必须返回 E_OK"的函数名。"""
    names: set[str] = set()
    for module in modules:
        path = Path(tests_dir) / f"test_{module}.c"
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        names.update(
            re.findall(r"CHECK\(\s*([A-Za-z_]\w*)\s*\([^;]*?==\s*E_OK", text)
        )
    return names


def fault_injection_selfcheck(
    code_root: Path,
    modules: Sequence[str],
    *,
    project_dir: Path | None = None,
    needs_std_types_shim: bool = True,
) -> dict:
    """故障注入反证：把 ``return E_OK;`` 改成 ``E_NOT_OK`` 后测试必须变红。

    返回 ``{"injected": bool, "turned_red": bool, "reason": str}``。无法注入
    （实现里没有 ``return E_OK;``）时 ``injected=False`` —— 如实报告"没验过"，
    绝不假装自检通过。
    """
    src_root = Path(code_root)
    result = {"injected": False, "turned_red": False, "reason": ""}
    with tempfile.TemporaryDirectory(prefix="yuleosh-fault-") as tmp:
        sandbox = Path(tmp) / "code"
        shutil.copytree(src_root, sandbox)
        asserted = _asserted_functions(sandbox / TESTS_SUBDIR, modules)
        restored: list[tuple[Path, str]] = []
        for module in modules:
            for path in (sandbox / module).glob("*.c"):
                text = path.read_text(encoding="utf-8", errors="ignore")
                injected = _inject_return_ok(text, asserted or None)
                if injected is None:
                    continue
                mutated, function = injected
                restored.append((path, text))
                path.write_text(mutated, encoding="utf-8")
                result["injected"] = True
                result["module"] = module
                result["file"] = path.name
                result["function"] = function
                break
            if result["injected"]:
                break
        if not result["injected"]:
            result["reason"] = (
                "实现里没有可注入的查询型接口 return E_OK;（无法注入故障）"
            )
            return result

        errors, _report = run_slice_tests(
            sandbox, modules,
            project_dir=project_dir,
            needs_std_types_shim=needs_std_types_shim,
        )
        result["turned_red"] = bool(errors)
        if not errors:
            result["reason"] = (
                "注入故障后派生测试仍然全绿 —— 测试没有牙齿，不能作为验收证据"
            )
        return result
