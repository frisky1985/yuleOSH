"""逐份执行子 spec（2026-12-29）。

切片由 ``spec_slicing`` 确定性产出；本模块负责按拓扑顺序**一次只跑一份
子 spec**，把单次 codegen 任务量压到恒定大小，并保证：

* 前序切片已生成的**头文件声明**作为冻结接口注入后续切片，只可引用；
* 每份切片生成后立即做语法检查（全量累积目录），接口漂移当场暴露；
* 每份切片还要通过**需求覆盖校验**：切片 spec 里的需求 ID 必须在生成
  代码的 `@req` 注解中出现，缺一条即判失败（否则"规划了 2 个模块、
  少实现一个"这种空洞会被语法全绿掩盖）；
* **接口契约由工具确定性生成并冻结**（2026-12-31）：spec 里
  `### INTERFACE:` 声明的原型先渲染成 `<Module>/<Module>.h` 落盘，模型只
  实现同名 `.c`；生成后校验头文件未被改写、模块目录下有实现、状态只被
  所有者模块持有 —— 签名漂移与布局漂移在此当场暴露；
* 某份失败即中止后续（依赖已失效），失败原因如实记录，不假装完成。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from yuleosh.pipeline.safe_run import safe_subprocess_run
from yuleosh.pipeline.spec_contract import (
    Interface,
    OwnedState,
    audit_headers,
    audit_layout,
    audit_ownership,
    select_contracts,
    write_headers,
)

log = logging.getLogger("pipeline.subspec_runner")

SYSTEM_PROMPT = (
    "你是资深嵌入式 C 工程师。你只实现当前子 spec 中列出的需求，"
    "不得实现或修改『不实现范围』中的需求。"
    "引用依赖切片已导出的接口，禁止重定义同名符号。"
    "可追溯性是硬要求：每个实现需求的函数上方必须单独一行写 "
    "`// @req <需求ID>`（ID 取自子 spec 的需求标题，多条用逗号分隔）；"
    "缺少注解会被判为需求未覆盖，整个切片作废。"
    "你在本切片头文件里声明的每个函数，都必须在同名 .c 里给出定义"
    "（链接级校验会逐符号核对：声明了却没有实现即判失败）。"
    "输出使用 `### FILE: <相对路径>` + 代码块格式。"
)

_DECL_RE = re.compile(
    r"^\s*(?:extern\s+)?[A-Za-z_][\w\s\*]*?\b\w+\s*\([^;{]*\)\s*;\s*$"
)
# 子 spec 的需求标题：``### SCM-POS-001: 滑轨位置调节``
_SLICE_REQ_RE = re.compile(
    r"^#{2,4}\s+(?P<id>[A-Za-z]{2,8}(?:-[A-Za-z]{2,8})?-\d+(?:\.\d+)?)\b",
    re.MULTILINE,
)
#: 生成代码自述"契约里拿不到的外部入口"：``// NEEDS: ScmPosition_ReadSensor``
_NEEDS_RE = re.compile(r"//\s*NEEDS:\s*([A-Za-z_]\w*)")


@dataclass
class SliceResult:
    slice_id: str
    status: str  # verified | failed | skipped
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    tests: dict = field(default_factory=dict)
    #: 实现自述缺失的接口（``// NEEDS:``）—— 契约不完整的直接证据
    contract_gaps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "slice_id": self.slice_id,
            "status": self.status,
            "files": self.files,
            "errors": self.errors,
            "tests": self.tests,
            "contract_gaps": self.contract_gaps,
        }


def _contract_gaps(code_root: Path, files: list[str]) -> list[str]:
    """收集实现自述缺失的接口（``// NEEDS: <name>``）。

    为什么单列一项证据（2027-01-02 真跑复盘）：切片实现拿不到冻结头里没有
    的入口时（例：位置模块缺"读传感器/周期控制"入口），只能在注释里写
    ``// NEEDS: ScmPosition_ReadSensorPosition``，把移动逻辑留在外面。派生
    测试照样全绿、切片照样记 verified —— 但 spec 级用例要求"下发目标后位置
    真的到位"，到 SWE.4 才集体变红，根因埋在注释里。这里把自述缺失的接口
    提取成结构化证据，让"契约不完整"在切片阶段就可见；不直接判 failed，
    因为补哪个入口必须由契约作者决定，不能由实现单方面扩接口。
    """
    gaps: list[str] = []
    for rel in files:
        path = code_root / rel
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for name in _NEEDS_RE.findall(text):
            if name not in gaps:
                gaps.append(name)
    return gaps


def interface_digest(code_root: Path, *, max_lines: int = 200) -> str:
    """Collect function declarations from already-generated headers."""
    lines: list[str] = []
    if not code_root.exists():
        return "（尚无已生成接口）"
    for header in sorted(code_root.rglob("*.h")):
        body = header.read_text(encoding="utf-8", errors="ignore")
        decls = [ln.strip() for ln in body.splitlines() if _DECL_RE.match(ln)]
        if decls:
            lines.append(f"### {header.relative_to(code_root)}")
            lines.extend(f"- {d}" for d in decls)
        if len(lines) >= max_lines:
            break
    return "\n".join(lines[:max_lines]) if lines else "（尚无已生成接口）"


def _verify_generated(code_root: Path, project_dir: Path | None = None) -> list[str]:
    """逐文件编译 → 相对链接 → 符号核对；返回错误（比 -fsyntax-only 强一层）。

    为什么必须到链接级（2026-12-31）：``gcc -fsyntax-only`` 逐文件跑，每个
    文件单独看都合法，但合在一起可能已经坏了：

    * 两个切片各定义一份同名全局函数 → **重复符号**，语法检查抓不到；
    * 切片 A 的头里声明了接口、没有任何 .c 实现 → **未定义引用**，抓不到；
    * 规划时漏了模块（只生成头）→ 语法全绿，但接口是空的。

    做法：
    1. 每个 ``.c`` 单独 ``gcc -c`` 成目标文件（等价于原来的语法检查，顺带
       拿到真实符号表）；
    2. ``gcc -r`` 把所有目标文件合成一个可重定位对象 —— 重复定义在此暴露；
    3. ``nm -u`` 取未定义符号，与"生成的头文件里声明的函数"求交集 ——
       缺实现的接口在此暴露；另外对"声明了但谁都没定义"的函数单独报一次。
    """
    if shutil.which("gcc") is None:
        return []
    # 派生测试放在 <code_root>/tests 下，每个文件都有 main() —— 纳入符号核对
    # 会得到 "multiple definition of `main`"（实测 02-pwr 起被误判链接失败）。
    sources = sorted(
        p for p in code_root.rglob("*.c")
        if "tests" not in p.relative_to(code_root).parts
    )
    if not sources:
        return []
    # 生成代码可能位于任意子目录（Application/SCM/Src 等），把所有含头文件的
    # 目录都加入 include path，并补上工程模板的 BSW 头目录。
    # 根目录也必须加入：生成代码常用 `#include "Memory/x.h"` 相对根写法。
    include_dirs = {code_root} | {p.parent for p in code_root.rglob("*.h")}
    if project_dir is not None:
        for rel in ("src/bsw", "src/app"):
            extra = project_dir / rel
            if extra.exists():
                include_dirs.add(extra)

    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="yuleosh-link-") as tmp:
        tmp_dir = Path(tmp)
        objects: list[Path] = []
        for idx, src in enumerate(sources):
            obj = tmp_dir / f"{idx:03d}-{src.stem}.o"
            proc = safe_subprocess_run(
                [
                    "gcc", "-c", "-std=c11",
                    *[f"-I{d}" for d in sorted(include_dirs)],
                    "-Wall", str(src), "-o", str(obj),
                ],
                capture_output=True, text=True, timeout=300,
            )
            if proc.returncode != 0:
                errors.extend(
                    ln for ln in (proc.stderr or "").splitlines() if ln.strip()
                )
                continue
            objects.append(obj)
        if errors:
            return errors[:20]
        if not objects:
            return []

        # 相对链接：重复定义（两个切片各自实现同一个全局函数）在此暴露。
        merged = tmp_dir / "merged.o"
        proc = safe_subprocess_run(
            ["gcc", "-r", "-nostdlib", "-o", str(merged), *map(str, objects)],
            capture_output=True, text=True, timeout=300,
        )
        if proc.returncode != 0:
            link_errors = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()]
            return [f"链接失败（跨切片符号冲突）: {ln}" for ln in link_errors][:20]

        declared = _declared_functions(code_root)
        defined = _defined_symbols(objects)
        undefined = _undefined_symbols(objects)
        missing_impl = sorted((undefined & declared) - defined)
        if missing_impl:
            errors.append(
                "链接级缺口：生成的头文件声明了、但没有任何 .c 定义（未定义引用）→ "
                + ", ".join(missing_impl[:10])
            )
        never_defined = sorted(declared - defined - undefined)
        if never_defined:
            errors.append(
                "链接级缺口：头文件声明了、但整个切片没有任何实现（也无人调用）→ "
                + ", ".join(never_defined[:10])
            )
    return errors[:20]


_DECL_NAME_RE = re.compile(
    r"^\s*(?:extern\s+)?[A-Za-z_][\w\s\*]*?\b(?P<name>[A-Za-z_]\w*)\s*"
    r"\([^;{]*\)\s*;\s*$"
)


def _declared_functions(code_root: Path) -> set[str]:
    """生成的头文件里声明的函数名（排除 static inline，它定义在头内）。

    按"语句"而不是"行"解析（2026-12-31）：真实模型会把原型拆成多行——

        Std_ReturnType ScmCan_ParseCommand(Can_IdType frameId,
                                           uint8 dlc);

    逐行正则匹配不到这种原型，于是"声明了却没实现"的缺口会被漏报
    （实测 01-can 切片声明 3 个、漏报 1 个）。
    """
    names: set[str] = set()
    for header in code_root.rglob("*.h"):
        body = header.read_text(encoding="utf-8", errors="ignore")
        body = re.sub(r"/\*.*?\*/", " ", body, flags=re.DOTALL)
        body = re.sub(r"//[^\n]*", " ", body)
        # static inline 的函数体里没有 ';'，若不清掉，会把紧随其后的真实
        # 原型并进同一条语句，导致整条被跳过（漏报）。
        body = re.sub(r"static\s+inline[^;{]*\{[^{}]*\}", " ", body)
        body = "\n".join(
            ln for ln in body.splitlines() if not ln.lstrip().startswith("#")
        )
        for statement in body.split(";"):
            flat = re.sub(r"\s+", " ", statement).strip()
            if "(" not in flat or "static inline" in flat:
                continue
            if flat.startswith(("typedef", "struct", "union", "enum")):
                continue
            match = re.match(
                r"(?:extern\s+)?[A-Za-z_][\w\s\*]*?\b(?P<name>[A-Za-z_]\w*)\s*\(",
                flat,
            )
            if match:
                names.add(match.group("name"))
    return names


def _nm_symbols(objects: list[Path], *flags: str) -> set[str]:
    if shutil.which("nm") is None:
        return set()
    proc = safe_subprocess_run(
        ["nm", *flags, *map(str, objects)], capture_output=True, text=True, timeout=120
    )
    symbols: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if parts:
            symbols.add(parts[-1].split("@")[0])
    return symbols


def _defined_symbols(objects: list[Path]) -> set[str]:
    return _nm_symbols(objects, "--defined-only")


def _undefined_symbols(objects: list[Path]) -> set[str]:
    return _nm_symbols(objects, "--undefined-only")


def _bsw_api_digest(project_dir: Path, *, max_headers: int = 40) -> str:
    """Available BSW symbols (types + functions), not just header names.

    只给头文件名不够：模型会按 AUTOSAR 习惯使用 ``EcuM_UserType``、
    ``Dem_Init(NULL_PTR)`` 这类清单外符号，逐个补模板头是补不完的。
    这里把每个头的可用类型与函数名列出，模型据此判断"能调什么"。
    """
    bsw = project_dir / "src" / "bsw"
    if not bsw.exists():
        return "（未检测到 BSW 头目录）"
    lines: list[str] = []
    for header in sorted(bsw.glob("*.h"))[:max_headers]:
        body = header.read_text(encoding="utf-8", errors="ignore")
        types = re.findall(r"\}\s*(\w+)\s*;", body)
        types += re.findall(r"typedef\s+[^;{}]+?\b(\w+)\s*;", body)
        funcs = re.findall(r"\b([A-Z][A-Za-z0-9_]*)\s*\([^;{}]*\)\s*;", body)
        # 函数签名（2026-12-31）：只给函数名时模型会猜参数个数/类型
        # （实测 Port_Init() 少传参数直接编译失败，白烧一轮 repair）。
        signatures: list[str] = []
        plain = re.sub(r"/\*.*?\*/", " ", body, flags=re.DOTALL)
        plain = re.sub(r"//[^\n]*", " ", plain)
        for statement in plain.split(";"):
            flat = " ".join(statement.split())
            if not flat or flat.startswith("#") or "typedef" in flat:
                continue
            match = re.match(
                r"^(?:extern\s+)?[A-Za-z_][\w\s\*]*?\b([A-Z][A-Za-z0-9_]*)\s*\(",
                flat,
            )
            if match:
                signatures.append(flat[:110])
        parts: list[str] = []
        # 结构体字段名必须给出（2026-12-31）：只给类型名时，模型会按自己的
        # 习惯猜字段（实测 Can_PduType 写成 `id` / `swPduHandle`，而模板是
        # AUTOSAR 的 `Id/Length/Data`），每次猜错都要烧掉一轮 repair。
        for match in re.finditer(
            r"typedef\s+struct\s*\{(?P<body>[^}]*)\}\s*(?P<name>\w+)\s*;",
            body, re.DOTALL,
        ):
            fields = re.findall(
                r"\b([A-Za-z_]\w*)\s*(\[[^\]]*\])?\s*;", match.group("body")
            )
            if fields:
                # 数组维度必须保留：`uint8 Data[8]` 若只写 `Data`，模型会当成
                # 指针直接赋值（实测 `status_pdu.Data = ptr` 编译失败）。
                rendered = ", ".join(
                    f"{name}{dim or ''}" for name, dim in fields[:8]
                )
                parts.append(f"结构 {match.group('name')}{{{rendered}}}")
        for match in re.finditer(
            r"typedef\s+enum\s*\{(?P<body>[^}]*)\}\s*(?P<name>\w+)\s*;",
            body, re.DOTALL,
        ):
            values = re.findall(r"\b([A-Z][A-Z0-9_]{2,})\b", match.group("body"))
            if values:
                parts.append(
                    f"枚举 {match.group('name')}{{{', '.join(values[:8])}}}"
                )
        if types:
            parts.append("类型 " + ", ".join(sorted(set(types))[:8]))
        if signatures:
            parts.append("函数 " + " | ".join(signatures[:10]))
        elif funcs:
            parts.append("函数 " + ", ".join(sorted(set(funcs))[:14]))
        if parts:
            lines.append(f"- {header.name}: " + "; ".join(parts))
    return "\n".join(lines) if lines else "（无可用符号）"


def slice_requirement_ids(spec_text: str) -> list[str]:
    """抽取子 spec 的需求 ID（``### SCM-POS-001: ...``），保持出现顺序。"""
    ids: list[str] = []
    for match in _SLICE_REQ_RE.finditer(spec_text or ""):
        rid = match.group("id").upper()
        if rid not in ids:
            ids.append(rid)
    return ids


