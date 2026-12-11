# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""v3/v4: 流水线收尾时把运行摘要写回项目记忆（默认关闭）。

开关：``YULEOSH_MEMORY_PIPELINE_WRITEBACK``（默认 off）。开启后：
  * completed → 写一条「多少步通过 + 产物」摘要；
  * failed    → 写一条「哪些步失败 + 首条错误」摘要（v4，供下一轮规避）；
  * 同一 run_id 幂等去重，重复收尾不产生第二条；
  * 每个项目 bank 的 run 摘要最多保留 ``_MAX_RUN_FACTS`` 条，超出归档最旧
    （archive 而非删除，可恢复），避免长期运行后稀释召回质量。

写回失败一律非致命，不影响流水线结论。
"""
from __future__ import annotations

import logging
import os

from yuleosh.memory.project_scope import project_id_from_dir, resolve_bank_ids

log = logging.getLogger("yuleosh.memory.writeback")

_ENV_ENABLED = "YULEOSH_MEMORY_PIPELINE_WRITEBACK"

# 每个项目 bank 保留的 run 摘要上限（按写入先后，归档最旧）。
_MAX_RUN_FACTS = 20

# 错误摘要截断长度：错误原文可能很长（堆栈），只留首条前 120 字符。
_ERR_SNIPPET = 120

# 产物 key 最多列出 8 个，超出聚合为「等 N 项」。全量罗列曾让单条摘要
# 长达 1600+ 字符，注入时被总预算截断（第一性原理验收 F1 发现）。
_MAX_ARTIFACT_KEYS = 8


def writeback_enabled() -> bool:
    """读 ``YULEOSH_MEMORY_PIPELINE_WRITEBACK``；默认关闭。"""
    raw = (os.environ.get(_ENV_ENABLED, "") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _completed_content(name: str, steps: list, artifacts: dict,
                       run_id: str) -> str:
    total = len(steps)
    done = sum(1 for s in steps if (s or {}).get("status") == "completed")
    keys = sorted(artifacts)
    if len(keys) > _MAX_ARTIFACT_KEYS:
        art_keys = ", ".join(keys[:_MAX_ARTIFACT_KEYS]) + f" 等 {len(keys)} 项"
    else:
        art_keys = ", ".join(keys) or "无"
    return (
        f"Pipeline「{name}」完成：{done}/{total} 步通过；"
        f"产物 {art_keys}（run {run_id}）"
    )


def _failed_content(name: str, steps: list, errors: list,
                    run_id: str) -> str:
    failed = [str((s or {}).get("step") or "?") for s in steps
              if (s or {}).get("status") == "failed"]
    step_txt = ", ".join(failed) or "未知步骤"
    content = (
        f"Pipeline「{name}」失败：{len(failed)}/{len(steps)} 步失败"
        f"（{step_txt}）"
    )
    first_err = str(errors[0])[:_ERR_SNIPPET] if errors else ""
    if first_err:
        content += f"；错误 {first_err}"
    return content + f"（run {run_id}）"


def _enforce_cap(ms, bank_id: str) -> None:
    """run 摘要超出上限时归档最旧的（按自增 id 近似写入顺序）。"""
    facts = ms.list_facts(bank_id=bank_id, category="pipeline-run", limit=500)
    facts.sort(key=lambda f: f.get("id") or 0, reverse=True)
    for old in facts[_MAX_RUN_FACTS:]:
        ms.archive_fact(old["id"])


def writeback_run_summary(session, store=None) -> dict | None:
    """把一次 pipeline 运行摘要写入 ``project:{pid}`` bank。

    开关关闭、状态不是 completed/failed、项目无 workspace 绑定、同一 run
    已写回过或任何异常时直接返回 ``None``。返回新建 fact 的 dict。
    """
    if not writeback_enabled():
        return None
    try:
        status = getattr(session, "status", "") or ""
        if status not in ("completed", "failed"):
            return None

        project_dir = getattr(session, "project_dir", "") or ""
        pid = project_id_from_dir(project_dir) if project_dir else ""
        if not pid:
            return None
        # 与记忆注入隔离同源：只有绑定了 workspace 的项目才写回。
        if resolve_bank_ids(pid, store=store) is None:
            return None

        steps = getattr(session, "steps", None) or []
        name = getattr(session, "name", "") or "pipeline"
        run_id = getattr(session, "run_id", "") or "-"
        bank = f"project:{pid}"

        from yuleosh.memory.store import MemoryStore

        ms = MemoryStore()
        # 幂等：同一 run 收尾被重复调用（重试/人工重放）时不再写第二条。
        marker = f"（run {run_id}）"
        existing = ms.list_facts(bank_id=bank, category="pipeline-run",
                                 limit=500)
        if any(marker in (f.get("content") or "") for f in existing):
            return None

        if status == "completed":
            content = _completed_content(
                name, steps, getattr(session, "artifacts", None) or {},
                run_id)
            tags = "pipeline,run-summary"
        else:
            content = _failed_content(
                name, steps, getattr(session, "errors", None) or [], run_id)
            tags = "pipeline,run-summary,failed"

        fact = ms.remember(
            content,
            entity=name,
            category="pipeline-run",
            tags=tags,
            trust=0.6,
            source="pipeline",
            bank_id=bank,
        )
        _enforce_cap(ms, bank)
        return fact
    except Exception as e:  # noqa: BLE001 — 写回失败不得影响流水线
        log.warning("Memory pipeline writeback failed (non-fatal): %s", e)
        return None
