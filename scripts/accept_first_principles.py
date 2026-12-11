#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0
"""第一性原理验收（v4）：不看测试覆盖率，只回答「产品为什么存在」。

把多智能体协同工作空间拆成 6 条不可再约的本质命题，每条都配一个
「若命题不成立则必然 FAIL」的判别性实验，并跑**真实** pipeline
（mock LLM / 故障注入 LLM），不是 mock 掉被测对象：

  F0 默认安全   写回开关默认关闭：未开启时，真实运行不得产生任何记忆
  F1 闭环       一次运行的产出，必须出现在该项目下一次运行的注入上下文里
                （否则「记忆」只是存储，不是闭环）
  F2 隔离       项目 A 的私有记忆绝不进入同 workspace 项目 B 的注入
  F3 共享       A 显式共享的事实，必须对 B 可见（协同的存在意义）
  F4 可遗忘     归档一条共享事实后，它立即不再影响 B 的注入（可控/可纠错）
  F5 失败亦知识 故障注入导致的失败运行，同样沉淀并可被后续召回

用法：PYTHONPATH=src python3 scripts/accept_first_principles.py
数据落在临时目录，退出时打印每项 PASS/FAIL；任一 FAIL 退出码为 1。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

DATA_HOME = tempfile.mkdtemp(prefix="yuleosh-first-principles-")
os.environ["YULEOSH_DB"] = f"{DATA_HOME}/store.db"
os.environ["YULEOSH_MEMORY_DB"] = f"{DATA_HOME}/memory.db"
os.environ["YULEOSH_AUTH_DISABLED"] = "1"

from yuleosh.workspace.manager import WorkspaceManager  # noqa: E402
from yuleosh.pipeline.orchestrator import run_pipeline  # noqa: E402
from yuleosh.pipeline.knowledge_injection import (  # noqa: E402
    assemble_pipeline_knowledge,
)
from yuleosh.memory.store import MemoryStore  # noqa: E402

SPEC = "# 验收 spec\n\n系统需提供接口鉴权与审计能力。\n"
MARKER = "ALPHA-ONLY-XYZZY 标记事实：仅属于项目 alpha"

results: list[tuple[str, str, bool, str]] = []


def check(code: str, title: str, fn) -> None:
    try:
        fn()
    except Exception as e:  # noqa: BLE001 — 验收要记录失败而不是中断
        results.append((code, title, False, str(e)))
        print(f"\n❌ FAIL {code} {title}\n   反证：{e}\n")
    else:
        results.append((code, title, True, ""))
        print(f"\n✅ PASS {code} {title}\n")


def main() -> int:
    root = Path(DATA_HOME) / "projects"
    alpha, beta = root / "alpha", root / "beta"
    for d in (alpha, beta):
        d.mkdir(parents=True)
        (d / "spec.md").write_text(SPEC, encoding="utf-8")

    mgr = WorkspaceManager()
    ws = mgr.get_or_create_for_project("alpha")
    wid = ws["id"]
    mgr.add_project(wid, "beta")
    ms = MemoryStore()

    def run(project_dir: Path, name: str, **kw):
        # 与桌面端一致：每个工程自己的 OSH_HOME（project_id 来自目录名），
        # store / memory 由 YULEOSH_DB / YULEOSH_MEMORY_DB 固定共享。
        os.environ["OSH_HOME"] = str(project_dir)
        return run_pipeline(spec_path=str(project_dir / "spec.md"),
                            name=name, **kw)

    def inject(project_dir: Path, prompt: str) -> str:
        return assemble_pipeline_knowledge(
            step_key="prd", prompt=prompt, project_dir=project_dir)

    def run_facts(bank: str):
        return ms.list_facts(bank_id=bank, category="pipeline-run", limit=100)

    # ── F0 默认安全：开关关闭时的真实运行 ────────────────────────────
    os.environ["YULEOSH_MEMORY_PIPELINE_WRITEBACK"] = "0"
    s1 = run(alpha, "fp-run-1", mock=True)
    print(f"   run1 status={s1.status} run_id={s1.run_id}")

    check("F0", "默认安全：开关关闭时运行不产生任何 run 记忆",
          lambda: (_ for _ in ()).throw(AssertionError(
              f"project:alpha 出现 {len(run_facts('project:alpha'))} 条 run 记忆"))
          if run_facts("project:alpha") else None)

    # ── F1 闭环：开启写回后的真实运行 → 下一次注入 ───────────────────
    os.environ["YULEOSH_MEMORY_PIPELINE_WRITEBACK"] = "1"
    s2 = run(alpha, "fp-run-2", mock=True)
    print(f"   run2 status={s2.status} run_id={s2.run_id}")
    marker2 = f"run {s2.run_id}"

    def _f1():
        facts = run_facts("project:alpha")
        assert len(facts) == 1, f"写回条数={len(facts)}，期望 1"
        text = inject(alpha, "Pipeline run 摘要")
        assert marker2 in text, (
            f"下一次运行的注入上下文里没有本次 run 摘要（{marker2}）→ 闭环不成立。"
            f"注入长度={len(text)}")
    check("F1", "记忆闭环：run 产出进入下一次运行注入", _f1)

    # ── F2 隔离：beta 看不到 alpha 的私有记忆 ────────────────────────
    mgr.add_memory(wid, "alpha", "project", MARKER, category="decision")

    def _f2():
        beta_text = inject(beta, "Pipeline run 摘要 XYZZY")
        assert marker2 not in beta_text, "beta 的注入里出现了 alpha 的 run 摘要"
        assert MARKER not in beta_text, "beta 的注入里出现了 alpha 的私有标记事实"
        alpha_text = inject(alpha, "XYZZY")
        assert MARKER in alpha_text, "对照组失败：alpha 自己的注入也没召回标记事实"
    check("F2", "项目隔离：A 的私有记忆不进入 B 的注入", _f2)

    # ── F3 共享：显式共享后 beta 必须可见 ────────────────────────────
    marker_fact = next(f for f in ms.list_facts(bank_id="project:alpha")
                       if MARKER in (f.get("content") or ""))
    shared = mgr.share_fact(wid, "alpha", marker_fact["id"])

    check("F3", "工作区共享：A 共享的事实对 B 可见",
          lambda: (_ for _ in ()).throw(AssertionError(
              "共享后 beta 的注入仍不包含该事实 → 协同共享不成立"))
          if MARKER not in inject(beta, "XYZZY") else None)

    # ── F4 可遗忘：归档后 beta 不再受其影响，alpha 私有副本不受影响 ──
    def _f4():
        mgr.archive_memory(wid, "beta", shared["id"])
        assert MARKER not in inject(beta, "XYZZY"), \
            "归档后 beta 的注入仍包含该事实 → 用户无法纠错/遗忘"
        assert MARKER in inject(alpha, "XYZZY"), \
            "归档共享副本不应影响 alpha 自己的私有事实"
    check("F4", "可控遗忘：归档立即生效且不误伤私有副本", _f4)

    # ── F5 失败亦知识：真实故障注入运行 ──────────────────────────────
    def bad_llm(*_a, **_k):
        raise RuntimeError("LLM 服务不可用（验收故障注入）")

    s3 = run(alpha, "fp-run-3", llm_client=bad_llm)
    print(f"   run3 status={s3.status} run_id={s3.run_id}")

    def _f5():
        assert s3.status == "failed", f"故障注入运行状态={s3.status}，期望 failed"
        failed = [f for f in run_facts("project:alpha")
                  if "failed" in (f.get("tags") or "")]
        assert len(failed) == 1, f"失败写回条数={len(failed)}，期望 1"
        assert "失败" in failed[0]["content"], failed[0]["content"]
        assert f"run {s3.run_id}" in inject(alpha, "Pipeline run 摘要 失败"), \
            "失败摘要未被后续运行召回"
    check("F5", "失败亦知识：失败运行沉淀并可召回", _f5)

    # ── 汇总 ────────────────────────────────────────────────────────
    passed = sum(1 for r in results if r[2])
    print("\n" + "=" * 60)
    print(f"第一性原理验收：{passed}/{len(results)} 条本质命题成立")
    for code, title, ok, why in results:
        print(f"  {'✅' if ok else '❌'} {code} {title}" + (f" — {why}" if why else ""))
    print(f"数据目录（可复查）：{DATA_HOME}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
