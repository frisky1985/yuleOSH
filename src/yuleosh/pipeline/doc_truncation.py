"""长文档截断检测（通用）。

背景：PRD 曾出现「AC-003 空 stub + 防夹/霍尔验收场景整体缺失」，2026-08-16
只给 PRD 加了截断检测；architecture / development-plan / test-plan 在被
``max_tokens`` 截断时仍会静默写盘——半截文档照样标记成功，门禁形同虚设。

本模块把检测通用化，区分两类信号：

硬信号（判定「输出确实被截断」，调用方应重试，重试仍命中则失败）：

0. **服务端 ``finish_reason == "length"``（权威信号，优先于一切启发式）**——
   它直接说明输出撞到了 ``max_tokens``，不需要再猜；
1. 输出为空/只有空白；
2. 最后一行以 ``|`` 开头但不以 ``|`` 结尾（表格行被切断）；
3. 最后一行是孤立表格半行（只有 0~1 个单元格）；
4. 代码块围栏（````` ``` `````）数量为奇数——最后一个代码块未闭合。

软信号（判定「文档可能未完成」，只告警/留档，不阻断）：

5. 缺少必需章节标题（章节命名存在合理差异，误报代价高）。
"""

from __future__ import annotations

import re
from typing import Iterable, Sequence


def _last_non_empty_line(text: str) -> str:
    for line in reversed(text.splitlines()):
        if line.strip():
            return line.rstrip()
    return ""


def finish_reason_signal(finish_reason: str) -> list[str]:
    """把服务端结束原因翻译成硬截断信号（权威信号，优先于启发式）。

    ``finish_reason == "length"`` 表示服务端因 ``max_tokens`` 停止生成：
    即便正文看起来"完整"（花括号平衡、围栏成对），也一定少了内容。
    过去只靠数花括号/围栏去猜，既漏报也误报。
    """
    if str(finish_reason or "").strip().lower() == "length":
        return ["finish_reason=length：输出撞到 max_tokens 上限，内容被截断"]
    return []


def detect_truncation(text: str) -> list[str]:
    """Return hard truncation signals; empty list means no evidence of truncation."""
    if not text or not text.strip():
        return ["输出为空"]

    signals: list[str] = []
    last = _last_non_empty_line(text)

    if last.lstrip().startswith("|") and not last.rstrip().endswith("|"):
        signals.append(
            "文档以未闭合表格行结尾（最后一行以 `|` 开头但未闭合）— 输出被截断"
        )

    last_clean = last.strip()
    if re.fullmatch(r"\|[^\|]*\|", last_clean) and last_clean.count("|") <= 2:
        signals.append(
            "最后一行是孤立的表格半行（仅有 0~1 个单元格）— 输出可能被截断"
        )

    fences = sum(
        1 for line in text.splitlines() if line.lstrip().startswith("```")
    )
    if fences % 2:
        signals.append(
            f"代码块围栏数为奇数（{fences}）— 最后一个代码块未闭合，输出被截断"
        )

    return signals


def find_missing_headings(text: str, headings: Sequence[str]) -> list[str]:
    """Return the required section headings absent from ``text`` (soft signal)."""
    if not text:
        return list(headings)
    lowered = text.lower()
    return [h for h in headings if h.lower() not in lowered]


def truncation_retry_suffix(
    signals: Iterable[str], *, extra_rules: Iterable[str] = ()
) -> str:
    """Build the prompt suffix that feeds truncation signals back to the LLM."""
    lines = [
        "",
        "",
        "## ✂️ 输出截断警告",
        "你上一版输出被检测到截断/不完整，信号如下：",
        *(f"- {s}" for s in signals),
        "",
        "请重新输出**完整**文档：不得以未闭合表格、未闭合代码块或省略号结尾；"
        "若内容过长，优先压缩说明性 prose，但必须保留全部章节、表格行与验收条目。",
    ]
    lines.extend(f"- {r}" for r in extra_rules)
    return "\n".join(lines) + "\n"
