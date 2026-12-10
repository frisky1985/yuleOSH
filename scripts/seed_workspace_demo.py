#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0
"""协作空间演示/验收数据 seed（v4）。

幂等：同一 bank 中已存在相同内容的记忆时跳过，可重复执行。
数据位置由环境变量决定（默认 /tmp/yuleosh-accept，不入仓库）：
  OSH_HOME / YULEOSH_DB / YULEOSH_MEMORY_DB
"""
import os

DATA_HOME = os.environ.get("DATA_HOME", "/tmp/yuleosh-accept")
os.environ.setdefault("OSH_HOME", DATA_HOME)
os.environ.setdefault("YULEOSH_DB", f"{DATA_HOME}/.yuleosh/store.db")
os.environ.setdefault("YULEOSH_MEMORY_DB", f"{DATA_HOME}/.yuleosh/memory.db")

from yuleosh.workspace.manager import WorkspaceManager  # noqa: E402

PROJECT_ID = "demo-1"

PROJECT_FACTS = [
    ("接口鉴权统一走 JWT 中间件，禁止在 handler 内自行解析 token",
     "decision", "auth,security"),
    ("PRD 阶段必须先产出验收标准，再进入架构设计", "process", "prd"),
    ("前端错误提示统一使用中文文案，禁止直接展示后端原始异常",
     "convention", "frontend"),
]
SHARED_FACTS = [
    ("所有新增 API 必须带单元测试与错误码映射", "convention", "api,test"),
    ("提交信息使用 Conventional Commits，摘要用中文", "convention", "git"),
]


def _add_if_absent(mgr, wid, scope, content, category, tags):
    bank = f"project:{PROJECT_ID}" if scope == "project" else f"ws:{wid}"
    existing = mgr.memory.list_facts(bank_id=bank, limit=200)
    if any(f.get("content") == content for f in existing):
        return False
    mgr.add_memory(wid, PROJECT_ID, scope, content,
                   category=category, tags=tags)
    return True


def main() -> None:
    mgr = WorkspaceManager()
    ws = mgr.get_or_create_for_project(PROJECT_ID)
    wid = ws["id"]

    added = 0
    for content, category, tags in PROJECT_FACTS:
        added += _add_if_absent(mgr, wid, "project", content, category, tags)
    for content, category, tags in SHARED_FACTS:
        added += _add_if_absent(mgr, wid, "shared", content, category, tags)

    # v3/v4 写回产物样例（面板应显示「本项目」徽标 + pipeline-run 分类）
    run_summary = ("Pipeline「demo」完成：12/14 步通过；"
                   "产物 architecture, prd, review（run a1b2c3d4）")
    project_bank = f"project:{PROJECT_ID}"
    if not any(f.get("content") == run_summary
               for f in mgr.memory.list_facts(bank_id=project_bank, limit=200)):
        mgr.memory.remember(
            run_summary, entity="demo", category="pipeline-run",
            tags="pipeline,run-summary", trust=0.6,
            source="pipeline", bank_id=project_bank,
        )
        added += 1

    print(f"workspace id={wid} bank=ws:{wid}，本次新增 {added} 条；"
          f"project={len(mgr.memory.list_facts(bank_id=project_bank))} "
          f"shared={len(mgr.memory.list_facts(bank_id=f'ws:{wid}'))}")


if __name__ == "__main__":
    main()
