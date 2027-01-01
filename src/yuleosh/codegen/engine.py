#!/usr/bin/env python3

# @req RS-001  @req SWR-001.1  @req RS-011
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Code generation engine — the D3 coding loop (spec → code → verify → fix).

Flow for one generation run:

1. Build the codegen prompt (spec + architecture + PRD + skills).
2. Call the LLM; parse the response into files (``### FILE: path`` markers
   or JSON payload).
3. Write files under ``artifacts/generated-code/<session>/``.
4. Compile-verify locally (``py_compile`` / ``gcc -fsyntax-only``).
5. On failure, retry up to ``max_retries`` times, each time feeding the
   compiler errors back into the LLM prompt.
6. Write a markdown report (file list / verification / retry rounds) and
   return it.

The engine is deliberately dependency-light: everything is driven by plain
dicts, so tests can inject fake LLM callables and fake verifiers.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from yuleosh.codegen import compilers
from yuleosh.pipeline.session import PipelineSession, PipelineStepError

log = logging.getLogger("yuleosh.codegen.engine")

# Output base relative to the project root.
DEFAULT_OUTPUT_REL = "artifacts/generated-code"

# LLM response marker: "### FILE: path/to/file.py" followed by a fenced block.
_FILE_RE = re.compile(
    r"^###\s*FILE:\s*(?P<path>[^\s]+)\s*$", re.IGNORECASE | re.MULTILINE
)
_FENCE_RE = re.compile(r"^```(?P<lang>[A-Za-z0-9_+-]*)\s*$", re.MULTILINE)

# Traceability hard rule: requirement-related source files must declare @req.
# Auxiliary code with no requirement association may omit the annotation.
_REQ_ANNOTATION_RE = re.compile(
    r"@req\s*[\(\s]\s*([A-Z][A-Z0-9_.\-]+(?:\s*,\s*[A-Z][A-Z0-9_.\-]+)*)",
    re.IGNORECASE,
)
_SOURCE_SUFFIXES = {
    ".py", ".c", ".h", ".cpp", ".hpp", ".cc", ".js", ".ts", ".jsx", ".tsx",
    ".java", ".rs", ".go",
}
_COMMENT_PREFIX = {
    ".py": "#", ".sh": "#",
    ".c": "//", ".h": "//", ".cpp": "//", ".hpp": "//", ".cc": "//",
    ".js": "//", ".ts": "//", ".jsx": "//", ".tsx": "//",
    ".java": "//", ".rs": "//", ".go": "//",
}


class CodegenTraceabilityError(PipelineStepError):
    """Raised when generated source files lack requirement annotations."""


def extract_requirement_ids(text: str) -> list[str]:
    """Return requirement IDs declared via ``@req`` annotations, deduplicated."""
    seen: list[str] = []
    for match in _REQ_ANNOTATION_RE.finditer(text or ""):
        for rid in match.group(1).split(","):
            rid = rid.strip().upper()
            if rid and rid not in seen:
                seen.append(rid)
    return seen


def requirement_annotation_header(path: str, req_ids: list[str]) -> str:
    prefix = _COMMENT_PREFIX.get(Path(path).suffix.lower(), "#")
    return f"{prefix} @req {', '.join(req_ids)}\n"


_PY_CODING_RE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")


def inject_requirement_annotations(content: str, path: str, req_ids: list[str]) -> str:
    """Insert the ``@req`` header at a position that preserves file semantics.

    The header must not displace constructs that are position-sensitive:
    a UTF-8 BOM, a shebang line, or a PEP 263 coding cookie (valid only on
    lines 1-2). Without this, injecting at offset 0 would break executables
    and Python source encodings.
    """
    if not req_ids or extract_requirement_ids(content):
        return content

    header = requirement_annotation_header(path, req_ids)
    bom = ""
    body = content
    if body.startswith("\ufeff"):
        bom, body = "\ufeff", body[1:]

    lines = body.splitlines(keepends=True)
    idx = 0
    if lines and lines[0].startswith("#!"):
        idx = 1
    if (
        Path(path).suffix.lower() == ".py"
        and len(lines) > idx
        and _PY_CODING_RE.match(lines[idx])
    ):
        idx += 1

    head = "".join(lines[:idx])
    if head and not head.endswith("\n"):
        head += "\n"
    return bom + head + header + "".join(lines[idx:])


@dataclass
class GeneratedFile:
    """One code file parsed from the LLM response."""

    path: str
    content: str
    language: str = ""
    requirements: list[str] = field(default_factory=list)


@dataclass
class RoundFailure:
    """One failed codegen round — feeds the brainstorm analysis (2026-08-16)."""

    round_idx: int
    error_signature: str      # 归一化错误签名 (去行号/数字)
    err_count: int            # 该轮错误数 (error: + FAIL:)
    is_behavior: bool         # 是否行为失败 (ctest FAIL) — 区别于纯编译错误
    files: list[str]          # 本轮 LLM 输出的文件


@dataclass
class CodegenResult:
    """Outcome of a codegen run (also serialized into the report)."""

    status: str = "pending"  # generated | verified | failed | no-files
    output_dir: str = ""
    files: list[str] = field(default_factory=list)
    rounds: int = 0
    max_retries: int = 0
    last_errors: str = ""
    verify: dict = field(default_factory=dict)
    started_at: str = field(default_factory=lambda: datetime.now().isoformat())
    finished_at: str = ""
    report_path: str = ""
    # 2026-08-16 (框住 LLM): repair 轮白名单过滤丢弃的文件
    dropped_files: list[str] = field(default_factory=list)
    # 2026-08-16 (3 次失败头脑风暴): 触发时的失败模式分析
    brainstorm: dict = field(default_factory=dict)
    # 2026-08-17 (claude-review run-175442 blocker 1): 编译后行为验证
    # (behavior_verify: 部署生成代码 → 跑真实测试套件 → 回滚) 的结果。
    # 报告必须记录它 — 否则 dev 报告只写 -fsyntax-only, 评审误判
    # "护栏测试从未执行", 且真回归 (FAULT/STOP 门控、阈值公式) 被掩盖。
    behavior_verify_result: str = ""

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "output_dir": self.output_dir,
            "files": list(self.files),
            "rounds": self.rounds,
            "max_retries": self.max_retries,
            "last_errors": self.last_errors,
            "verify": self.verify,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "report_path": self.report_path,
            "dropped_files": list(self.dropped_files),
            "brainstorm": self.brainstorm,
            "behavior_verify_result": self.behavior_verify_result,
        }


def default_output_dir(project_dir: str | Path, session_name: str) -> Path:
    """``<project_dir>/artifacts/generated-code/<session_name>``.

    Overridable via the ``OSH_CODEGEN_DIR`` env var (absolute or relative
    to the project dir).
    """
    project_dir = Path(project_dir)
    env_dir = os.environ.get("OSH_CODEGEN_DIR")
    if env_dir:
        base = Path(env_dir)
        if not base.is_absolute():
            base = project_dir / base
    else:
        base = project_dir / DEFAULT_OUTPUT_REL
    return (base / session_name).resolve()


def parse_generated_files(llm_output: str) -> list[GeneratedFile]:
    """Parse an LLM codegen response into :class:`GeneratedFile` objects.

    Supports two formats:

    1. JSON payload::

           {"files": [{"path": "src/foo.py", "content": "..."}]}

    2. Markdown markers::

           ### FILE: src/foo.py
           ```python
           ... code ...
           ```

    Returns an empty list when nothing parseable is found.
    """
    text = (llm_output or "").strip()
    if not text:
        return []

    # --- Format 1: JSON payload ---
    try:
        data = json.loads(text)
        entries = data.get("files") if isinstance(data, dict) else data
        if isinstance(entries, list) and entries:
            files: list[GeneratedFile] = []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                path = entry.get("path") or entry.get("file")
                content = entry.get("content")
                if path and content is not None:
                    reqs = entry.get("requirements") or []
                    files.append(
                        GeneratedFile(path=str(path), content=str(content),
                                      language=entry.get("language", ""),
                                      requirements=[str(r).strip().upper() for r in reqs if str(r).strip()])
                    )
            if files:
                return files
    except (json.JSONDecodeError, AttributeError, ValueError):
        pass  # fall through to marker format

    # --- Format 2: ### FILE: markers ---
    files = []
    matches = list(_FILE_RE.finditer(text))
    for i, m in enumerate(matches):
        path = m.group("path").strip().strip("`").strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end]
        lang = ""
        content = body
        fences = list(_FENCE_RE.finditer(body))
        if len(fences) >= 2:
            lang = fences[0].group("lang")
            content = body[fences[0].end(): fences[-1].start()]
        elif fences:
            # Truncated response: only an opening fence (or unpaired fences).
            # Strip a leading fence so the file content itself is clean.
            lang = fences[0].group("lang")
            content = body[fences[0].end():]
            # If there is a trailing fence without a matching opener, drop it.
            if content.rstrip().endswith("```"):
                idx = content.rstrip().rfind("```")
                content = content[:idx]
        files.append(GeneratedFile(path=path, content=content.strip("\n"),
                                   language=lang,
                                   requirements=extract_requirement_ids(content)))
    return files


def _safe_relative_path(raw: str) -> str:
    """Sanitize a generated relative path (strip ``../`` and leading slashes)."""
    p = raw.replace("\\", "/").lstrip("/")
    parts = [part for part in p.split("/") if part not in ("", ".", "..")]
    return "/".join(parts) if parts else "generated.txt"


