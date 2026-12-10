# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""v3: 流水线收尾时把运行摘要写回项目记忆（默认关闭）。

开关：``YULEOSH_MEMORY_PIPELINE_WRITEBACK``（默认 off）。开启后，pipeline
成功收尾时向 ``project:{pid}`` bank 追加一条 run 摘要事实，供下一次同项目
运行召回；写回失败一律非致命，不影响流水线结论。
"""
from __future__ import annotations

import logging
import os

from yuleosh.memory.project_scope import project_id_from_dir, resolve_bank_ids

log = logging.getLogger("yuleosh.memory.writeback")

_ENV_ENABLED = "YULEOSH_MEMORY_PIPELINE_WRITEBACK"


def writeback_enabled() -> bool:
    """读 ``YULEOSH_MEMORY_PIPELINE_WRITEBACK``；默认关闭。"""
    raw = (os.environ.get(_ENV_ENABLED, "") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def writeback_run_summary(session, store=None) -> dict | None:
    """把一次 pipeline 运行摘要写入 ``project:{pid}`` bank。

    开关关闭、项目无 workspace 绑定或任何异常时直接返回 ``None``。
    返回新建 fact 的 dict（便于测试/调用方断言）。
    """
    if not writeback_enabled():
        return None
    try:
        project_dir = getattr(session, "project_dir", "") or ""
        pid = project_id_from_dir(project_dir) if project_dir else ""
        if not pid:
            return None
        # 与记忆注入隔离同源：只有绑定了 workspace 的项目才写回。
        if resolve_bank_ids(pid, store=store) is None:
            return None

        steps = getattr(session, "steps", None) or []
        total = len(steps)
        done = sum(
            1 for s in steps if (s or {}).get("status") == "completed")
        artifacts = getattr(session, "artifacts", None) or {}
        art_keys = ", ".join(sorted(artifacts)) or "无"
        name = getattr(session, "name", "") or "pipeline"
        run_id = getattr(session, "run_id", "") or "-"
        content = (
            f"Pipeline「{name}」完成：{done}/{total} 步通过；"
            f"产物 {art_keys}（run {run_id}）"
        )

        from yuleosh.memory.store import MemoryStore

        ms = MemoryStore()
        return ms.remember(
            content,
            entity=name,
            category="pipeline-run",
            tags="pipeline,run-summary",
            trust=0.6,
            source="pipeline",
            bank_id=f"project:{pid}",
        )
    except Exception as e:  # noqa: BLE001 — 写回失败不得影响流水线
        log.warning("Memory pipeline writeback failed (non-fatal): %s", e)
        return None
