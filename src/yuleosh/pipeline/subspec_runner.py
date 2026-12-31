"""逐份执行子 spec（2026-12-29）。

切片由 ``spec_slicing`` 确定性产出；本模块负责按拓扑顺序**一次只跑一份
子 spec**，把单次 codegen 任务量压到恒定大小，并保证：

* 前序切片已生成的**头文件声明**作为冻结接口注入后续切片，只可引用；
* 每份切片生成后立即做语法检查（全量累积目录），接口漂移当场暴露；
* 每份切片还要通过**需求覆盖校验**：切片 spec 里的需求 ID 必须在生成
  代码的 `@req` 注解中出现，缺一条即判失败（否则"规划了 2 个模块、
  少实现一个"这种空洞会被语法全绿掩盖）；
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

log = logging.getLogger("pipeline.subspec_runner")

SYSTEM_PROMPT = (
    "你是资深嵌入式 C 工程师。你只实现当前子 spec 中列出的需求，"
    "不得实现或修改『不实现范围』中的需求。"
    "引用依赖切片已导出的接口，禁止重定义同名符号。"
    "可追溯性是硬要求：每个实现需求的函数上方必须单独一行写 "
    "`// @req <需求ID>`（ID 取自子 spec 的需求标题，多条用逗号分隔）；"
    "缺少注解会被判为需求未覆盖，整个切片作废。"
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


@dataclass
class SliceResult:
    slice_id: str
    status: str  # verified | failed | skipped
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "slice_id": self.slice_id,
            "status": self.status,
            "files": self.files,
            "errors": self.errors,
        }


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
    sources = sorted(code_root.rglob("*.c"))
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
    """生成的头文件里声明的函数名（排除 static inline，它定义在头内）。"""
    names: set[str] = set()
    for header in code_root.rglob("*.h"):
        body = header.read_text(encoding="utf-8", errors="ignore")
        for line in body.splitlines():
            if "static inline" in line or line.lstrip().startswith("#"):
                continue
            match = _DECL_NAME_RE.match(line)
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
        parts: list[str] = []
        if types:
            parts.append("类型 " + ", ".join(sorted(set(types))[:8]))
        if funcs:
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
        annotated.update(
            extract_requirement_ids(
                path.read_text(encoding="utf-8", errors="ignore")
            )
        )
    return [rid for rid in wanted if rid not in annotated]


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

    aborted = False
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
        if aborted:
            results.append(SliceResult(slice_id, "skipped",
                                       errors=["前序切片失败，依赖已失效"]))
            continue
        if not subspec_path.exists():
            results.append(SliceResult(slice_id, "failed",
                                       errors=[f"缺少子 spec: {subspec_path}"]))
            aborted = True
            continue

        subspec_text = subspec_path.read_text(encoding="utf-8")
        user_prompt = (
            f"{subspec_text}\n\n"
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
                else _default_engine(code_root)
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
            if syntax_check:
                errors = _verify_generated(code_root, project)
            if audit_requirements:
                missing = uncovered_requirements(subspec_text, code_root)
                if missing:
                    errors.append(
                        "切片需求未覆盖: " + ", ".join(missing)
                        + "（生成代码里找不到对应的 `// @req <ID>` 注解，"
                        "该切片尚未实现这些需求，不得判为 verified）"
                    )
            engine_status = str(getattr(result, "status", "") or "")
            ok = not errors and (
                engine_status == "verified" if engine_status else bool(files)
            )
            status = "verified" if ok else "failed"
            entry = SliceResult(slice_id, status, files=files, errors=errors)
        except Exception as exc:  # noqa: BLE001 — 单片失败要如实记录
            entry = SliceResult(slice_id, "failed", errors=[str(exc)[:500]])

        results.append(entry)
        if entry.status != "verified":
            aborted = True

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
    summary = {
        "overall": overall,
        "slice_count": len(results),
        "verified": sum(1 for r in results if r.status == "verified"),
        "slices": [r.to_dict() for r in results],
        "code_root": str(code_root),
    }
    try:
        (code_root.parent / "subspec-run.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:  # pragma: no cover - defensive
        log.warning("写子 spec 执行记录失败: %s", exc)
    return summary


def _default_engine(code_root: Path):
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
    )