class CodegenEngine:
    """Runs the generate → verify → fix loop.

    Args:
        output_dir: Where generated files land.  Defaults to
            ``<project>/artifacts/generated-code/<session>``.
        max_retries: Max repair rounds after a failed compile (default 3).
        llm_client: Optional callable ``(system, user, **kw) -> dict``.
            Defaults to ``None`` → resolved via the session at run time.
        verifier: Optional ``callable(files) -> dict`` override (tests).
        max_tokens: LLM max_tokens kwarg.
    """

    def __init__(
        self,
        output_dir: Optional[str | Path] = None,
        max_retries: int = 3,
        llm_client: Optional[Callable] = None,
        verifier: Optional[Callable] = None,
        max_tokens: int = 4096,
        seed_dir: Optional[str | Path] = None,
        seed_contract: Optional[dict[str, set[str]]] = None,
        behavior_verify: Optional[Callable] = None,
        brainstorm_after_failures: int = 3,
        structural_features: Optional[dict[str, list[str]]] = None,
        forbidden_features: Optional[dict[str, list[str]]] = None,
        requirement_ids: Optional[list[str] | set[str]] = None,
        autosar_rules: Optional[dict] = None,
        platform: Optional[str] = None,
        event_handler: Optional[Callable[[str, dict], None]] = None,
        file_by_file: bool = False,
        frozen_paths: Optional[Iterable[str]] = None,
        scope_dirs: Optional[Iterable[str]] = None,
    ):
        self.output_dir = Path(output_dir) if output_dir else None
        # 冻结文件 (2026-12-31): 由 spec 契约确定性生成的头文件，模型不得生成/
        # 改写。实测模型会把自己的头重写成 `#include "自己"`（无限自包含），
        # 只在生成结束后恢复不够 —— 生成期间就必须把它排除在清单之外。
        self.frozen_paths = {
            CodegenEngine._norm_path(str(p)) for p in (frozen_paths or ())
        }
        # 本切片的实现范围（顶层目录名）。模型会无视 prompt 里的"不实现范围"
        # 顺手把别的模块实现一遍（实测平台切片写了 CAN 模块，因缺头文件直接
        # 把整个切片带崩）——范围外的写入在这里硬丢弃。
        self.scope_dirs = {str(d).strip("/") for d in (scope_dirs or ())}
        self.max_retries = max(0, int(max_retries))
        self.llm_client = llm_client
        self.verifier = verifier or compilers.compile_verify
        self.max_tokens = max_tokens
        # 方案 C seed 增量 (2026-08-12): 项目现有代码基线目录。
        # 提供时 engine 把 src/** 复制到输出目录, LLM 只增量修改。
        self.seed_dir = Path(seed_dir) if seed_dir else None
        # seed 契约 (2026-08-16, C): rel_path -> 现有公共函数名集合。
        # 生成代码删除既有公共函数 → 判定回归, 进入 repair 轮。
        self.seed_contract = seed_contract
        # 行为验证钩子 (2026-08-16, A): callable(out_dir) -> 错误文本 or ""。
        # 编译通过后额外跑真实行为测试, 失败反馈给 LLM 修复 — 防止
        # "编译通过但删了 PINCH_REVERSAL 启动序列" 类逻辑回归流到 deploy。
        self.behavior_verify = behavior_verify
        # 3 次失败 → 头脑风暴 (2026-08-16, 老板指令): 连续失败达到阈值时
        # 引擎做失败模式分析 + 强制恢复 seed 基线, 下一轮用脑暴指令。
        self.brainstorm_after_failures = max(1, int(brainstorm_after_failures))
        # 结构性 smoke 特征 (2026-08-17, window-anti-pinch r21): 项目配置的
        # {rel_path_glob: [必须保留的特征子串]} — 编译通过后、行为验证前
        # 检查。LLM 全量重写时"编译能过但删了核心功能路径" (防夹检测/
        # 反转序列) 是静默回归, 行为验证可能因环境 (ARM 链接) 根本没跑到;
        # 特征级检查在链接之前拦截, 给 LLM 明确修复指令。
        self.structural_features = structural_features or {}
        # 禁止特征 (2026-08-17, r21b): {rel_path_glob: [禁止出现的子串]} —
        # 链接级/语义级反模式。行为验证能报链接错误 (如 ARM __aeabi_ldivmod
        # 因 int64 除法), 但 4 轮 repair 里 LLM 不理解为啥要改 (报错信息是
        # 链接器输出, 不指代码行)。禁止特征在链接前直接说"这里不能出现
        # (int64_t)", 修复指令明确可执行。
        self.forbidden_features = forbidden_features or {}
        # 可追溯性硬规则 (2026-11-08): spec 中的受控需求 ID 集合。
        # 生成源文件必须带 @req 注解；提供集合时还会校验 ID 是否在 spec 范围内。
        self.requirement_ids = {
            str(r).strip().upper() for r in (requirement_ids or []) if str(r).strip()
        }
        from yuleosh.codegen.autosar import normalize_autosar_rules
        self.autosar_rules = normalize_autosar_rules(autosar_rules)
        # NC-11: 平台模式（BARE_METAL_MCU / AUTOSAR_CP / HOST_SIM / AUTO）。
        # 生成后按平台规则校验目录布局，越界产物进入 repair 轮。
        from yuleosh.project_meta import normalize_platform

        self.platform = normalize_platform(platform)
        self.event_handler = event_handler
        # seed 基线内存快照 (rel_path -> content), _sync_seed 后立即抓取,
        # 供头脑风暴强制恢复 — 不依赖 seed_dir 磁盘 (测试里 seed_dir 可能
        # 指向 out_dir, 磁盘已被 LLM 污染)。
        self._seed_baseline: dict[str, str] = {}

        # 逐文件生成 (2026-12-28, 方案 B): 推理模型会把 max_tokens 全部消耗
        # 在 reasoning_tokens 上，单次"输出全部文件"经常得到空 content 或半截
        # 文件。开启后先要一份文件清单，再对每个文件单独调用一次，把长输出
        # 拆成多个短输出。默认关闭以保持既有单次生成行为；可用
        # YULEOSH_CODEGEN_FILE_BY_FILE=1 或 codegen.file_by_file 开启。
        env_fbf = os.environ.get("YULEOSH_CODEGEN_FILE_BY_FILE", "").strip().lower()
        self.file_by_file = bool(file_by_file) or env_fbf in ("1", "true", "yes")
        # 单次运行最多生成的文件数（拆分后文件更多，默认 12）。
        self.file_by_file_max_files = int(
            os.environ.get("YULEOSH_CODEGEN_MAX_FILES", "12") or "12"
        )
        # 单文件提示保留的原始上下文前缀字符数（超出截断，避免 reasoning
        # 预算再次被长上下文吃掉）。
        self.file_by_file_context_chars = int(
            os.environ.get("YULEOSH_CODEGEN_CONTEXT_CHARS", "12000") or "12000"
        )
        # 单文件行数上限（清单约束 + 截断重试提示共用）。
        self.file_by_file_max_lines = int(
            os.environ.get("YULEOSH_CODEGEN_MAX_LINES", "300") or "300"
        )
        # 最近一次 LLM 调用的服务端结束原因（2026-12-31）。"length" 是权威
        # 截断信号，优先于花括号/围栏启发式；空串表示服务端没给结论。
        self.last_finish_reason = ""

    def _emit(self, event: str, **data) -> None:
        """Publish progress without allowing observers to break code generation."""
        if self.event_handler is None:
            return
        try:
            self.event_handler(event, data)
        except Exception:  # noqa: BLE001 — progress reporting is best effort
            log.debug("Codegen event handler failed", exc_info=True)

    # ---- Main entry ---------------------------------------------------

    def generate(
        self,
        session: PipelineSession,
        system_prompt: str,
        user_prompt: str,
        language_hint: Optional[str] = None,
        build_cmd: Optional[list[str]] = None,
        cflags: Optional[list[str]] = None,
    ) -> CodegenResult:
        """Run the full generate → verify → fix loop.

        Returns a :class:`CodegenResult` (never raises on compile failure —
        the failure is recorded in the result/report).  LLM transport errors
        still raise :class:`PipelineStepError`.

        方案 C seed 增量 (2026-08-12):
        - 提供 seed_dir 时先把项目 src 基线复制到输出目录, LLM 只输出
          新增/修改文件, 未修改文件保留 seed 副本 → 不再从零全量重写。
        - verify 验证**整个输出目录** (seed + 本轮修改), 而非只验证本轮
          LLM 输出的文件 — 跨文件引用 (app→hal) 才能被捕获。
        - best-state 回滚: 每轮 verify 失败时比较错误数, 只更新到更优的
          版本; 越修越坏的轮次回滚到历史最佳 → 杜绝"全量重发越改越坏"。
        """
        result = CodegenResult(max_retries=self.max_retries)
        out_dir = self.output_dir or default_output_dir(
            session.project_dir, session.name
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        result.output_dir = str(out_dir)

        # seed 基线复制 (方案 C)
        if self.seed_dir is not None:
            copied = self._sync_seed(self.seed_dir, out_dir)
            log.info("Codegen seed sync: %d baseline files copied", len(copied))
            # 2026-08-16: 复制后立即内存快照 — 头脑风暴强制恢复用
            self._seed_baseline = self._snapshot_files(out_dir)

        repair_context = ""
        best_state: dict[str, str] = {}   # rel_path -> content (错误数最少版本)
        best_error_count: Optional[int] = None
        # 2026-08-16 (框住 LLM): repair 轮白名单 = 上一轮错误涉及文件 +
        # seed_contract 文件 + (行为失败时)上轮 LLM 输出文件。LLM 输出
        # 白名单外文件 → 引擎丢弃, 不写盘。
        allowlist: Optional[set[str]] = None
        # 2026-08-16 (3 次失败头脑风暴): 失败历史 + 触发标记
        failure_history: list[RoundFailure] = []
        brainstorm_done = False
        for round_idx in range(self.max_retries + 1):
            result.rounds = round_idx + 1
            autosar_failed = False
            self._emit(
                "generation_started" if round_idx == 0 else "repair_started",
                attempt=round_idx + 1,
                error_count=self._error_count(result.last_errors) if round_idx else 0,
            )
            if self.file_by_file and round_idx == 0:
                # 逐文件生成 (2026-12-28, 方案 B): 先取文件清单，再对每个
                # 文件单独调用一次。推理模型"一次输出全部文件"时会把
                # max_tokens 全部消耗在 reasoning 上，返回空或半截内容。
                files = self._generate_file_by_file(
                    session, system_prompt, user_prompt
                )
                if files:
                    log.info(
                        "Codegen file-by-file: %d file(s) generated", len(files)
                    )
                else:
                    log.warning(
                        "Codegen file-by-file produced no files — "
                        "falling back to single-shot generation"
                    )
                    llm_output = self._call_llm(
                        session, system_prompt, user_prompt, repair_context
                    )
                    files = parse_generated_files(llm_output)
            else:
                # 最小改动修复（2026-12-29）：只重写验证错误点名的文件，
                # 其余文件保持磁盘现状。无法解析出报错文件时回退整轮生成。
                repair_targets: list[str] = []
                if self.file_by_file and os.environ.get(
                    "YULEOSH_CODEGEN_MINIMAL_REPAIR", "1"
                ).strip() != "0":
                    repair_targets = self._repair_targets(
                        result.last_errors, out_dir
                    )
                if repair_targets:
                    log.info(
                        "Codegen round %d: minimal repair on %s",
                        round_idx + 1, repair_targets,
                    )
                    files = self._repair_files(
                        session, system_prompt, user_prompt,
                        repair_context, repair_targets, out_dir,
                    )
                    if not files:
                        log.warning(
                            "Minimal repair produced no files — "
                            "falling back to full-round generation"
                        )
                        llm_output = self._call_llm(
                            session, system_prompt, user_prompt, repair_context
                        )
                        files = parse_generated_files(llm_output)
                else:
                    llm_output = self._call_llm(
                        session, system_prompt, user_prompt, repair_context
                    )
                    files = parse_generated_files(llm_output)
            if not files:
                result.status = "no-files"
                result.last_errors = (
                    "LLM response contained no parseable files "
                    "(expected '### FILE: <path>' markers or JSON payload)"
                )
                break

            # ── 框住 LLM: repair 轮白名单硬过滤 (2026-08-16) ─────────
            if allowlist is not None:
                # 头文件豁免（2026-12-29）：公共类型头常由修复轮新建
                # （如 Scm_Contract_Types.h）。若按白名单丢弃它，
                # 调用方 #include 立即 fatal error，反而逼模型反复改写。
                # 头文件不含实现，保留风险远小于丢弃。
                effective_allowlist = set(allowlist) | {
                    f.path for f in files if f.path.endswith(".h")
                }
                kept, dropped = self._filter_out_of_scope(files, effective_allowlist)
                if dropped:
                    result.dropped_files.extend(dropped)
                    log.warning(
                        "Codegen round %d: dropped out-of-scope files %s "
                        "(allowlist: %s)",
                        round_idx + 1, sorted(dropped), sorted(allowlist),
                    )
                files = kept
                if not files:
                    result.status = "failed"
                    result.last_errors = (
                        "LLM only emitted files outside the allowed repair "
                        f"scope ({sorted(allowlist)}); all dropped. "
                        "Stop touching unrelated files."
                    )
                    break

            if self.frozen_paths or self.scope_dirs:
                kept = [
                    f for f in files
                    if self._norm_path(f.path) not in self.frozen_paths
                    and self._in_scope(f.path)
                ]
                dropped = [f.path for f in files if f not in kept]
                if dropped:
                    log.warning(
                        "Codegen: 丢弃冻结/越界写入 %s", sorted(set(dropped))
                    )
                    files = kept
                    if not files:
                        result.status = "failed"
                        result.last_errors = (
                            "LLM 只输出了冻结契约头或其它切片的文件，"
                            "未产生本切片的实现文件"
                        )
                        break

            written = self.write_files(files, out_dir)
            result.files = [str(p) for p in written]

            # ── 确定性修复 (2026-08-20, G-17) ────────────────────────
            # LLM 重写会丢掉 seed 基线的 (void)param; 未用参数抑制 →
            # 项目真实 -Werror -Wunused-parameter 失败且 4 轮 repair 修不好。
            # 机械转换引擎直接做, 不让已知编译错误进入 repair LLM。
            sync_n = self._sync_void_suppressions(out_dir, written)
            if sync_n:
                log.info(
                    "Codegen void-suppression sync: %d suppression(s) applied",
                    sync_n,
                )

            # verify 整个输出目录 (seed 副本 + 本轮修改) — 跨文件引用可被捕获
            verify_files = self._collect_code_files(out_dir)
            # 2026-08-12: 默认 verifier 透传项目根 → 生成的 app 代码可
            # 编译验证宿主项目 HAL API (src/hal/include 等)。自定义
            # verifier 不接收 project_root, 保持旧调用。
            if self.verifier is compilers.compile_verify:
                verify = self.verifier(
                    verify_files, language=language_hint, build_cmd=build_cmd,
                    project_root=getattr(session, "project_dir", None),
                    cflags=cflags,
                    platform=self.platform,
                )
            else:
                verify = self.verifier(
                    verify_files, language=language_hint, build_cmd=build_cmd,
                    cflags=cflags,
                )
            result.verify = verify
            if verify.get("ok"):
                # ── 编译通过后的追加验证 (2026-08-16) ──────────────────
                # 编译通过 ≠ 行为正确: LLM 会删掉"它觉得多余"的修复块
                # (PINCH_REVERSAL 启动序列 3 次被删, 行为护栏在 deploy 才
                # 拦截)。编译后追加两道检查, 失败也进 repair 轮:
                #   C) seed 契约: 生成代码不得删除既有公共函数
                #   A) 行为验证: 真实测试套件跑一遍生成代码
                extra_errors = self._check_seed_contract(out_dir)
                autosar_errors = self._check_autosar_layout(out_dir)
                autosar_failed = bool(autosar_errors)
                if autosar_errors:
                    extra_errors = (extra_errors + "\n" if extra_errors else "") + autosar_errors
                # NC-11: 平台越界（BARE_METAL 工程出现 RTE/SchM/arxml）
                platform_errors = self._check_platform_layout(out_dir)
                if platform_errors:
                    extra_errors = (
                        (extra_errors + "\n" if extra_errors else "") + platform_errors
                    )
                # ── 结构性 smoke 特征 (2026-08-17) ──────────────────
                # 编译通过但核心功能路径被删 (防夹检测/反转序列) — 行为验证
                # 可能因环境 (ARM 链接) 无法执行, 特征级检查在链接前拦截。
                extra_errors = self._check_structural_features(
                    out_dir, extra_errors
                )
                # ── 禁止特征 (2026-08-17, r21b) ─────────────────────
                # 链接级反模式 (int64 除法 → ARM __aeabi_ldivmod): 行为验证
                # 报错但不指代码行, LLM 4 轮修不好; 这里直接点名禁止子串。
                extra_errors = self._check_forbidden_features(
                    out_dir, extra_errors
                )
                if self.behavior_verify is not None:
                    try:
                        behavior_errors = self.behavior_verify(out_dir)
                        result.behavior_verify_result = (
                            "PASS (临时部署验证: 生成代码暂替 src/ 跑真实测试套件, "
                            "验证后恢复原代码, 0 失败)"
                            if not behavior_errors
                            else f"FAIL ({behavior_errors})"
                        )
                        if behavior_errors:
                            extra_errors = (
                                (extra_errors + "\n" if extra_errors else "")
                                + behavior_errors
                            )
                    except Exception as e:  # pragma: no cover - defensive
                        log.warning("Codegen behavior verify failed: %s", e)
                        result.behavior_verify_result = f"ERROR ({e})"
                else:
                    result.behavior_verify_result = "SKIPPED (no behavior_verify configured)"
                if extra_errors:
                    errors = extra_errors
                    result.last_errors = errors
                    log.warning(
                        "Codegen round %d: compile ok but contract/behavior "
                        "FAILED — repair round",
                        round_idx + 1,
                    )
                    # 落入下方 repair 逻辑 (truncated/best-state/repair_context)
                else:
                    result.status = "verified"
                    result.last_errors = ""
                    self._emit("generation_validated", attempt=round_idx + 1)
                    break

            errors = (verify.get("errors") or "").strip()
            if not errors and result.last_errors:
                errors = result.last_errors
            result.last_errors = errors or f"verification failed ({verify.get('command')})"
            self._emit(
                "validation_failed",
                attempt=round_idx + 1,
                error_count=self._error_count(result.last_errors),
            )
            log.warning(
                "Codegen round %d failed verification: %s",
                round_idx + 1, result.last_errors[:300],
            )

            # 2026-08-14 (headlamp dogfood #4): LLM 输出截断检测 — 大项目
            # 一次输出超 max_tokens → 文件被截断, 编译错误永远存在。检测到
            # 截断文件时, repair 提示要求**只重发这些完整文件**, 避免再次
            # 全量输出 → 再次截断 (无效 repair 循环)。
            truncated = self._detect_truncated_files(files)
            if truncated:
                log.warning(
                    "Codegen round %d: truncated files detected: %s",
                    round_idx + 1, truncated,
                )

            # best-state 回滚 (方案 C): 错误数更少才更新快照; 否则回滚到
            # 历史最佳, 下一轮基于最佳版本修复而非"越修越坏"的当前版本。
            err_count = self._error_count(errors)
            if best_error_count is None or err_count < best_error_count:
                best_error_count = err_count
                best_state = self._snapshot_files(out_dir)
                log.info(
                    "Codegen round %d: new best state (%d errors)",
                    round_idx + 1, err_count,
                )
            else:
                self._restore_files(out_dir, best_state)
                log.info(
                    "Codegen round %d: worse (%d >= %d) — rolled back to best state",
                    round_idx + 1, err_count, best_error_count,
                )

            # ── 3 次失败 → 头脑风暴 (2026-08-16, 老板指令) ────────────
            # 记录失败模式 (错误签名 / 趋势 / 是否行为失败), 连续失败达到
            # 阈值时: 引擎做失败模式分析 + 强制恢复 seed 基线, 下一轮用
            # 脑暴指令 (恢复基线语义 vs 最小修改 vs 停止恶化), 不再盲目重试。
            failure_history.append(RoundFailure(
                round_idx=round_idx,
                error_signature=self._error_signature(errors),
                err_count=err_count,
                is_behavior=("FAIL" in errors or "行为" in errors),
                files=[f.path for f in files],
            ))
            if not brainstorm_done and len(failure_history) >= self.brainstorm_after_failures:
                brainstorm_done = True
                analysis = self._brainstorm(failure_history)
                result.brainstorm = analysis
                # 引擎强制恢复 seed 基线 (LLM 新增文件保留) — 不靠 LLM 自觉
                restored = self._restore_seed_baseline(out_dir)
                log.warning(
                    "Codegen round %d: BRAINSTORM triggered (strategy=%s, "
                    "reason=%s) — restored %d files to seed baseline",
                    round_idx + 1, analysis.get("strategy"),
                    analysis.get("reason"), restored,
                )

            if round_idx < self.max_retries:
                # 下一轮的允许修改范围: 错误涉及文件 + seed_contract 文件;
                # 行为失败 (错误文本只有测试文件) 时加上本轮 LLM 输出文件。
                if brainstorm_done:
                    repair_context = self._format_brainstorm_context(
                        result.brainstorm, result.last_errors, files, best_state,
                        seed_baseline=self._seed_baseline,
                    )
                else:
                    repair_context = self._format_repair_context(
                        result.last_errors, files, best_state,
                        truncated_files=truncated,
                        seed_baseline=self._seed_baseline,
                    )
                # 分层校验失败需要允许模型新增/移动整个层的文件，不能被
                # 普通编译 repair 的“仅本轮文件”白名单锁死在扁平目录里。
                allowlist = None if autosar_failed else self._build_allowlist(
                    result.last_errors, files, self.seed_contract,
                )

        result.finished_at = datetime.now().isoformat()
        if result.status == "pending":
            result.status = "failed"

        # ── 最终产物终验 (2026-08-18, r21j blocker 2/3 根因) ──────────
        # 循环内 result.verify / behavior_verify_result 记录的是最后一次
        # verify 时刻的状态; 之后 best-state 回滚 / brainstorm seed 恢复
        # 可能覆盖磁盘产物 → report 与最终产物失步 (评审用磁盘实测对不上
        # report 的 PASS/FAIL)。终验对**最终磁盘产物**重新执行完整验证链,
        # report 以此为准; 全过则惊喜晋级 verified (部署照常), 否则如实
        # 报告失败 (含全量失败文本, 不截断到 2 条)。
        # 例外: result.files 为空 (no-files / 首轮即无有效输出) 时跳过 —
        # 磁盘产物只是 seed 自身, LLM 没有产出, 不得借终验假晋级。
        if result.status != "verified" and result.files:
            self._final_verify(result, session, out_dir, language_hint,
                               build_cmd, cflags)

        result.report_path = str(self._write_report(result, session))
        return result

    # ---- Steps ---------------------------------------------------------

    # ---- File-by-file generation (2026-12-28, 方案 B+A) ----------------
    # 推理模型（doubao-seed-2-2 等）的 completion 预算会被 reasoning_tokens
    # 吃掉：实测 max_tokens=16000 时 content 为空，40000 时只产出 2 个文件。
    # 逐文件生成把"一次长输出"拆成"清单 + N 次短输出"；清单阶段强制按功能
    # 拆分并限制单文件行数，单文件被截断时带约束重试一次（方案 A）。

    _PLAN_LINE_RE = re.compile(
        r"^###\s*FILE:\s*(?P<path>[^\s—\-]+)\s*(?:[—-]\s*(?P<purpose>.*))?$",
        re.MULTILINE,
    )

    _BLOCK_HEADING_RE = re.compile(r"^#{2,4}\s+\S.*$", re.MULTILINE)
    _CONTEXT_TRUNCATED_MARKER = "\n\n[... 上下文已截断以满足单文件输出预算 ...]"

    def _split_context_blocks(
        self, text: str
    ) -> tuple[str, list[tuple[str, str]]]:
        """Split a markdown document into ``(preamble, [(heading, block)])``."""
        matches = list(self._BLOCK_HEADING_RE.finditer(text))
        if len(matches) < 2:
            return text, []
        blocks: list[tuple[str, str]] = []
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            blocks.append((m.group(0).lstrip("#").strip(), text[m.start():end]))
        return text[: matches[0].start()], blocks

    def _truncate_context(self, user_prompt: str, *, focus: str = "") -> str:
        """Fit the prompt into the single-file budget without dropping 需求.

        旧实现直接截断**前缀**：需求文档超长时，尾部段落（安全需求、验收
        场景）整段丢失，模型不可能生成对应实现——这是静默丢需求，比截断
        更危险。新实现按 markdown 标题切成需求段落，按 ``focus``（目标文件
        路径 + 职责）的相关度挑选，并显式列出被省略的段落标题，便于审计。
        """
        limit = self.file_by_file_context_chars
        text = user_prompt or ""
        if len(text) <= limit:
            return text

        preamble, blocks = self._split_context_blocks(text)
        if not blocks:
            return text[:limit] + self._CONTEXT_TRUNCATED_MARKER

        head = preamble[: limit // 4]
        # 预留尾部省略说明的空间，避免说明本身把 prompt 顶出预算。
        budget = max(limit - len(head) - 300, 0)

        order = list(range(len(blocks)))
        if focus:
            terms = {w.lower() for w in re.findall(r"[A-Za-z0-9_]{3,}", focus)}
            if terms:
                def _score(idx: int) -> tuple[int, int]:
                    heading, block = blocks[idx]
                    haystack = f"{heading}\n{block}".lower()
                    hits = sum(1 for t in terms if t in haystack)
                    return (-hits, idx)

                order = sorted(range(len(blocks)), key=_score)

        picked: list[int] = []
        used = 0
        for idx in order:
            block = blocks[idx][1]
            if used + len(block) <= budget:
                picked.append(idx)
                used += len(block)

        if picked:
            picked.sort()
            picked_set = set(picked)
            body = "".join(blocks[i][1] for i in picked)
            dropped = [blocks[i][0] for i in range(len(blocks))
                       if i not in picked_set]
        else:
            # 单块就超预算：保留相关度最高的那块的前半，避免空上下文。
            first = order[0]
            body = blocks[first][1][:budget]
            dropped = [blocks[i][0] for i in range(len(blocks)) if i != first]

        note = ""
        if dropped:
            preview = "，".join(dropped[:8]) + (" 等" if len(dropped) > 8 else "")
            note = (f"\n\n[... 因输出预算省略 {len(dropped)} 个段落: "
                    f"{preview} ...]")
            log.info(
                "Codegen context: 省略 %d/%d 个段落 (focus=%s): %s",
                len(dropped), len(blocks), focus or "-", preview,
            )
        return head + body + note + self._CONTEXT_TRUNCATED_MARKER

    def _plan_generation_files(
        self,
        session: PipelineSession,
        system_prompt: str,
        user_prompt: str,
    ) -> list[tuple[str, str]]:
        """Ask the LLM for a file list only (no code) — short, safe output."""
        prompt = (
            f"{self._truncate_context(user_prompt)}\n\n"
            "## 本次任务：只输出文件清单（严禁输出任何代码）\n"
            "为满足上述需求，列出需要新增或修改的源文件，每行一个：\n"
            "### FILE: <相对路径> — <该文件职责，一句话>\n"
            "拆分约束（必须遵守）：\n"
            "1. 每个 .c 文件只承担一个功能职责（例如位置调节、舒适性控制、"
            "记忆功能、通信、诊断、电源管理分别独立），禁止把多个功能"
            "塞进同一个 .c；\n"
            f"2. 每个 .c 文件控制在 {self.file_by_file_max_lines} 行以内，"
            "超出则继续按子功能拆分；\n"
            "3. 头文件只放声明与类型，实现放在对应的 .c；\n"
            f"4. 最多 {self.file_by_file_max_files} 个 .c 实现文件"
            "（每个 .c 配一个同名 .h，头文件不占用该上限），"
            "超出说明切片过大，优先覆盖本切片的核心功能。\n"
        )
        try:
            out = self._call_llm(session, system_prompt, prompt)
        except Exception as e:  # transport failure → 上层回退单次生成
            log.warning("Codegen file-by-file planning failed: %s", e)
            return []
        plan: list[tuple[str, str]] = []
        seen: set[str] = set()
        for m in self._PLAN_LINE_RE.finditer(out or ""):
            path = m.group("path").strip().strip("`")
            if not path or path in seen:
                continue
            # 2026-12-31: 清单里出现过 `### FILE: 00` 这种没有扩展名的垃圾行，
            # 落盘后变成一个名叫 `00` 的文件，验证器判"无源文件"直接假绿。
            # 源文件必须有扩展名，否则丢弃并留痕。
            if not Path(path).suffix:
                log.warning(
                    "Codegen plan: 忽略无扩展名的文件路径 '%s'（不是源文件）", path
                )
                continue
            seen.add(path)
            plan.append((path, (m.group("purpose") or "").strip()))
        return plan

    @staticmethod
    def _pick_target_file(
        files: list[GeneratedFile], path: str
    ) -> Optional[GeneratedFile]:
        """Select the generated file matching ``path`` (fallback: first)."""
        if not files:
            return None
        target = path.lstrip("./")
        for f in files:
            if f.path == path or f.path.lstrip("./").endswith(target):
                f.path = path
                return f
        first = files[0]
        first.path = path
        return first

    def _generate_single_file(
        self,
        session: PipelineSession,
        system_prompt: str,
        user_prompt: str,
        *,
        path: str,
        purpose: str,
        plan_paths: list[str],
        generated_paths: list[str],
        header_contract: str = "",
    ) -> Optional[GeneratedFile]:
        """Generate exactly one file; returns None when the response is empty.

        单文件被截断（花括号不平衡 / 末行不完整）或超过行数上限时，带
        "拆小 + 精简"约束重试一次，避免把半截代码写盘。

        ``header_contract``：同名头文件的完整内容。逐文件生成时头文件先于
        .c 产出，若不把声明作为冻结契约注入，.c 的签名极易与头文件漂移
        （实测 ``conflicting types for 'X_Init'``），进而整轮验证失败。
        """
        contract_block = ""
        if header_contract.strip():
            contract_block = (
                "\n## 本文件的头文件契约（必须逐字一致，禁止改动）\n"
                "以下头文件已经生成并冻结：其中的函数签名、类型、宏都不得修改；"
                "本实现文件必须与之完全一致（含参数、返回类型、static/FUNC 宏）。\n"
                f"```c\n{header_contract.strip()}\n```\n"
            )
        prompt = (
            f"{self._truncate_context(user_prompt, focus=f'{path} {purpose}')}\n\n"
            "## 本次任务：只生成一个文件\n"
            f"目标文件：{path}\n"
            f"该文件职责：{purpose or '（见上方需求）'}\n"
            f"本项目文件清单：{', '.join(plan_paths)}\n"
            f"已生成文件：{', '.join(generated_paths) or '（无）'}\n"
            "要求：\n"
            "1. 只输出目标文件，不要输出其它文件；\n"
            "2. 必须输出完整实现，不得省略函数体或使用省略号；\n"
            f"3. 该文件控制在 {self.file_by_file_max_lines} 行以内，"
            "只实现本文件职责范围内的功能；\n"
            "4. 若本文件是 .c 且存在同名头文件，函数签名必须与头文件声明"
            "完全一致，不得新增或改动声明；\n"
            "5. 若本文件实现了切片中的需求，在每个实现该需求的函数上方"
            "单独一行写 `// @req <需求ID>`（ID 取自需求标题，多条用逗号"
            "分隔，例如 `// @req SCM-POS-001`）；可追溯性是硬要求，"
            "缺少注解会被判为需求未覆盖；\n"
            "6. 严格使用以下格式（路径必须完全一致）：\n"
            f"{contract_block}"
            f"### FILE: {path}\n```c\n<完整代码>\n```\n"
        )
        try:
            out = self._call_llm(session, system_prompt, prompt)
        except Exception as e:
            log.warning("Codegen file-by-file: LLM failed for '%s': %s", path, e)
            return None
        one = self._pick_target_file(parse_generated_files(out), path)
        if one is None:
            # 2026-01-01：模型有时只回说明性文字、不带 ```c 代码块，文件就
            # 静默缺失（实测 07-saf 的 ScmAntiPinch.c 因此没落盘，最后由
            # 链接级缺口才暴露）。先按"格式错误"重试一次，而不是直接放弃。
            log.warning(
                "Codegen file-by-file: no parseable code for '%s' — retrying", path
            )
            retry_prompt = prompt + (
                "\n\n[格式修正] 上一次输出里没有可解析的代码块。请只输出：\n"
                f"### FILE: {path}\n```c\n<完整代码>\n```\n"
                "不要解释、不要省略、不要输出其它文件。\n"
            )
            try:
                out = self._call_llm(session, system_prompt, retry_prompt)
            except Exception as e:
                log.warning(
                    "Codegen file-by-file: LLM retry failed for '%s': %s", path, e
                )
                return None
            one = self._pick_target_file(parse_generated_files(out), path)
            if one is None:
                log.warning(
                    "Codegen file-by-file: '%s' still unparseable after retry", path
                )
                return None

        # 权威信号优先（2026-12-31）：服务端 finish_reason=length 说明输出
        # 撞到 max_tokens，即使花括号刚好平衡也一定少了内容 → 必须重试。
        truncated = (
            self.last_finish_reason == "length"
            or bool(self._detect_truncated_files([one]))
        )
        lines = one.content.count("\n") + 1
        too_long = lines > self.file_by_file_max_lines
        if not truncated:
            if too_long:
                # 2026-12-30: 完整但超行数上限时保留，不再整文件重生成。
                # 行数上限只是拆分指导；实测"压缩重试"会把本来完整的实现
                # 压成半截（再次截断）或丢功能，白花一次调用且更容易失败。
                log.warning(
                    "Codegen file-by-file: '%s' 完整但 %d 行，超过建议上限 "
                    "%d 行，保留（未截断不重生成）",
                    path, lines, self.file_by_file_max_lines,
                )
            return one

        log.warning(
            "Codegen file-by-file: '%s' truncated (%d lines, %d chars) — "
            "retrying with tighter budget",
            path,
            lines,
            len(one.content),
        )
        retry_prompt = prompt + (
            "\n\n## 修正要求（上一次输出不可用）\n"
            "上一次输出在文件末尾被截断。"
            f"请重新生成，把该文件压缩到 {self.file_by_file_max_lines} 行以内：\n"
            "- 只保留满足需求必需的逻辑，删除重复校验与冗长注释；\n"
            "- 每个函数必须有完整函数体，禁止省略号、TODO 或占位实现；\n"
            "- 仍使用 ### FILE: 代码块格式，路径保持一致。\n"
        )
        try:
            out2 = self._call_llm(session, system_prompt, retry_prompt)
        except Exception as e:
            log.warning(
                "Codegen file-by-file: retry failed for '%s': %s — keeping "
                "first attempt",
                path,
                e,
            )
            return one
        two = self._pick_target_file(parse_generated_files(out2), path)
        if two is None:
            return one
        if self.last_finish_reason == "length" or self._detect_truncated_files([two]):
            log.warning(
                "Codegen file-by-file: '%s' still truncated after retry "
                "(finish_reason=%s)", path, self.last_finish_reason or "?",
            )
        return two

    @staticmethod
    def _ensure_headers_first(
        plan: list[tuple[str, str]]
    ) -> list[tuple[str, str]]:
        """Guarantee a sibling header exists for every .c and is generated first.

        逐文件生成时若清单只给了 .c 没给 .h，.c 会 ``#include`` 一个并不存在
        的头（实测 ``fatal error: scm_can_command.h: No such file``）。这里
        确定性补齐同名 .h，并把所有 .h 排到 .c 之前——头文件即冻结契约。
        """
        seen: set[str] = set()
        unique: list[tuple[str, str]] = []
        for path, purpose in plan:
            if path in seen:
                continue
            seen.add(path)
            unique.append((path, purpose))

        by_path = {p: d for p, d in unique}
        ordered: list[tuple[str, str]] = [(p, d) for p, d in unique
                                          if p.endswith(".h")]
        for path, purpose in unique:
            if not path.endswith(".c"):
                continue
            header = path[:-2] + ".h"
            if header not in by_path:
                ordered.append((header, f"{purpose or path} 的接口声明"))
                by_path[header] = ""
            ordered.append((path, purpose))
        for path, purpose in unique:
            if not path.endswith((".c", ".h")):
                ordered.append((path, purpose))
        return ordered

    # ── 最小改动修复（2026-12-29）─────────────────────────────────────
    # repair 轮若整轮重生成，LLM 会把没报错的文件也重写（实测 6 个文件
    # 反复漂移、越修越坏）。这里从验证错误里解析出**报错文件**，只对这些
    # 文件逐个修复，其余文件在磁盘上保持冻结。
    _ERROR_PATH_RE = re.compile(
        r"([A-Za-z0-9_./\\-]+\.(?:c|h))(?::\d+)?"
    )

    def _repair_targets(self, errors: str, out_dir: Path, limit: int = 5) -> list[str]:
        """Return out-dir-relative paths mentioned in verification errors."""
        if not errors or not out_dir.exists():
            return []
        all_files = sorted(
            p.relative_to(out_dir).as_posix()
            for p in out_dir.rglob("*")
            if p.suffix in (".c", ".h")
        )
        targets: list[str] = []
        for match in self._ERROR_PATH_RE.finditer(errors):
            raw = match.group(1).replace("\\", "/").lstrip("./")
            hit = next((rel for rel in all_files if rel.endswith(raw)), None)
            if hit and hit not in targets:
                targets.append(hit)
            if len(targets) >= limit:
                break

        # 同模块头文件一并纳入（2026-12-29）：错误常说 "unknown type name X"，
        # 根因是 .h 缺类型定义，只改 .c 只能绕开、修不好。先修 .h 再修 .c。
        expanded: list[str] = []
        for rel in targets:
            if rel.endswith(".c"):
                header = rel[:-2] + ".h"
                if header in all_files and header not in expanded:
                    expanded.append(header)
        for rel in targets:
            if rel not in expanded:
                expanded.append(rel)
        return expanded[:limit]

    def _repair_files(
        self,
        session: PipelineSession,
        system_prompt: str,
        user_prompt: str,
        repair_context: str,
        targets: list[str],
        out_dir: Path,
    ) -> list[GeneratedFile]:
        """Repair only the files named in the verification errors."""
        repaired: list[GeneratedFile] = []
        for rel in targets:
            path = out_dir / rel
            try:
                current = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            # 最小修复也必须看到同名头文件契约，否则 LLM 会把 .c 写成与
            # .h 声明不同的签名（实测 conflicting types for 'X_Enter'）。
            header_contract = ""
            if rel.endswith(".c"):
                sibling = out_dir / (rel[:-2] + ".h")
                if sibling.exists():
                    header_contract = sibling.read_text(
                        encoding="utf-8", errors="ignore"
                    )
            contract_block = ""
            if header_contract.strip():
                contract_block = (
                    "\n## 头文件契约（冻结，禁止改动签名）\n"
                    f"```c\n{header_contract.strip()}\n```\n"
                    "实现必须与头文件声明逐字一致；若头文件本身有误，"
                    "不要改实现去迁就，改为在实现中不要重复声明该函数。\n"
                )
            prompt = (
                f"{self._truncate_context(user_prompt, focus=rel)}\n\n"
                f"{repair_context}\n\n"
                "## 本次任务：只修复这一个文件\n"
                f"文件：{rel}\n"
                "当前内容（完整）：\n"
                f"```c\n{current}\n```\n"
                f"{contract_block}\n"
                "要求：\n"
                "1. 只做能消除上述验证错误的最小改动，禁止重写无关函数；\n"
                "2. 保留文件里已有的全部接口、宏与 include，签名不得改动；\n"
                "3. 与头文件声明保持一致（参数、返回类型、FUNC 宏）；\n"
                "4. 输出**完整文件**，不要只给 diff，不要省略号/TODO；\n"
                "5. 保留文件中已有的 `// @req <需求ID>` 注解；缺失则按上方"
                "需求标题补齐（每个实现需求的函数上方一行），不得移除既有"
                "注解；\n"
                "6. 严格使用以下格式：\n"
                f"### FILE: {rel}\n```c\n<完整文件>\n```\n"
            )
            output = self._call_llm(session, system_prompt, prompt, "")
            parsed = parse_generated_files(output)
            if not parsed:
                log.warning("Minimal repair: 文件 %s 未返回可解析内容", rel)
                continue
            one = parsed[0]
            repaired.append(
                GeneratedFile(path=rel, content=getattr(one, "content", str(one)))
            )
        return repaired

    @staticmethod
    def _header_contract_for(path: str, results: list[GeneratedFile]) -> str:
        """Return the already-generated sibling header content for a .c file."""
        if not path.endswith(".c"):
            return ""
        wanted = (path[:-2] + ".h").lstrip("./")
        for generated in results:
            if generated.path.lstrip("./").endswith(wanted):
                return generated.content
        return ""

    def _generate_file_by_file(
        self,
        session: PipelineSession,
        system_prompt: str,
        user_prompt: str,
    ) -> list[GeneratedFile]:
        """Plan a file list, then generate each file in its own LLM call."""
        plan = self._plan_generation_files(session, system_prompt, user_prompt)
        if not plan:
            return []
        plan = self._ensure_headers_first(plan)
        if self.frozen_paths or self.scope_dirs:
            # 冻结头不参与生成（也不能被"补同名 .h"补出来），否则模型会把它
            # 重写成自包含/错误原型，再被冻结恢复覆盖 → 每轮都在打架。
            before = len(plan)
            plan = [
                (p, d) for p, d in plan
                if self._norm_path(p) not in self.frozen_paths
                and self._in_scope(p)
            ]
            if len(plan) != before:
                log.info(
                    "Codegen file-by-file: 跳过 %d 个冻结/越界文件（契约已生成"
                    "或不属于本切片）", before - len(plan),
                )
        # 2026-12-30: 不再按文件数静默截断清单。旧逻辑 `plan[:max_files]`
        # 配合"头文件全部前置"的排序会把成对文件剪散（只留下实现的一半），
        # 语法检查仍然全绿 → 切片可能被误记成 verified。
        # 单文件本来就是独立一次 LLM 调用，全量生成不会放大单次输出体积；
        # 超出上限只在日志里暴露，由上层判断是否需要把切片再拆小。
        units = [p for p, _ in plan if p.endswith(".c")]
        overflow = len(units) - self.file_by_file_max_files
        if overflow > 0:
            log.warning(
                "Codegen file-by-file: 清单含 %d 个 .c，超过单次上限 %d —— "
                "仍全量生成（不丢弃），超出 %d 个实现单元，建议把切片拆小",
                len(units), self.file_by_file_max_files, overflow,
            )
        plan_paths = [p for p, _ in plan]
        results: list[GeneratedFile] = []
        for path, purpose in plan:
            one = self._generate_single_file(
                session,
                system_prompt,
                user_prompt,
                path=path,
                purpose=purpose,
                plan_paths=plan_paths,
                generated_paths=[f.path for f in results],
                header_contract=self._header_contract_for(path, results),
            )
            if one is None:
                continue
            results.append(one)
            self._emit("file_generated", path=one.path, index=len(results))
        return results

    def _in_scope(self, path: str) -> bool:
        """路径是否落在本切片允许的模块目录内（未设置范围时一律允许）。

        不能用 ``_norm_path``：它把不含 src/tests/include 的路径压成 basename
        （``ScmPlatform/ScmPlatform.c`` → ``ScmPlatform.c``），模块名就丢了，
        本切片自己的文件会被误判成越界。
        """
        if not self.scope_dirs:
            return True
        p = Path(str(path).replace("\\", "/"))
        if p.is_absolute():
            try:
                base = (self.output_dir or Path.cwd()).resolve()
                p = p.resolve().relative_to(base)
            except (ValueError, OSError):
                return True
        parts = p.parts
        if len(parts) < 2:  # 单层文件名判不出归属，放行
            return True
        return parts[0] in self.scope_dirs

    def _call_llm(
        self,
        session: PipelineSession,
        system_prompt: str,
        user_prompt: str,
        repair_context: str = "",
    ) -> str:
        client = self.llm_client or getattr(session, "llm_client", None)
        if client is None:
            from yuleosh.pipeline.run import chat_completion

            client = chat_completion
        prompt = user_prompt + repair_context
        # Skill injection: the codegen path bypasses pipeline `_call_llm`,
        # so step-aware bundled skills must be spliced here explicitly.
        if not getattr(session, "mock_mode", False):
            try:
                from yuleosh.pipeline.knowledge_injection import assemble_skill_context
                from yuleosh.pipeline.step_context import get_step_key

                step_key = (get_step_key()
                            or getattr(session, "pipeline_knowledge_step_key", "")
                            or "development")
                skills = assemble_skill_context(
                    step_key=step_key,
                    prompt=prompt,
                    project_dir=getattr(session, "project_dir", None),
                )
                if skills:
                    system_prompt = f"{skills}\n\n{system_prompt}"
            except Exception as e:  # noqa: BLE001 — never block codegen
                log.warning("Codegen skill injection failed (non-fatal): %s", e)
        # Codegen prompts carry the full spec + PRD + architecture + seed
        # sources and generate up to max_tokens (default 16000) — DeepSeek
        # regularly exceeds the 60s chat_completion default on long outputs.
        # 120s baseline, overridable via YULEOSH_CODEGEN_LLM_TIMEOUT.
        timeout_s = int(os.environ.get("YULEOSH_CODEGEN_LLM_TIMEOUT", "120"))
        try:
            response = client(
                system_prompt, prompt, max_tokens=self.max_tokens, timeout=timeout_s
            )
        except Exception as e:  # LLM transport failure is fatal
            raise PipelineStepError(f"Codegen LLM call failed: {e}") from e
        if isinstance(response, dict):
            # 记录权威结束原因：单文件生成用它判"是否被 max_tokens 截断"，
            # 不必只依赖花括号平衡这类启发式。
            self.last_finish_reason = str(
                response.get("finish_reason") or ""
            ).strip().lower()
            return str(response.get("content", ""))
        self.last_finish_reason = ""
        return str(response)

    def write_files(
        self,
        files: list[GeneratedFile],
        out_dir: Path,
        enforce_requirements: bool = True,
    ) -> list[Path]:
        """Write generated files under ``out_dir`` (path-traversal safe).

        Traceability hard rule: a source file that implements controlled
        requirements must carry an ``@req`` annotation (declared or annotated).
        Requirement-related files with out-of-scope annotations abort the write
        (nothing is written). Auxiliary/scaffolding code without any requirement
        association is allowed to be written unannotated.
        """
        prepared: list[tuple[Path, str]] = []
        violations: list[str] = []

        for f in files:
            rel = _safe_relative_path(f.path)
            target = (out_dir / rel).resolve()
            if not str(target).startswith(str(out_dir.resolve())):
                log.warning("Blocked path escaping output dir: %s", f.path)
                continue

            content = f.content
            is_source = target.suffix.lower() in _SOURCE_SUFFIXES
            if enforce_requirements and is_source:
                declared = [r.upper() for r in (f.requirements or [])]
                annotated = extract_requirement_ids(content)
                # 只有与需求相关的文件才强制追溯：LLM 声明了 requirements，
                # 或正文已写 @req。辅助/脚手架代码可以没有需求关联。
                req_ids = annotated or declared
                if req_ids:
                    if self.requirement_ids:
                        unknown = [r for r in req_ids if r not in self.requirement_ids]
                        if unknown:
                            violations.append(
                                f"{rel}: @req 引用了受控需求目录中不存在的需求 "
                                f"{', '.join(unknown)}"
                            )
                            continue
                    content = inject_requirement_annotations(content, rel, declared)

            prepared.append((target, content))

        if violations:
            raise CodegenTraceabilityError(
                "可追溯性硬规则校验失败（未写入任何文件）：" + "；".join(violations)
            )

        written: list[Path] = []
        for target, content in prepared:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            written.append(target)
            log.debug("Wrote generated file %s (%d bytes)", target, len(content))
        return written

    # ---- 确定性 void 抑制同步 (2026-08-20, G-17) ----------------------

    # G-17 根因 (r21f/r22 反复): LLM 重写 .c 文件时会丢掉 seed 基线里
    # ``(void)param;`` 未用参数抑制 (window_modes.c 丢 (void)lastCheckTimeMs;),
    # 项目真实 -Werror -Wunused-parameter 构建失败, 且 4 轮 LLM repair 都
    # 修不好 (worsening → 回退 seed 基线)。该转换是机械的 — 由引擎直接做,
    # 不依赖 LLM: 每轮 write 后把 seed 基线的 (void)param; 抑制同步进生成文件。
    _VOID_CAST_RE = re.compile(r"\(void\)\s*(\w+)\s*;")
    # 函数定义: 返回类型必须以单词字符开头 (禁止全空白类型 → 否则
    # `if (`/`for (` 控制流被误判为函数定义, 见 test_static_function_and_nested_block)。
    # re.MULTILINE: finditer 需要 ^ 匹配每行行首。
    _FUNC_DEF_RE = re.compile(
        r"^\s*(?:static\s+)?(?:\w[\w\s\*]*?)\s+(\w+)\s*\(",
        re.MULTILINE,
    )

    def _iter_void_suppressions(
        self, seed_content: str
    ) -> list[tuple[str, str]]:
        """Extract ``(param, enclosing_function)`` from a seed .c file.

        Scans each ``(void)X;`` statement and walks backwards to the nearest
        function-definition line to attribute it to a function.
        """
        out: list[tuple[str, str]] = []
        lines = seed_content.splitlines()
        for idx, line in enumerate(lines):
            m = self._VOID_CAST_RE.search(line)
            if not m:
                continue
            param = m.group(1)
            fn_name: str | None = None
            for back in range(idx - 1, -1, -1):
                fm = self._FUNC_DEF_RE.match(lines[back])
                if fm:
                    fn_name = fm.group(1)
                    break
            if fn_name:
                out.append((param, fn_name))
        return out

    @staticmethod
    def _signature_region(content: str, fn_start: int) -> str:
        """Return the parameter-list text of the function starting at
        ``fn_start`` (the opening paren .. matching close paren)."""
        i = content.find("(", fn_start)
        if i == -1:
            return ""
        depth = 0
        j = i
        while j < len(content):
            c = content[j]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        return content[i:j]

    def _sync_void_suppressions(
        self, out_dir: Path, written: list[Path]
    ) -> int:
        """Deterministic G-17 guard: carry ``(void)param;`` suppressions over.

        For each written .c file that has a seed-baseline counterpart:
          - take every ``(void)X;`` statement from the seed file and its
            enclosing function name;
          - if the generated file defines the same function AND declares the
            same parameter X but lacks the suppression anywhere, insert
            ``(void)X;`` right after the function's opening brace.

        Applied after every write (initial + each repair round), so this
        known compile error never reaches the repair LLM.
        """
        applied = 0
        for target in written:
            if target.suffix.lower() != ".c":
                continue
            rel = target.relative_to(out_dir).as_posix()
            seed_content = self._seed_baseline.get(rel)
            if not seed_content:
                continue
            gen_content = target.read_text(encoding="utf-8", errors="replace")
            original = gen_content
            for param, fn_name in self._iter_void_suppressions(seed_content):
                marker = f"(void){param};"
                if marker in gen_content:
                    continue
                # 只在同名函数且参数列表含 X 时插入 — 避免误伤其它函数
                fn_found = False
                for fm in self._FUNC_DEF_RE.finditer(gen_content):
                    if fm.group(1) != fn_name:
                        continue
                    fn_found = True
                    sig = self._signature_region(gen_content, fm.start())
                    if not re.search(r"\b" + re.escape(param) + r"\b", sig):
                        continue
                    gen_content = self._insert_void_suppression(
                        gen_content, fm.start(), param
                    )
                    applied += 1
                    log.info(
                        "Codegen void-suppression sync: inserted (void)%s; "
                        "in %s (%s)", param, rel, fn_name,
                    )
                    break
                if not fn_found:
                    log.debug(
                        "Codegen void-suppression sync: function %s missing "
                        "in generated %s (seed_contract will flag if public)",
                        fn_name, rel,
                    )
            if gen_content != original:
                target.write_text(gen_content, encoding="utf-8")
        return applied

    @staticmethod
    def _insert_void_suppression(
        content: str, fn_start: int, param: str
    ) -> str:
        """Insert ``(void)param;`` after the function body's opening brace."""
        sig = content[fn_start:]
        # 参数列表内无花括号 (嵌入式 C 契约, 不支持函数指针参数), 第一个
        # '{' 即函数体起始。
        brace = sig.find("{")
        if brace == -1:
            return content
        brace_abs = fn_start + brace
        line_start = content.rfind("\n", 0, brace_abs) + 1
        indent = content[line_start:brace_abs]
        insertion = (
            f"{indent}    (void){param};"
            "  /* deterministic sync from seed baseline (G-17) */\n"
        )
        return (
            content[: brace_abs + 1]
            + "\n"
            + insertion
            + content[brace_abs + 1:]
        )

    # ---- Seed 增量 (方案 C, 2026-08-12) --------------------------------

    def _sync_seed(self, seed_dir: Path, out_dir: Path) -> list[Path]:
        """Copy the project's existing src code into the output dir.

        Only ``.c`` / ``.h`` files under ``<seed_dir>/src`` are copied
        (excluding build/cache dirs).  The output dir becomes the working
        tree the LLM incrementally modifies — unmodified files keep their
        baseline content.
        """
        from yuleosh.codegen.prompts import SEED_EXCLUDE_DIRS

        src_dir = seed_dir / "src"
        if not src_dir.is_dir():
            return []
        copied: list[Path] = []
        for p in sorted(src_dir.rglob("*")):
            if p.suffix.lower() not in (".c", ".h"):
                continue
            if any(part in SEED_EXCLUDE_DIRS for part in p.relative_to(src_dir).parts):
                continue
            rel = p.relative_to(seed_dir)
            target = (out_dir / rel).resolve()
            if not str(target).startswith(str(out_dir.resolve())):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(p.read_text(encoding="utf-8", errors="replace"),
                              encoding="utf-8")
            copied.append(target)
        return copied

    def _collect_code_files(self, out_dir: Path) -> list[Path]:
        """All ``.c`` / ``.h`` / ``.py`` files under the output dir.

        Excludes ``tests/`` (2026-08-14 headlamp dogfood): LLM 生成的测试
        引用 Unity 等测试框架头 (``#include "unity.h"``), verify_c 的 -I
        收集不含框架头 → 3 个 fatal error → codegen 假失败。测试由
        c-unit-test 步骤用项目真实构建 (ctest) 验证, 不属于 codegen
        verify 范围。
        """
        exts = {".c", ".h", ".py"}
        return [p for p in sorted(out_dir.rglob("*"))
                if p.is_file()
                and p.suffix.lower() in exts
                and "tests" not in p.relative_to(out_dir).parts]

    @staticmethod
    def _error_count(errors: str) -> int:
        """Count compiler error lines (``error:`` / ``Error``) in output.

        2026-08-16: behavior-failure output (``FAIL ...`` from ctest) is also
        counted — a behavior regression with 0 compile errors must NOT become
        a "new best state" (which would let the LLM keep building on its own
        broken edits instead of rolling back to the seed baseline).
        """
        if not errors:
            return 0
        errs = re.findall(r"(?m)^.*\berror\b.*$", errors)
        fails = re.findall(r"(?m)^.*\bFAIL\b.*$", errors)
        return len(errs) + len(fails)

    # ---- 框住 LLM + 头脑风暴 (2026-08-16) ---------------------------

    @staticmethod
    def _error_signature(errors: str) -> str:
        """归一化错误签名: 去行号/列号/数字差异, 保留错误类型与消息。

        用于判断"同一错误反复出现" — window-anti-pinch 实证 LLM 会
        连续 3+ 轮修同一个错误 (行号每次都变)。签名相同 → 自由修改
        无效 → 触发头脑风暴的 restore_baseline 策略。
        """
        if not errors:
            return ""
        sig_lines = []
        for line in errors.splitlines():
            # 去 gcc/ctest 行号列号 (file:LINE:COL:), 去临时路径前缀
            line = re.sub(r":\d+(:\d+)?", "", line)
            line = re.sub(r"(/[\w.\-]+)+/", "", line)
            line = re.sub(r"\d+", "#", line)
            line = re.sub(r"\s+", " ", line).strip()
            if not line:
                continue
            if line.startswith(("Test ", "Start testing", "End testing")):
                continue
            sig_lines.append(line[:120])
        return "\n".join(sig_lines[:30])

    @staticmethod
    def _extract_error_files(errors: str) -> set[str]:
        """从错误文本提取涉及的文件路径 (编译错误行 / FAIL 行 / include 链)。

        白名单的基础: LLM 只允许修改错误真正涉及的代码文件。
        """
        if not errors:
            return set()
        files: set[str] = set()
        # file:LINE:COL: error / file:LINE: FAIL / In file included from file:
        for m in re.finditer(
            r"(?m)(?<![\w./-])([\w./\-]+\.(?:c|h|cpp|hpp|py))(?::\d+)?",
            errors,
        ):
            files.add(m.group(1))
        # 行为失败文本可能只有测试名: "FAIL test.c:20: state == IDLE"
        # — 测试文件不算允许修改的 src, 但保留路径以供判断。
        return files

    @staticmethod
    def _norm_path(p: str) -> str:
        """路径归一化: 绝对路径 → 项目相对路径, 供白名单比较。

        Python 编译错误给绝对路径 (``/tmp/.../src/ok.py``), LLM 输出
        相对路径 (``src/ok.py``) — 精确字符串比较会误伤。统一取
        ``src/`` / ``tests/`` / ``include/`` 之后的相对部分。
        """
        for marker in ("src/", "tests/", "include/"):
            idx = p.find(marker)
            if idx >= 0:
                return p[idx:]
        return Path(p).name

    @staticmethod
    def _build_allowlist(
        errors: str,
        round_files: list[GeneratedFile],
        seed_contract: Optional[dict[str, set[str]]] = None,
    ) -> set[str]:
        """计算下一轮允许 LLM 修改的文件集合 (框住 LLM 的核心)。

        白名单 = 错误涉及文件 + seed_contract 文件 (既有公共函数,
        删除即回归 — 允许 LLM 恢复它们) + 本轮 LLM 输出文件 (它自己
        生成/修改过的文件, 修复编译错误时可能需连带修改配套文件 —
        如新 .c 依赖的头文件声明; 行为失败时 ctest FAIL 文本往往不
        含 src 路径, 错误来源正是本轮改动的文件)。

        白名单外的文件即使 LLM 输出了也会被引擎丢弃 — 不靠 prompt 自觉。
        新文件在第一轮 (无 allowlist) 可自由生成; 之后 LLM 想改某个
        文件必须先出现在错误指向或它自己的历史输出里。
        """
        allow = {CodegenEngine._norm_path(p)
                 for p in CodegenEngine._extract_error_files(errors)}
        if seed_contract:
            allow |= {CodegenEngine._norm_path(p) for p in seed_contract}
        allow |= {f.path for f in round_files}
        # 过滤掉测试文件路径 (行为失败文本提取的 test.c 之类)
        return {p for p in allow if not any(
            part == "tests" or part.endswith("_test") or part.startswith("test")
            for part in Path(p).parts)}

    def _filter_out_of_scope(
        self, files: list[GeneratedFile], allowlist: set[str],
    ) -> tuple[list[GeneratedFile], list[str]]:
        """把白名单外的生成文件剔除 — 硬过滤, 不写盘。"""
        kept: list[GeneratedFile] = []
        dropped: list[str] = []
        for f in files:
            if self._norm_path(f.path) in allowlist:
                kept.append(f)
            else:
                dropped.append(f.path)
        return kept, dropped

    @staticmethod
    def _brainstorm(failures: list[RoundFailure]) -> dict:
        """失败模式分析 — 3 次失败后决定下一轮策略 (确定性, 不调 LLM)。

        策略:
        - restore_baseline: 同一行为错误反复 (FAIL 占多数) → 恢复基线语义
        - minimal_fix: 同一编译错误反复 → 只允许最小修改, 禁止重写
        - stop_worsening: 错误数持续上升 → 回退 seed, 停止自由发挥
        - narrow_scope: 错误漂移/混合 → 收窄到错误文件
        """
        sigs = [f.error_signature for f in failures]
        counts = [f.err_count for f in failures]
        behavior_n = sum(1 for f in failures if f.is_behavior)
        same_error = len(set(sigs)) == 1 and bool(sigs[0])
        worsening = len(counts) >= 2 and counts[-1] > counts[0]
        if same_error and behavior_n >= max(1, len(failures) // 2):
            strategy = "restore_baseline"
            reason = "同一行为错误反复出现 (FAIL 占多数) — 自由修改无效, 恢复基线语义"
        elif same_error:
            strategy = "minimal_fix"
            reason = "同一编译错误反复出现 — 禁止重写文件, 只做最小修复"
        elif worsening:
            strategy = "stop_worsening"
            reason = "错误数持续上升 — 修改在制造新问题, 回退 seed 基线"
        else:
            strategy = "narrow_scope"
            reason = "错误漂移/混合 — 收窄修改范围到错误涉及文件"
        return {
            "rounds": len(failures),
            "same_error": same_error,
            "worsening": worsening,
            "behavior_count": behavior_n,
            "strategy": strategy,
            "reason": reason,
        }

    def _restore_seed_baseline(self, out_dir: Path) -> int:
        """头脑风暴触发时引擎强制恢复 seed 基线 (内存快照)。

        只恢复快照中存在的文件 (seed 原有的); LLM 本轮新增的文件保留
        (它们是新功能, 不一定是坏的)。返回恢复的文件数。
        """
        if not self._seed_baseline:
            return 0
        restored = 0
        for rel, content in self._seed_baseline.items():
            target = (out_dir / rel).resolve()
            if not str(target).startswith(str(out_dir.resolve())):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            restored += 1
        log.info("Restored %d files to seed baseline (brainstorm)", restored)
        return restored

    @staticmethod
    def _format_brainstorm_context(
        analysis: dict,
        errors: str,
        files: list[GeneratedFile],
        best_state: dict[str, str] | None = None,
        seed_baseline: Optional[dict[str, str]] = None,
    ) -> str:
        """3 次失败后的头脑风暴指令 — 替换普通 repair context。

        明确告诉 LLM: 你已连续失败 N 轮, 引擎分析了失败模式, 已强制
        恢复 seed 基线; 现在按指定策略做**最小修改**, 禁止自由发挥。
        2026-08-18 r21h: 追加 seed 基线代码块 — 策略提示说"恢复 seed 原样"
        但无具体代码时 LLM 仍会整体重写 (r21h window_modes.c (void) 抑制
        4 轮丢失), 必须贴出基线实现。
        """
        rounds = analysis.get("rounds", 0)
        strategy = analysis.get("strategy", "narrow_scope")
        reason = analysis.get("reason", "")
        strategy_hint = {
            "restore_baseline": (
                "你的修改反复引入同一行为回归。磁盘上的 seed 基线就是正确实现。\n"
                "要求: **恢复基线语义** — 不要重写、不要删 guard/启动序列/"
                "状态更新。对照 FAIL 行找到被你改坏的函数, 把实现恢复为 "
                "seed 原样, 只做必要的最小修复。"
            ),
            "minimal_fix": (
                "你已连续多轮无法修复同一编译错误。停止整体重写文件。\n"
                "要求: 逐条对照编译错误, **只修复报错的那几行**, 其余代码 "
                "保持磁盘现状 (引擎已恢复 seed 基线)。一次只输出 1-2 个文件。"
            ),
            "stop_worsening": (
                "你的修改让错误数持续增加。引擎已把文件恢复为 seed 基线。\n"
                "要求: **不要添加新逻辑**。如果无法确定修复方案, 直接重新 "
                "输出 seed 基线文件内容 (磁盘现状), 不要尝试新写法。"
            ),
            "narrow_scope": (
                "错误模式不稳定。引擎已恢复 seed 基线。\n"
                "要求: 只修改错误输出中明确提到的文件, 做最小改动。"
            ),
        }.get(strategy, "")
        listing = "\n".join(f"  - {f.path}" for f in files) or "  - (none)"
        return (
            f"\n\n## 🧠 头脑风暴 — 已连续 {rounds} 轮失败, 策略已切换\n"
            f"引擎分析了失败模式: {reason}\n\n"
            f"{strategy_hint}\n\n"
            f"上一轮输出文件:\n{listing}\n\n"
            "错误输出:\n```\n"
            f"{errors[:4000]}\n```\n\n"
            "**只允许修改与错误直接相关的文件。** 引擎会丢弃白名单外的文件。"
            f"{CodegenEngine._format_seed_hints(seed_baseline, files)}"
        )
    @staticmethod
    def _detect_truncated_files(files: list[GeneratedFile]) -> list[str]:
        """Detect files whose content looks truncated (LLM output cut off).

        2026-08-14 (headlamp dogfood #4): 大项目 (12+ C 文件) 一次输出超过
        max_tokens → 最后一个文件被截断 (如 ``if (resp_len`` 无闭合)。
        Repair 轮同样超限 → 永远修不好。检测特征:

        - ``.c`` / ``.h`` 顶层花括号不平衡 (``{`` != ``}``) — C 编译的
          "expected '}'" / "unexpected EOF" 根源。
        - 以不完整的行结束 (末行不是合法结尾, 且无尾随换行) — 保守特征。

        返回相对路径列表 (仅 C 系语言)。
        """
        truncated: list[str] = []
        for f in files:
            suffix = Path(f.path).suffix.lower()
            if suffix not in (".c", ".h", ".cpp", ".hpp"):
                continue
            content = f.content
            opens = content.count("{")
            closes = content.count("}")
            if opens > closes:
                truncated.append(f.path)
                continue
            # 末行截断启发: 无尾随换行 + 末行包含未闭合的括号/分号
            if not content.endswith("\n"):
                last_line = content.rsplit("\n", 1)[-1].strip()
                if last_line and not last_line.endswith(("}", ")", ";", "#endif", ",", "\"", "'", "*/")):
                    truncated.append(f.path)
        return sorted(set(truncated))

    def _check_seed_contract(self, out_dir: Path) -> str:
        """Check generated code preserves existing public functions (C, 2026-08-16).

        seed_contract: {rel_path: {func_name, ...}} — 现有 src/ 的公共函数
        (非 static, 从头文件声明收集)。生成代码删除既有公共函数 → 判定
        回归 (LLM 全量重写时常整块删除修复逻辑, 编译却通过)。

        Returns error text ("" when ok).
        """
        if not self.seed_contract:
            return ""
        missing_blocks: list[str] = []
        for rel, funcs in sorted(self.seed_contract.items()):
            gen_file = out_dir / rel
            if not gen_file.exists():
                # 整个文件被删 — 由 deploy API 契约闸兜底, 这里只记缺失
                missing_blocks.append(f"  - {rel}: 整个文件缺失")
                continue
            content = gen_file.read_text(encoding="utf-8", errors="replace")
            missing = [f for f in sorted(funcs) if f not in content]
            if missing:
                missing_blocks.append(
                    f"  - {rel}: 缺失公共函数 {', '.join(missing)}"
                )
        if not missing_blocks:
            return ""
        return (
            "## ⚠️ seed 契约破坏 — 生成代码删除了既有公共函数 (2026-08-16)\n"
            "以下函数在现有 src/ 中声明并被测试/harness 依赖, 生成代码不得删除:\n"
            + "\n".join(missing_blocks)
            + "\n请恢复这些函数的完整实现 (可修改内部逻辑, 但签名必须保留)。\n"
        )

    def _check_structural_features(self, out_dir: Path, prior_errors: str = "") -> str:
        """Check generated code preserves project-configured structural features.

        structural_features: {rel_path_glob: [feature_substring, ...]} — 项目
        配置的关键功能路径特征 (如 `window_modes_check_pinch` 调用、反转状态
        入口、G-04 四步序列)。LLM 全量重写时编译通过但删除核心路径是静默
        回归; 行为验证可能因环境 (ARM 链接/缺板卡) 无法执行, 此检查在
        链接之前用纯文本特征拦截, 给 LLM 明确修复指令。

        Returns error text (prior_errors + 新发现的缺失特征), "" when ok.
        """
        if not self.structural_features:
            return prior_errors
        missing_blocks: list[str] = []
        for pattern, features in sorted(self.structural_features.items()):
            if not features:
                continue
            matched = list(out_dir.glob(pattern))
            if not matched:
                missing_blocks.append(
                    f"  - {pattern}: 无匹配文件 (生成代码可能删除了整个文件)"
                )
                continue
            for f in matched:
                if not f.is_file():
                    continue
                try:
                    content = f.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                missing = [feat for feat in features if feat not in content]
                if missing:
                    missing_blocks.append(
                        f"  - {f.relative_to(out_dir)}: 缺失结构特征 "
                        f"{', '.join(missing)}"
                    )
        if not missing_blocks:
            return prior_errors
        new_errors = (
            "## ⚠️ 结构性 smoke 特征缺失 — 生成代码删除了关键功能路径 "
            "(2026-08-17)\n"
            "编译通过但以下文件缺少项目配置的核心功能特征 (防夹检测调用/反转"
            "状态入口/启动序列等)。即使能链接, 功能也静默丢失 — SHALL 恢复:\n"
            + "\n".join(missing_blocks)
            + "\n请恢复这些特征对应的完整功能路径 (可从 seed 基线参考实现)。\n"
        )
        return (prior_errors + "\n" + new_errors).strip() if prior_errors else new_errors

    def _check_forbidden_features(self, out_dir: Path, prior_errors: str = "") -> str:
        """Check generated code does NOT contain forbidden anti-patterns.

        forbidden_features: {rel_path_glob: [禁止出现的子串]} — 链接级/语义级
        反模式 (如 ARM freestanding 的 int64 除法 `(int64_t)` → __aeabi_ldivmod
        未定义)。行为验证能报链接错误, 但错误信息是链接器输出不指代码行,
        4 轮 repair 里 LLM 不理解为啥要改; 这里在链接前直接点名禁止子串,
        修复指令明确可执行。

        Returns error text (prior_errors + 新发现的禁止特征), "" when ok.
        """
        if not self.forbidden_features:
            return prior_errors
        bad_blocks: list[str] = []
        for pattern, forbidden in sorted(self.forbidden_features.items()):
            if not forbidden:
                continue
            matched = list(out_dir.glob(pattern))
            if not matched:
                continue
            for f in matched:
                if not f.is_file():
                    continue
                try:
                    content = f.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                # 2026-08-18 r21o (claude-review): 裸子串匹配会把注释里的
                # 禁止词也命中 — codegen 把 spec/PRD 的禁止措辞复述进注释
                # (如 window_position.c:255 "禁止改用 (int64_t)") 属正常行为,
                # 却导致行为验证被 SKIP → 掩盖生成产物真实语义漂移。
                # 只匹配代码部分 (剥离 /* */ 与 // 注释后再查)。
                code_only = _strip_c_comments(content)
                found = [feat for feat in forbidden if feat in code_only]
                if found:
                    bad_blocks.append(
                        f"  - {f.relative_to(out_dir)}: 禁止出现 "
                        f"{', '.join(found)} (注释内出现不计)"
                    )
        if not bad_blocks:
            return prior_errors
        # 2026-08-18 r21g 复盘: "参考 seed 基线实现" 无具体代码时 LLM 无从
        # 下手 — r21g 4 轮 repair 全部重写回 (int64_t)。有 seed 快照时把
        # 违规文件的基线版本贴进 repair 消息, 让修复有具体模板可抄。
        seed_hints: list[str] = []
        for pattern in sorted(self.forbidden_features):
            for f in sorted(out_dir.glob(pattern)):
                if not f.is_file():
                    continue
                rel = str(f.relative_to(out_dir))
                seed_content = self._seed_baseline.get(rel)
                if seed_content:
                    truncated = len(seed_content) > 6000
                    seed_hints.append(
                        f"\n### {rel} — seed 基线实现 (SHALL 以此为基础做"
                        f"最小修改, 禁止重写回反模式):\n```c\n"
                        f"{seed_content[:6000]}"
                        f"{'... (truncated)' if truncated else ''}\n```\n"
                    )
        new_errors = (
            "## ⚠️ 禁止特征出现 — 生成代码引入了链接级/语义级反模式 "
            "(2026-08-17)\n"
            "以下文件包含项目配置的禁止子串 (如 ARM freestanding 的 int64 "
            "除法会导致 __aeabi_ldivmod 链接失败)。SHALL 移除:\n"
            + "\n".join(bad_blocks)
            + "\n请改用 32 位运算或乘后比较。\n"
            + (("\n".join(seed_hints)) if seed_hints
               else "\n(无 seed 基线快照 — 请以项目 src/ 对应文件为参考)\n")
        )
        return (prior_errors + "\n" + new_errors).strip() if prior_errors else new_errors

    def _check_autosar_layout(self, out_dir: Path) -> str:
        """Validate the pipeline-owned AUTOSAR directory/dependency contract."""
        if not self.autosar_rules:
            return ""
        from yuleosh.codegen.autosar import validate_autosar_output
        return validate_autosar_output(out_dir, self.autosar_rules)

    def _check_platform_layout(self, out_dir: Path) -> str:
        """NC-11: 按平台元数据校验生成目录（越界产物 → repair 轮）。"""
        from yuleosh.project_meta import validate_platform_layout

        try:
            rels = [
                str(p.relative_to(out_dir)).replace("\\", "/")
                for p in out_dir.rglob("*")
                if p.is_file()
            ]
        except OSError:
            return ""
        return "\n".join(validate_platform_layout(rels, self.platform))

    def _final_verify(
        self,
        result: CodegenResult,
        session: PipelineSession,
        out_dir: Path,
        language_hint: Optional[str],
        build_cmd: Optional[list[str]],
        cflags: Optional[list[str]],
    ) -> None:
        """对最终磁盘产物重新执行完整验证链 (2026-08-18, r21j blocker 2/3)。

        循环结束时磁盘产物可能已被 best-state 回滚 / brainstorm seed 恢复
        覆盖 — 循环内记录的 verify 结果对应的是最后一次 verify 时刻的
        产物, 与最终磁盘状态失步。终验保证 report 描述的就是评审/部署
        会看到的精确产物:

        1. compile verify (同一 verifier + cflags, -Werror 编译门)
        2. compile ok → seed 契约 + 结构性 smoke + 禁止特征检查
        3. compile + 契约 ok → behavior verify (真实测试套件临时部署)
        4. 全过 → status 惊喜晋级 verified; 任一失败 → status=failed 且
           last_errors 为最终产物全量失败文本 (不截断)。

        注意: 终验的行为验证会再次临时部署/回滚 src/, 与循环内行为验证
        互不影响 (每次都是独立备份/恢复)。
        """
        verify_files = self._collect_code_files(out_dir)
        if self.verifier is compilers.compile_verify:
            verify = self.verifier(
                verify_files, language=language_hint, build_cmd=build_cmd,
                project_root=getattr(session, "project_dir", None),
                cflags=cflags,
                platform=self.platform,
            )
        else:
            verify = self.verifier(
                verify_files, language=language_hint, build_cmd=build_cmd,
                cflags=cflags,
            )
        result.verify = verify
        if not verify.get("ok"):
            result.status = "failed"
            result.last_errors = (
                (verify.get("errors")
                 or f"final verification failed ({verify.get('command')})")
            )
            result.behavior_verify_result = (
                "SKIPPED (final product fails -Werror compile — behavior run "
                "would be invalid)"
            )
            return

        # 编译通过 → 契约链检查
        extra = self._check_seed_contract(out_dir)
        autosar_errors = self._check_autosar_layout(out_dir)
        if autosar_errors:
            extra = (extra + "\n" if extra else "") + autosar_errors
        platform_errors = self._check_platform_layout(out_dir)
        if platform_errors:
            extra = (extra + "\n" if extra else "") + platform_errors
        extra = self._check_structural_features(out_dir, extra)
        extra = self._check_forbidden_features(out_dir, extra)
        if extra:
            result.status = "failed"
            result.last_errors = extra
            result.behavior_verify_result = (
                "SKIPPED (final product fails contract checks — behavior run "
                "would be invalid)"
            )
            return

        # 编译 + 契约全过 → 行为验证 (真实测试套件)
        if self.behavior_verify is not None:
            try:
                behavior_errors = self.behavior_verify(out_dir)
                result.behavior_verify_result = (
                    "PASS (临时部署验证: 生成代码暂替 src/ 跑真实测试套件, "
                    "验证后恢复原代码, 0 失败)"
                    if not behavior_errors
                    else f"FAIL ({behavior_errors})"
                )
                if behavior_errors:
                    result.status = "failed"
                    result.last_errors = behavior_errors
            except Exception as e:  # pragma: no cover - defensive
                log.warning("Codegen final behavior verify failed: %s", e)
                result.behavior_verify_result = f"ERROR ({e})"
        else:
            result.behavior_verify_result = (
                "SKIPPED (no behavior_verify configured)"
            )

        if result.status != "failed":
            result.status = "verified"
            result.last_errors = ""
            log.info(
                "Codegen FINAL VERIFY: final product passed all checks — "
                "promoted to verified"
            )

    def _snapshot_files(self, out_dir: Path) -> dict[str, str]:
        snap: dict[str, str] = {}
        for p in self._collect_code_files(out_dir):
            try:
                snap[str(p.relative_to(out_dir))] = p.read_text(encoding="utf-8")
            except OSError:
                continue
        return snap

    def _restore_files(self, out_dir: Path, snapshot: dict[str, str]) -> None:
        """Restore the output dir from a snapshot (rollback to best state)."""
        for rel, content in snapshot.items():
            target = (out_dir / rel).resolve()
            if not str(target).startswith(str(out_dir.resolve())):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        log.info("Restored %d files to best state", len(snapshot))

    @staticmethod
    def _format_seed_hints(
        seed_baseline: Optional[dict[str, str]],
        files: list[GeneratedFile],
        limit: int = 6000,
    ) -> str:
        """构建 repair 消息里的 seed 基线代码块 (2026-08-18 r21h)。

        r21h 复盘: compile-error repair 路径只给编译器输出, 不贴 seed 实现 —
        LLM 4 轮重写 window_modes.c 都丢了 (void)lastCheckTimeMs 抑制
        (G-17 -Werror 编译失败)。错误涉及文件的 seed 基线版本是修复模板,
        必须贴出来让 LLM 有具体代码可抄, 而不是空喊"参考 seed 基线"。
        """
        if not seed_baseline:
            return ""
        hints: list[str] = []
        for f in files:
            content = seed_baseline.get(f.path)
            if not content:
                continue
            truncated = len(content) > limit
            hints.append(
                f"\n### {f.path} — seed 基线实现 (SHALL 以此为基础做最小修改, "
                f"禁止整体重写):\n```c\n{content[:limit]}"
                f"{'... (truncated)' if truncated else ''}\n```\n"
            )
        if not hints:
            return ""
        return (
            "\n\n## 📄 seed 基线实现 (机器提供, 2026-08-18 r21h)\n"
            "以下是你上一轮修改文件的**原始基线版本** — 编译失败/功能丢失的"
            "修复应以它为准, 保留其正确模式 (如 (void) 抑制未用参数、guard "
            "条件、启动序列、防夹区门控):\n"
            + "\n".join(hints)
        )

    @staticmethod
    def _format_repair_context(
        errors: str,
        files: list[GeneratedFile],
        best_state: Optional[dict[str, str]] = None,
        truncated_files: Optional[list[str]] = None,
        seed_baseline: Optional[dict[str, str]] = None,
    ) -> str:
        """Build the compiler-feedback block appended to the next prompt.

        best_state (方案 C): 当前磁盘上错误数最少的版本的文件清单。
        提示模型只输出需要修复的文件 — 未修改文件保留磁盘现状,
        避免全量重发引入新错误。

        truncated_files (2026-08-14, headlamp dogfood #4): LLM 输出被
        max_tokens 截断的文件列表。这些文件必须**完整重发** (当前磁盘
        副本不完整), 但**只重发这些文件** — 避免全量输出再次截断。
        """
        listing = "\n".join(f"  - {f.path}" for f in files) or "  - (none)"
        disk_hint = ""
        if best_state:
            disk_listing = "\n".join(f"  - {rel}" for rel in sorted(best_state))
            disk_hint = (
                "\n\n当前磁盘上已有这些文件 (未修改的基线/上一轮最佳版本):\n"
                f"{disk_listing}\n"
                "**只重新输出你修改的文件** — 未修改的不要重发, 磁盘会保留。"
            )
        trunc_hint = ""
        if truncated_files:
            trunc_listing = "\n".join(f"  - {p}" for p in truncated_files)
            trunc_hint = (
                "\n\n## ✂️ 输出截断警告 — 以下文件被截断 (内容不完整):\n"
                f"{trunc_listing}\n"
                "这些文件必须**完整重新输出** (当前内容缺失/不完整)。\n"
                "**注意**: 一次只输出这些文件, 不要附带其它未修改文件 — "
                "否则会再次超过输出长度限制。"
            )
        # 2026-08-16: behavior-failure repair hint. 编译通过但行为测试失败
        # 时, 错误来自 ctest/行为预检 (FAIL 行) 而非编译器 — LLM 只看到
        # "编译错误" 提示会把好代码越改越坏。必须明确: 失败是**它自己引入
        # 的回归**, seed 基线 (磁盘当前版本) 是正确的, 只做最小修改恢复。
        behavior_hint = ""
        if ("FAIL" in errors) or ("行为" in errors):
            behavior_hint = (
                "\n\n## ⚠️ 行为测试失败 (不是编译错误!) — 你引入了回归\n"
                "编译通过了, 但真实测试套件跑出 FAIL。这些失败几乎都是你"
                "上一轮修改**删掉/改坏了既有正确实现**造成的。\n"
                "要求: **恢复基线实现** — 磁盘上当前版本就是正确的种子代码"
                "(未修改文件保留原样)。请对照 FAIL 行定位被你改坏的函数, "
                "把实现恢复为基线语义 (可做最小修复, 不要整体重写、不要删"
                "既有 guard/启动序列/状态更新)。"
            )
        return (
            "\n\n## 🔧 编译验证失败 — 请修复后重新输出文件\n"
            f"上一轮生成/修改的文件:\n{listing}\n\n"
            "编译错误输出:\n```\n"
            f"{errors[:4000]}\n```\n\n"
            "要求: 修复所有编译错误，重新输出**本次修复涉及的文件** "
            "(不要输出与修复无关的文件)。"
            f"{behavior_hint}"
            f"{disk_hint}"
            f"{CodegenEngine._format_seed_hints(seed_baseline, files)}"
            f"{trunc_hint}"
        )

    # ---- Report --------------------------------------------------------

    def _write_report(self, result: CodegenResult, session: PipelineSession) -> Path:
        """Write the codegen markdown report next to the generated files."""
        out_dir = Path(result.output_dir)
        report = build_codegen_report(result, session)
        path = out_dir / "codegen-report.md"
        path.write_text(report, encoding="utf-8")
        return path


def _strip_c_comments(src: str) -> str:
    """Strip C/C++ comments (/* */ and //) from source, preserving strings.

    2026-08-18 r21o (claude-review): forbidden_features 反模式检查必须只看
    代码不看注释 — codegen 常把 spec/PRD 的禁止措辞复述进注释 (如
    "禁止改用 (int64_t)"), 注释不是反模式本身。朴素 re.sub 会误删
    "http://" 之类字符串, 这里用状态机: 字符串字面量内不剥, 注释剥掉。
    """
    out: list[str] = []
    i = 0
    n = len(src)
    state = "code"  # code | line_comment | block_comment | string | char
    while i < n:
        c = src[i]
        if state == "code":
            if c == "/" and i + 1 < n and src[i + 1] == "/":
                state = "line_comment"
                i += 2
                continue
            if c == "/" and i + 1 < n and src[i + 1] == "*":
                state = "block_comment"
                i += 2
                continue
            if c == '"':
                state = "string"
                out.append(c)
                i += 1
                continue
            if c == "'":
                state = "char"
                out.append(c)
                i += 1
                continue
            out.append(c)
            i += 1
        elif state == "line_comment":
            if c == "\n":
                state = "code"
                out.append("\n")
            i += 1
        elif state == "block_comment":
            if c == "*" and i + 1 < n and src[i + 1] == "/":
                state = "code"
                i += 2
                continue
            i += 1
        elif state == "string":
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 2
                continue
            if c == '"':
                state = "code"
            i += 1
        elif state == "char":
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 2
                continue
            if c == "'":
                state = "code"
            i += 1
    return "".join(out)


def build_codegen_report(result: CodegenResult, session: PipelineSession) -> str:
    """Render the codegen report markdown (file list / verify / rounds)."""
    status_icon = {
        "verified": "✅", "generated": "⚠️", "failed": "❌",
        "no-files": "❌", "pending": "⏳",
    }.get(result.status, "❓")
    lines = [
        f"# Code Generation Report: {session.name}",
        "",
        f"> Source spec: {session.spec_path}",
        f"> Status: {status_icon} {result.status}",
        f"> Rounds: {result.rounds} (max retries: {result.max_retries})",
        f"> Started: {result.started_at}",
        f"> Finished: {result.finished_at or '—'}",
        "",
        "## Generated Files",
        "",
    ]
    if result.files:
        lines += [f"- `{f}`" for f in result.files]
    else:
        lines.append("_(no files generated)_")
    lines += ["", "## Verification", ""]
    verify = result.verify or {}
    if verify:
        ok = "✅ PASS" if verify.get("ok") else "❌ FAIL"
        # 2026-08-18 (r21j): status != verified 时 verify 是终验对最终
        # 磁盘产物的结果; verified 时是循环内通过轮的结果 (产物未再变)。
        final_note = (
            "" if result.status == "verified"
            else " *(最终产物终验 — 对应磁盘上实际产物, 非中间迭代)*"
        )
        lines += [
            f"- Result: {ok}{final_note}",
            f"- Language: {verify.get('language', 'unknown')}",
            f"- Command: `{verify.get('command', '')}`",
            f"- Return code: {verify.get('returncode', '?')}",
            "",
            "```",
            (verify.get("output") or "(no output)")[:2000],
            "```",
        ]
    else:
        lines.append("_(verification not run)_")

    # 行为验证结果 (2026-08-17, claude-review blocker 1): 编译通过后
    # behavior_verify 把生成代码部署到项目 → 跑真实测试套件 → 回滚。
    # 报告必须呈现它 — 否则评审只看到 -fsyntax-only 误判"护栏从未执行"。
    lines += ["", "## Behavior Verification (真实测试套件)", ""]
    if result.behavior_verify_result:
        lines.append(f"- Result: {result.behavior_verify_result}")
    else:
        lines.append("_(behavior verification not run)_")

    lines += ["", "## Repair Rounds", ""]
    if result.last_errors:
        lines += [
            f"- Attempts: {result.rounds}",
            f"- Last errors ({len(result.last_errors)} chars, 全量失败清单):",
            "",
            "```",
            result.last_errors[:8000],
            "```",
        ]
    else:
        lines.append(f"- Attempts: {result.rounds} — compiled clean.")
    if result.dropped_files:
        lines += [
            "",
            "## Out-of-Scope Files Dropped (白名单过滤)",
            "",
            "以下文件被引擎丢弃 (不属于错误涉及的修复范围):",
            "",
        ]
        lines += [f"- `{f}`" for f in sorted(result.dropped_files)]
    if result.brainstorm:
        b = result.brainstorm
        lines += [
            "",
            "## 🧠 头脑风暴触发 (3 次失败)",
            "",
            f"- Rounds failed: {b.get('rounds')}",
            f"- Same error repeated: {b.get('same_error')}",
            f"- Worsening: {b.get('worsening')}",
            f"- Behavior failures: {b.get('behavior_count')}",
            f"- Strategy: {b.get('strategy')}",
            f"- Reason: {b.get('reason')}",
        ]
    lines.append("")
    return "\n".join(lines)
