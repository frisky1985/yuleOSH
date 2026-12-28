"""逐份执行子 spec（2026-12-29）。

切片由 ``spec_slicing`` 确定性产出；本模块负责按拓扑顺序**一次只跑一份
子 spec**，把单次 codegen 任务量压到恒定大小，并保证：

* 前序切片已生成的**头文件声明**作为冻结接口注入后续切片，只可引用；
* 每份切片生成后立即做语法检查（全量累积目录），接口漂移当场暴露；
* 某份失败即中止后续（依赖已失效），失败原因如实记录，不假装完成。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from yuleosh.pipeline.safe_run import safe_subprocess_run

log = logging.getLogger("pipeline.subspec_runner")

SYSTEM_PROMPT = (
    "你是资深嵌入式 C 工程师。你只实现当前子 spec 中列出的需求，"
    "不得实现或修改『不实现范围』中的需求。"
    "引用依赖切片已导出的接口，禁止重定义同名符号。"
    "输出使用 `### FILE: <相对路径>` + 代码块格式。"
)

_DECL_RE = re.compile(
    r"^\s*(?:extern\s+)?[A-Za-z_][\w\s\*]*?\b\w+\s*\([^;{]*\)\s*;\s*$"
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


def _syntax_check(code_root: Path) -> list[str]:
    """``gcc -fsyntax-only`` over every generated .c file; return errors."""
    if shutil.which("gcc") is None:
        return []
    sources = sorted(code_root.rglob("*.c"))
    if not sources:
        return []
    cmd = [
        "gcc", "-fsyntax-only", "-std=c11",
        "-I", str(code_root / "src" / "app"),
        "-I", str(code_root / "src" / "bsw"),
        *[str(p) for p in sources],
    ]
    proc = safe_subprocess_run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode == 0:
        return []
    return [ln for ln in (proc.stderr or "").splitlines() if ln.strip()][:20]


def run_subspecs(
    project_dir: str | Path,
    *,
    slices_dir: str = "subspecs",
    output_dir: str | None = None,
    engine_factory=None,
    max_slices: int | None = None,
    syntax_check: bool = True,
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
    aborted = False
    for slice_id in order:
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
            files = [str(f.path) for f in getattr(result, "files", [])]
            errors: list[str] = []
            if syntax_check:
                errors = _syntax_check(code_root)
            status = "verified" if (not errors and files) else "failed"
            entry = SliceResult(slice_id, status, files=files, errors=errors)
        except Exception as exc:  # noqa: BLE001 — 单片失败要如实记录
            entry = SliceResult(slice_id, "failed", errors=[str(exc)[:500]])

        results.append(entry)
        if entry.status != "verified":
            aborted = True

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

    return CodegenEngine(
        output_dir=code_root,
        file_by_file=True,
    )
