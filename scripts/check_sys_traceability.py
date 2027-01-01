#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""SYS 需求追溯门禁（防"文档被流水线降级"）。

背景
----
2026-12-31 有人在仓库根跑了一遍流水线，产出提交 ``feat: update workspace``：

* ``docs/system-requirements.md`` 的 34 条 SYS-REQ 被塌成 1 条
  （"通用系统功能（由 spec 派生）"）；
* 架构/集成/验证/确认四份文档共删掉 313 行；
* 同时新增 5 份 ``sys-*-verification.json`` 给这批降级文档发 ``passed``。

这类退化不会让任何测试变红——只有人看 diff 才会发现。本门禁把它变成红灯。

三条判据
--------
1. **不减少**：SYS-REQ 条数不得低于基线（``docs/sys-requirements-baseline.json``）；
2. **有上游**：每条 SYS-REQ 必须带上游标记（``← RS-/SWR-`` 一类），
   降级版本正是把上游绑定删掉了；
3. **有追溯段落**：文档必须保留"可追溯性"章节。

基线是人工确认后写入的棘轮：确实要减少需求时，必须显式跑
``--update`` 并在提交里说明理由，不能靠一次流水线运行悄悄改掉。

用法::

    python3 scripts/check_sys_traceability.py            # 门禁
    python3 scripts/check_sys_traceability.py --update    # 人工确认后更新基线
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REQ_ID_RE = re.compile(r"SYS-REQ-\d+")
# 上游标记：全角箭头（现有文档用法）、半角箭头、以及"来源:"写法。
UPSTREAM_MARKERS = ("←", "<-", "来源:", "derived from")
TRACE_SECTION_MARKERS = ("可追溯性", "Traceability", "追溯")


def count_requirements(text: str) -> int:
    """文档里出现过的 SYS-REQ 唯一编号数量。"""
    return len(set(REQ_ID_RE.findall(text)))


def unbound_requirements(text: str) -> list[str]:
    """找出没有上游标记的 SYS-REQ 行（返回编号）。"""
    missing: list[str] = []
    for line in text.splitlines():
        found = REQ_ID_RE.search(line)
        if not found:
            continue
        if not any(marker in line for marker in UPSTREAM_MARKERS):
            missing.append(found.group(0))
    return missing


def check(doc_path: Path, baseline_path: Path) -> list[str]:
    """返回错误列表；空列表表示通过。"""
    errors: list[str] = []
    if not doc_path.is_file():
        return [f"缺少追溯文档: {doc_path}"]
    text = doc_path.read_text(encoding="utf-8", errors="ignore")
    current = count_requirements(text)
    if current == 0:
        errors.append(f"{doc_path} 里没有任何 SYS-REQ 编号")
    if not any(marker in text for marker in TRACE_SECTION_MARKERS):
        errors.append(f"{doc_path} 丢失了「可追溯性」章节")
    unbound = unbound_requirements(text)
    if unbound:
        errors.append(
            "以下 SYS-REQ 没有上游绑定（←RS/SWR），属追溯断链: "
            + ", ".join(unbound[:10])
            + (f" 等 {len(unbound)} 条" if len(unbound) > 10 else "")
        )
    baseline = {}
    if baseline_path.is_file():
        try:
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"基线文件不是合法 JSON: {baseline_path}（{exc}）")
            baseline = {}
    expected = int(baseline.get("sys_req_count") or 0)
    if expected and current < expected:
        errors.append(
            f"SYS-REQ 条数从 {expected} 掉到 {current}：文档被降级。"
            f"若确实要减少需求，请人工确认后运行 --update 并说明理由。"
        )
    return errors


def update(doc_path: Path, baseline_path: Path) -> int:
    text = doc_path.read_text(encoding="utf-8", errors="ignore")
    payload = {"sys_req_count": count_requirements(text)}
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"✅ 基线已更新: {baseline_path} → {payload['sys_req_count']} 条")
    return 0


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="SYS 需求追溯门禁")
    parser.add_argument(
        "--doc", type=Path, default=root / "docs" / "system-requirements.md"
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=root / "docs" / "sys-requirements-baseline.json",
    )
    parser.add_argument("--update", action="store_true", help="人工确认后写基线")
    args = parser.parse_args(argv)

    if args.update:
        return update(args.doc, args.baseline)

    errors = check(args.doc, args.baseline)
    if errors:
        print("❌ SYS 追溯门禁未通过：")
        for err in errors:
            print(f"   - {err}")
        return 1
    print("✅ SYS 追溯门禁通过")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