def uncovered_requirements(spec_text: str, code_root: Path) -> list[str]:
    """切片需求里没有任何 ``@req`` 注解落地的 ID（空洞检测）。

    为什么需要它：规划阶段有"最多 N 个 .c"的上限，模型可能只规划 2 个
    模块就收工，文件都在、语法也过，切片却被记成 verified —— 需求实际
    没实现。这里把"切片声明的需求"与"代码里 `@req` 注解的需求"对齐，
    缺一条就如实判失败，而不是假装完成。
    """
    from yuleosh.codegen.engine import extract_requirement_ids

    wanted = slice_requirement_ids(spec_text)
    if not wanted:
        return []
    annotated: set[str] = set()
    for path in code_root.rglob("*"):
        if path.suffix not in (".c", ".h"):
            continue
        # 派生测试（<code_root>/tests）带着 `@req` 注解，若把它们算进覆盖，
        # 一份没实现的切片会因为测试文件里的注解而"需求已覆盖" —— 假绿。
        if "tests" in path.relative_to(code_root).parts:
            continue
        annotated.update(
            extract_requirement_ids(
                path.read_text(encoding="utf-8", errors="ignore")
            )
        )
    return [rid for rid in wanted if rid not in annotated]


def _slice_contracts(index: dict) -> dict[str, tuple[list[Interface], list[OwnedState]]]:
    """``slice_id → (接口, 状态所有权)``，完全按需求 ID 归属（确定性）。"""
    interfaces = [Interface.from_dict(d) for d in index.get("interfaces") or []]
    states = [OwnedState.from_dict(d) for d in index.get("ownership") or []]
    contracts: dict[str, tuple[list[Interface], list[OwnedState]]] = {}
    for entry in index.get("slices") or []:
        slice_id = str(entry.get("slice_id", ""))
        contracts[slice_id] = select_contracts(
            interfaces, states, entry.get("requirement_ids") or []
        )
    return contracts


