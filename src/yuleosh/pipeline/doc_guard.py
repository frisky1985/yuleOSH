"""受控文档的覆盖保护（2027-01-02）。

dogfood 事故：在本仓库根跑流水线，SYS.1 按 spec 派生出 1 条系统需求，直接
覆盖了仓库里 34 条的 ``docs/system-requirements.md``，并被自动提交。问题不
在"生成器算错了"，而在**没人拦下这次降级**：一份更穷的产物替换了更富的基线，
追溯、门禁、审计全部跟着失真。

为什么不是"默认写到会话目录、加 --write-docs 才落 docs/"：下游步骤
（SYS.2/3/4/5、validation、traceability、gates）都按 ``docs/<name>.md`` 路径
读取交付物，整体搬走会把整条依赖链断掉。所以这里改成更精确的规则：

1. 目标文件不存在 → 正常写入（新工程行为不变）；
2. 目标存在但新产物的需求条数没有明显变少 → 正常写入；
3. 新产物需求条数**少于既有的一半** → 视为降级：写进会话目录、告警、留证据
   记录，既有受控文档保持不动。

显式允许覆盖用 ``OSH_DOC_OVERWRITE=1``（或 ``force``/``true``）。
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path

log = logging.getLogger("pipeline.doc_guard")

ENV_OVERWRITE = "OSH_DOC_OVERWRITE"
#: 新产物需求条数低于既有基线的这个比例即判为降级
MIN_KEEP_RATIO = 0.5
#: 需求 ID 口径：SYS-REQ-001 / SWE-REQ-001 / SCM-CAN-001 等
_REQ_ID_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d{2,4}\b")


def overwrite_forced() -> bool:
    val = os.environ.get(ENV_OVERWRITE, "").strip().lower()
    return val in {"1", "true", "yes", "on", "force"}


def count_requirements(text: str) -> int:
    """去重统计文档里的需求 ID 条数。"""
    return len(set(_REQ_ID_RE.findall(text or "")))


def _evidence_path(session) -> Path:
    return Path(session.project_dir) / ".osh" / "evidence" / "doc-guard.jsonl"


def _record(session, payload: dict) -> None:
    try:
        path = _evidence_path(session)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError as exc:  # pragma: no cover - 证据写入失败不阻断产出
        log.warning("doc guard evidence write failed: %s", exc)


def guarded_write(session, target: Path, content: str) -> Path:
    """写受控文档，必要时降级到会话目录以避免覆盖更高基线。

    返回**实际写入路径**（可能与 ``target`` 不同）。
    """
    target = Path(target)
    if not target.exists() or overwrite_forced():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    try:
        existing = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        existing = ""
    before = count_requirements(existing)
    after = count_requirements(content)
    if before and after < before * MIN_KEEP_RATIO:
        fallback = Path(session.session_dir) / "docs" / target.name
        fallback.parent.mkdir(parents=True, exist_ok=True)
        fallback.write_text(content, encoding="utf-8")
        message = (
            f"拒绝覆盖 {target}：既有 {before} 条需求，本次产出仅 {after} 条"
            f"（< {int(before * MIN_KEEP_RATIO)} 条）—— 疑似降级，已改写 "
            f"{fallback}；确需覆盖请设置 {ENV_OVERWRITE}=1"
        )
        log.error(message)
        print(f"  ⛔ [doc-guard] {message}")
        _record(session, {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "event": "downgrade_blocked",
            "target": str(target),
            "fallback": str(fallback),
            "requirements_before": before,
            "requirements_after": after,
        })
        return fallback

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target
