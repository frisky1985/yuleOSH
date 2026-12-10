# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""v4: 记忆召回离线评估。

给定一组「问题 + 期望命中的内容片段」，跑 FusedRecall 并输出命中率与
注入体量（字符数；中文场景约 1 字 ≈ 1 token，仅作粗粒度体量代理，不
假装是精确 token 数）。用来回答「多 bank 限定召回是否比全局召回更准」。

questions.json 格式：
    [{"query": "接口怎么做鉴权？", "expect": ["JWT", "鉴权"]}, ...]
``expect`` 中任一子串命中任一返回事实，即该题记为命中。

用法：
    python -m yuleosh.memory.eval_recall questions.json \
        --bank project:demo-1 --bank ws:1 --compare
``--compare`` 额外跑一遍不限定 bank 的全局召回，便于对比。
"""
from __future__ import annotations

import argparse
import json

from yuleosh.memory.recall import FusedRecall
from yuleosh.memory.store import MemoryStore


def _hit(results: list[dict], expect: list[str]) -> bool:
    contents = [(r.get("content") or "") for r in results]
    return any(
        any(sub and sub in c for sub in expect) for c in contents)


def evaluate(questions: list[dict], bank_ids: list[str] | None = None,
             limit: int = 5, store=None) -> dict:
    """对问题集跑召回，返回汇总 + 逐题明细。

    ``bank_ids=None`` 表示全局召回（跨所有 bank），与线上默认行为一致。
    """
    ms = store or MemoryStore()
    recall = FusedRecall(ms)
    rows, hits, chars = [], 0, 0
    for q in questions:
        query = q.get("query") or ""
        expect = q.get("expect") or []
        results = recall.recall_rich(query, bank_ids=bank_ids, limit=limit)
        ok = _hit(results, expect)
        hits += int(ok)
        q_chars = sum(len(r.get("content") or "") for r in results)
        chars += q_chars
        rows.append({
            "query": query,
            "hit": ok,
            "returned": len(results),
            "chars": q_chars,
            "contents": [(r.get("content") or "") for r in results],
        })
    total = len(questions)
    return {
        "bank_ids": bank_ids,
        "total": total,
        "hits": hits,
        "hit_rate": (hits / total) if total else 0.0,
        "avg_chars": (chars // total) if total else 0,
        "questions": rows,
    }


def _print_report(title: str, report: dict) -> None:
    banks = ", ".join(report["bank_ids"] or []) or "全局（所有 bank）"
    print(f"[{title}] 范围={banks} 题数={report['total']} "
          f"命中={report['hits']} 命中率={report['hit_rate']:.1%} "
          f"平均注入={report['avg_chars']} 字符/题")
    for row in report["questions"]:
        print(f"  {'✓' if row['hit'] else '✗'} {row['query']}"
              f"（返回 {row['returned']} 条，{row['chars']} 字符）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="yuleOSH 记忆召回离线评估")
    parser.add_argument("questions", help="问题集 JSON 文件路径")
    parser.add_argument("--bank", action="append", dest="banks",
                        default=None, help="限定召回的 bank，可重复传入")
    parser.add_argument("--limit", type=int, default=5,
                        help="每题最多返回的事实条数（默认 5）")
    parser.add_argument("--compare", action="store_true",
                        help="同时跑一遍全局召回做对比")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = parser.parse_args(argv)

    with open(args.questions, encoding="utf-8") as f:
        questions = json.load(f)

    scoped = evaluate(questions, bank_ids=args.banks, limit=args.limit)
    if args.json:
        payload = {"scoped": scoped}
        if args.compare:
            payload["global"] = evaluate(questions, bank_ids=None,
                                         limit=args.limit)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    _print_report("限定 bank", scoped)
    if args.compare:
        print()
        _print_report("全局", evaluate(questions, bank_ids=None,
                                       limit=args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