def _has_std_types(project: Path) -> bool:
    return (project / "src" / "bsw" / "Std_Types.h").exists()


def _module_of(rel: str) -> str:
    parts = rel.split("/")
    return parts[0] if len(parts) > 1 else ""


def audit_slice_scope(
    new_files: list[str],
    *,
    current_modules: set[str],
    owner_by_module: dict[str, str],
    slice_id: str,
) -> list[str]:
    """本切片**新生成**的文件不得落在别的切片的契约模块里。

    实测模型会在平台切片里顺手把 CAN 模块也实现一遍（"不实现范围"里写着
    也照做），结果 00 切片因 CAN 代码编译失败 → 后面所有切片被中止。这里
    只检查本轮新增文件，历史切片留下的文件不算越界。
    """
    errors: list[str] = []
    for rel in new_files:
        module = _module_of(rel)
        owner = owner_by_module.get(module)
        if owner and owner != slice_id and module not in current_modules:
            errors.append(
                f"切片越界: {rel} 属于切片 {owner} 的契约模块 {module}，"
                f"不属于本切片（{slice_id}）—— 越界实现会把别的切片提前做坏"
            )
    return errors


def _freeze_contract_headers(
    interfaces: list[Interface],
    frozen: dict[str, str],
    code_root: Path,
) -> list[str]:
    """生成后校验并**恢复**冻结头，返回错误。

    模型若无视"禁止输出 .h"重写头文件：
    * 原型与契约不一致 → 判失败（这就是签名漂移）；
    * 仅注释/格式不同 → 恢复工具版本并告警，不算失败。
    无论哪种，磁盘上最终都必须是契约版本，后续编译才有意义。
    """
    errors: list[str] = []
    by_path = {i.header_path(): i for i in interfaces}
    for rel, expected in frozen.items():
        path = Path(code_root) / rel
        if not path.exists():
            errors.append(f"接口契约头文件被删除: {rel}（已恢复）")
        else:
            current = path.read_text(encoding="utf-8", errors="ignore")
            if current != expected:
                drift, _ = audit_headers(
                    [by_path[rel]] if rel in by_path else [], code_root
                )
                if drift:
                    errors.extend(drift)
                else:
                    log.warning(
                        "头文件被模型重写但原型一致，已恢复工具版本: %s", rel
                    )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(expected, encoding="utf-8")
    errors.extend(audit_headers(interfaces, code_root)[0])
    errors.extend(audit_layout(interfaces, code_root))
    return errors


