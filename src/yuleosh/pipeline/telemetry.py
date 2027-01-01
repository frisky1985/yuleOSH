"""LLM 调用遥测（2027-01-02 Phase 5）。

为什么要单独一份 JSONL：``llm-provenance.json`` 是**审计证据**（提示词指纹、
策略、链式哈希），体积大且默认只在非 mock 记录；调参需要的是**可聚合的
小指标**——哪一步最贵、哪一步在反复重试、截断率多少、慢在哪。

落盘：

* ``<session_dir>/llm-telemetry.jsonl``  每次调用一行（追加，不重写）；
* ``<session_dir>/llm-telemetry-summary.json``  聚合视图，每次调用后重写,
  审计员不必跑脚本就能看到分布。

字段口径与调参动作的对应关系：

==========================  ==============================================
指标                        调参动作
==========================  ==============================================
``finish_reason=length``    ``YULEOSH_LLM_MAX_TOKENS_<STEP>`` 上调 / 改分阶段
``truncation_signals``      同上；表格未闭合说明模型收不了口
``calls_per_step > 1``      该步在重试：查章节规划或修复轮
``duration_ms`` 高           超时预算 ``YULEOSH_CODEGEN_LLM_TIMEOUT``
``prompt_chars`` 大          上下文注入过量（context_guard 参考式注入）
==========================  ==============================================

记录失败**不得**影响调用本身：所有写入都在 try/except 里吞掉并告警。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("pipeline.telemetry")

JSONL_NAME = "llm-telemetry.jsonl"
SUMMARY_NAME = "llm-telemetry-summary.json"
ENV_DISABLE = "YULEOSH_LLM_TELEMETRY"


def telemetry_enabled() -> bool:
    return os.environ.get(ENV_DISABLE, "1").strip() != "0"


def _target_dir(session) -> Path | None:
    raw = getattr(session, "session_dir", None)
    if not raw:
        return None
    return Path(raw)


def record_call(
    session,
    *,
    step: str,
    model: str = "",
    usage: dict | None = None,
    finish_reason: str = "",
    content: str = "",
    prompt_chars: int = 0,
    duration_ms: int = 0,
    status: str = "success",
    error: str = "",
) -> dict | None:
    """追加一行调用遥测并刷新聚合视图；不可用时静默返回 None。"""
    if not telemetry_enabled():
        return None
    target = _target_dir(session)
    if target is None:
        return None

    signals: list[str] = []
    if content:
        try:
            from yuleosh.pipeline.doc_truncation import detect_truncation

            signals = detect_truncation(content)
        except Exception:  # noqa: BLE001 — 遥测不得依赖检测器可用性
            signals = []

    record: dict[str, Any] = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "step": step or "",
        "model": model or "",
        "status": status,
        "finish_reason": finish_reason or "",
        "prompt_chars": int(prompt_chars or 0),
        "completion_chars": len(content or ""),
        "duration_ms": int(duration_ms or 0),
        "usage": {
            k: int((usage or {}).get(k, 0) or 0)
            for k in ("prompt_tokens", "completion_tokens", "total_tokens")
        },
        "truncation_signals": signals,
        "truncated": bool(signals) or (finish_reason or "").lower() == "length",
        "error": (error or "")[:300],
    }
    try:
        target.mkdir(parents=True, exist_ok=True)
        with (target / JSONL_NAME).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        summary = summarize(target / JSONL_NAME)
        (target / SUMMARY_NAME).write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:  # pragma: no cover - 防御性
        log.warning("LLM telemetry write failed (non-fatal): %s", exc)
        return None
    return record


def load_records(path: Path | str) -> list[dict]:
    """读取 JSONL；坏行跳过（遥测文件不是审计证据，不必 fail-closed）。"""
    rows: list[dict] = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return rows
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def summarize(path: Path | str) -> dict:
    """聚合指标：总量、按步分布、重试步、截断率、最慢调用。"""
    rows = load_records(path)
    steps: dict[str, dict] = {}
    for row in rows:
        step = str(row.get("step") or "-")
        bucket = steps.setdefault(
            step,
            {"calls": 0, "tokens": 0, "truncated": 0, "failed": 0,
             "duration_ms": 0, "max_prompt_chars": 0},
        )
        bucket["calls"] += 1
        bucket["tokens"] += int((row.get("usage") or {}).get("total_tokens", 0) or 0)
        bucket["duration_ms"] += int(row.get("duration_ms", 0) or 0)
        bucket["max_prompt_chars"] = max(
            bucket["max_prompt_chars"], int(row.get("prompt_chars", 0) or 0)
        )
        if row.get("truncated"):
            bucket["truncated"] += 1
        if row.get("status") != "success":
            bucket["failed"] += 1

    total_calls = len(rows)
    truncated = sum(1 for row in rows if row.get("truncated"))
    slowest = max(rows, key=lambda r: int(r.get("duration_ms", 0) or 0), default=None)
    return {
        "calls": total_calls,
        "total_tokens": sum(
            int((row.get("usage") or {}).get("total_tokens", 0) or 0) for row in rows
        ),
        "truncated_calls": truncated,
        "truncation_rate": round(truncated / total_calls, 3) if total_calls else 0.0,
        "failed_calls": sum(1 for row in rows if row.get("status") != "success"),
        "retry_steps": sorted(
            step for step, bucket in steps.items() if bucket["calls"] > 1
        ),
        "steps": steps,
        "slowest": (
            {
                "step": slowest.get("step"),
                "duration_ms": slowest.get("duration_ms"),
                "completion_chars": slowest.get("completion_chars"),
            }
            if slowest
            else None
        ),
    }