def run_subspecs(
    project_dir: str | Path,
    *,
    slices_dir: str = "subspecs",
    output_dir: str | None = None,
    engine_factory=None,
    max_slices: int | None = None,
    syntax_check: bool = True,
    resume: bool = False,
    audit_requirements: bool = True,
    derive_tests: bool = True,
    fault_injection: bool = False,
) -> dict:
    """Execute sub-specs in dependency order, one codegen run per slice."""
    project = Path(project_dir)
    slices_root = project / slices_dir
    index_path = slices_root / "index.json"
    if not index_path.exists():
        raise FileNotFoundError(
            f"未找到 {index_path} —— 先执行 `yuleosh spec slice <spec>`"
        )
    index = json.loads(index_path.read_text(encoding="utf-8"))
    order = index.get("order") or [s["slice_id"] for s in index.get("slices", [])]
    contracts = _slice_contracts(index)
    # 模块 → 所属切片（用于"越界实现"审计）
    owner_by_module = {
        iface.module: slice_id
        for slice_id, (ifaces, _) in contracts.items()
        for iface in ifaces
    }

    code_root = Path(output_dir) if output_dir else (
        project / "artifacts" / "generated-code" / "subspecs"
    )
    code_root.mkdir(parents=True, exist_ok=True)

    results: list[SliceResult] = []
    # --resume：跳过上次已 verified 的切片，只跑剩余（累积目录保持不变，
    # 后续切片仍能引用已生成的接口）。
    done: set[str] = set()
    # 跳过切片的产物清单继承（2026-12-30）：跳过分支原本把 files 记成 []，
    # 只有真正执行的那一轮才写累积清单 → 下游读 JSON 统计文件数会被误导
    # （实测 --resume 后 6 个切片显示 0 个文件）。
    previous_files: dict[str, list[str]] = {}
    summary_path = code_root.parent / "subspec-run.json"
    if resume and summary_path.exists():
        try:
            previous = json.loads(summary_path.read_text(encoding="utf-8"))
            for s in previous.get("slices", []):
                if s.get("status") != "verified":
                    continue
                done.add(s["slice_id"])
                previous_files[s["slice_id"]] = list(s.get("files") or [])
            log.info("Resume: 跳过已完成切片 %s", sorted(done))
        except (OSError, ValueError) as exc:
            log.warning("Resume: 读取既有执行记录失败（%s），从头开始", exc)
            done = set()
            previous_files = {}

    # 失败隔离（2027-01-02 Phase 4）：一个切片失败只该阻断**它的下游**。
    # 旧实现用 aborted=True 一路中止，01-can 失败会把毫不相关的 05-pos 也
    # 记成 skipped —— 既浪费一轮生成，也让"到底哪儿坏了"更难看清。
    depends_on = {
        str(entry.get("slice_id")): list(entry.get("depends_on") or [])
        for entry in index.get("slices", [])
    }
    failed_slices: set[str] = set()
    for slice_id in order:
        if slice_id in done:
            results.append(SliceResult(
                slice_id, "verified",
                files=list(previous_files.get(slice_id, [])),
                errors=["skip: 前次已 verified"],
            ))
            continue
        if max_slices is not None and len(results) >= max_slices:
            break
        subspec_path = slices_root / slice_id / "spec.md"
        blocked = sorted(set(depends_on.get(slice_id, [])) & failed_slices)
        if blocked:
            results.append(SliceResult(
                slice_id, "skipped",
                errors=["依赖切片失败，依赖已失效: " + ", ".join(blocked)],
            ))
            continue
        if not subspec_path.exists():
            results.append(SliceResult(slice_id, "failed",
                                       errors=[f"缺少子 spec: {subspec_path}"]))
            failed_slices.add(slice_id)
            continue

        subspec_text = subspec_path.read_text(encoding="utf-8")
        slice_ifaces, slice_states = contracts.get(slice_id, ([], []))
        before_files = {
            p.relative_to(code_root).as_posix() for p in code_root.rglob("*.c")
        }
        # 确定性头文件必须先落盘并冻结：签名与目录由 spec 契约决定，
        # 模型只实现 .c（2026-12-31，治"签名漂移 + 布局漂移"）。
        frozen: dict[str, str] = {}
        if slice_ifaces:
            frozen = write_headers(
                slice_ifaces, code_root,
                include_std_types=_has_std_types(project),
            )
        contract_note = ""
        if frozen:
            contract_note = (
                "## 冻结头文件（已由工具生成，位于磁盘）\n"
                + "\n".join(f"- {rel}" for rel in frozen)
                + "\n禁止输出或修改这些 .h；只实现与之匹配的 .c，"
                "实现文件放在同名模块目录下。\n"
                "本切片只允许在以下模块目录下新建实现："
                + ", ".join(i.module for i in slice_ifaces)
                + "；其它模块属于别的切片，写了即判越界失败。\n\n"
            )
        user_prompt = (
            f"{subspec_text}\n\n"
            f"{contract_note}"
            "## 可用的 BSW 符号（只能 include / 使用这些，或本切片自己生成的头）\n"
            f"{_bsw_api_digest(project)}\n\n"
            "禁止使用清单外的类型、函数或头文件（例如 CanIf.h、EcuM_UserType）；"
            "缺少接口时，在代码区**独立一行**写 `// NEEDS: <interface>`"
            "（用 // 行注释，不要写成 /* */，否则嵌在文件头注释块里会触发 "
            "-Wcomment），不要臆造接口。\n\n"
            "## 已生成的接口（只可引用，禁止重定义）\n"
            f"{interface_digest(code_root)}\n"
        )
        sub_session = SimpleNamespace(
            project_dir=str(project),
            name=slice_id,
            spec_path=str(subspec_path),
        )

        try:
            engine = (
                engine_factory(code_root)
                if engine_factory is not None
                else _default_engine(
                    code_root,
                    frozen=tuple(frozen),
                    scope=tuple(i.module for i in slice_ifaces),
                )
            )
            result = engine.generate(sub_session, SYSTEM_PROMPT, user_prompt)
            # engine 在不同分支会把 files 记为 GeneratedFile 或纯路径字符串
            raw_files = getattr(result, "files", []) or []
            generated = [str(getattr(f, "path", f)) for f in raw_files]
            # 记录**累积**产物（最小修复轮只回写少量文件，若只看本轮会
            # 把"切片共产出 8 个文件"误报成 2 个）。
            cumulative = sorted(
                p.relative_to(code_root).as_posix()
                for p in code_root.rglob("*")
                if p.suffix in (".c", ".h")
            )
            files = cumulative or generated
            errors: list[str] = []
            if frozen:
                errors.extend(
                    _freeze_contract_headers(slice_ifaces, frozen, code_root)
                )
            if slice_states:
                errors.extend(audit_ownership(slice_states, code_root))
            new_files = sorted(
                p.relative_to(code_root).as_posix()
                for p in code_root.rglob("*.c")
                if "tests" not in p.relative_to(code_root).parts
            )
            new_files = [f for f in new_files if f not in before_files]
            errors.extend(audit_slice_scope(
                new_files,
                current_modules={i.module for i in slice_ifaces},
                owner_by_module=owner_by_module,
                slice_id=slice_id,
            ))
            if syntax_check:
                # 注意：必须是 extend —— 这里曾写成 `errors =`，把契约/所有权/
                # 越界三类审计结果整体覆盖掉，导致 00-plat-contract 在没有
                # `platform_mode` 的情况下仍被判 verified（假绿）。
                errors.extend(_verify_generated(code_root, project))
            if audit_requirements:
                missing = uncovered_requirements(subspec_text, code_root)
                if missing:
                    errors.append(
                        "切片需求未覆盖: " + ", ".join(missing)
                        + "（生成代码里找不到对应的 `// @req <ID>` 注解，"
                        "该切片尚未实现这些需求，不得判为 verified）"
                    )
            tests_report: dict = {}
            if derive_tests and slice_ifaces:
                # Phase 3: 由冻结接口契约确定性派生测试，编译 + 运行 —— 只过
                # 语法/链接还不够，"能编过但调不通"必须变红。
                from yuleosh.pipeline.slice_ctest import (
                    run_slice_tests,
                    write_slice_tests,
                )

                modules = [i.module for i in slice_ifaces]
                write_slice_tests(
                    code_root, slice_ifaces,
                    needs_std_types_shim=not _has_std_types(project),
                )
                test_errors, tests_report = run_slice_tests(
                    code_root, modules,
                    project_dir=project,
                    needs_std_types_shim=not _has_std_types(project),
                )
                errors.extend(test_errors)
            engine_status = str(getattr(result, "status", "") or "")
            ok = not errors and (
                engine_status == "verified" if engine_status else bool(files)
            )
            status = "verified" if ok else "failed"
            gaps = _contract_gaps(code_root, new_files)
            if gaps:
                print(f"  ⚠️  [切片 {slice_id}] 实现自述缺失接口: "
                      f"{', '.join(gaps)}（契约冻结不完整，spec 级用例可能无法满足）")
            entry = SliceResult(
                slice_id, status, files=files, errors=errors,
                tests=tests_report, contract_gaps=gaps,
            )
        except Exception as exc:  # noqa: BLE001 — 单片失败要如实记录
            entry = SliceResult(slice_id, "failed", errors=[str(exc)[:500]])

        results.append(entry)
        if entry.status != "verified":
            failed_slices.add(slice_id)

    # 兜底（2026-12-30）：旧版本记录里跳过切片的 files 是空列表，用当前
    # 累积产物补齐，保证下游按 JSON 统计时与磁盘一致。
    cumulative_now = sorted(
        p.relative_to(code_root).as_posix()
        for p in code_root.rglob("*")
        if p.suffix in (".c", ".h")
    )
    for r in results:
        if r.status == "verified" and not r.files:
            r.files = list(cumulative_now)

    overall = "verified" if all(r.status == "verified" for r in results) else "failed"
    all_gaps = sorted({gap for r in results for gap in r.contract_gaps})
    summary = {
        "overall": overall,
        "slice_count": len(results),
        "verified": sum(1 for r in results if r.status == "verified"),
        "slices": [r.to_dict() for r in results],
        "contract_gaps": all_gaps,
        "code_root": str(code_root),
    }
    if fault_injection:
        # Phase 3 反证：派生测试必须有牙齿。注入故障后仍全绿 = 测试是空转，
        # 整轮判定不得为 verified。
        from yuleosh.pipeline.slice_ctest import fault_injection_selfcheck

        checks: list[dict] = []
        for slice_id in order:
            slice_ifaces, _states = contracts.get(slice_id, ([], []))
            if not slice_ifaces:
                continue
            outcome = fault_injection_selfcheck(
                code_root, [i.module for i in slice_ifaces],
                project_dir=project,
                needs_std_types_shim=not _has_std_types(project),
            )
            checks.append({"slice_id": slice_id, **outcome})
            if outcome["injected"] and not outcome["turned_red"]:
                summary["overall"] = "failed"
        summary["fault_injection"] = checks
    try:
        (code_root.parent / "subspec-run.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:  # pragma: no cover - defensive
        log.warning("写子 spec 执行记录失败: %s", exc)
    return summary


def _default_engine(
    code_root: Path, *, frozen: tuple[str, ...] = (), scope: tuple[str, ...] = ()
):
    """Build the real codegen engine (file-by-file, 与主流水线一致)."""
    from yuleosh.codegen.engine import CodegenEngine
    from yuleosh.llm.budget import resolve_max_tokens

    # 子 spec 的意义是"单次任务量恒定"：每份切片最多规划 2 个 .c（各配一个
    # 同名 .h），即一次切片 = 最多 2 个实现单元。清单超出上限时引擎全量
    # 生成并告警（2026-12-30 起不再静默丢弃），因此调小上限只收紧原子性，
    # 不会把切片实现生成一半却报 verified。
    os.environ.setdefault("YULEOSH_CODEGEN_MAX_FILES", "2")

    return CodegenEngine(
        output_dir=code_root,
        file_by_file=True,
        # 推理模型的 reasoning 会吃掉 completion 预算：沿用主流水线的
        # codegen 预算（默认 40000），否则 content 为空 → no-files。
        max_tokens=resolve_max_tokens("codegen", 40000),
        # 契约头已由工具生成：模型既不该规划它，也不该改写它。
        frozen_paths=frozen,
        # 只允许写本切片契约模块下的文件（越界实现会把别的切片带崩）。
        scope_dirs=scope,
    )
