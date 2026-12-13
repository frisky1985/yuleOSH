# yuleOSH 系统架构与 Pipeline 流程详解

> **版本**: v3.12.x (main=02958fb) | 全量 10327 passed / 0 failed / cov 83.94%
> **定位**: 嵌入式软件合规开发自动化平台（ASPICE SWE 辅助工具）
> **形态**: CLI 优先 + Web Dashboard + 开源（Elastic-2.0）

---

## 一、总体架构（4 层 + 支撑模块）

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Presentation 层                              │
│   CLI (34 子命令)  │  Web Dashboard (Next.js + PostgreSQL)          │
│   src/yuleosh/cli/ │  src/yuleosh/ui/ + api/                        │
└──────────┬──────────────────────────────┬───────────────────────────┘
           ▼                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│                        Application 层                               │
│   OpenSpec Engine    Agent Pipeline     CI/CD Engine    Loop Engine │
│   spec/              pipeline/          ci/             loop_engine/│
│   (SHALL 解析/校验/   (104步/25 Gate)   (L1/L2/L3)      (KPI→工单   │
│    diff/状态机)                        + 4-Agent Review   →lesson)  │
└──────────┬──────────────────────────────┬───────────────────────────┘
           ▼                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│                        Domain 层                                    │
│   llm/ (多 Provider + fallback + RAG + token 预算)                  │
│   kb/ knowledge_graph/ memory/   —— 知识三件套（KB/图谱/记忆）       │
│   audit/ evidence/ report/       —— 合规证据链                      │
│   codegen/ testgen/ review/ sil/ cross/ hardware/ —— 嵌入式工具链    │
└─────────────────────────────────────────────────────────────────────┘
           ▼
┌─────────────────────────────────────────────────────────────────────┐
│                        Infrastructure 层                            │
│   store.py / store_pg.py (SQLite→PostgreSQL 多租户)                 │
│   adapter/ (dSPACE/Vector 硬件适配)  hooks/ (git hooks)             │
│   billing/ usage/ tenant/ rbac/ notify/ (SaaS 支撑)                 │
└─────────────────────────────────────────────────────────────────────┘
```

### 模块职责速查

| 模块 | 职责 | 关键文件 |
|------|------|---------|
| `spec/` | OpenSpec 解析/校验/diff/状态机 | merge.py, validate.py |
| `pipeline/` | 104 步 Agent 编排 + 25 Gate | step_handlers/__init__.py, gates.py, orchestrator.py |
| `ci/` | 3 层 CI + MISRA + 覆盖率 | layers/, misra_report/, coverage_* |
| `llm/` | 多模型 + fallback 降级链 + RAG | providers/, fallback.py, rag/ |
| `kb/` | 知识库（文章/Lesson/FMEA） | store.py, models.py |
| `knowledge_graph/` | 追溯图谱（函数级） | edge_builder.py, merge_gate.py |
| `memory/` | 跨会话事实记忆 | store.py |
| `audit/` | 审计日志 SHA-256 哈希链 | model.py |
| `evidence/` | 证据包生成/校验/签名 | manifest.py, check.py |
| `loop_engine/` | 自动闭环（KPI→工单→Lesson） | rca_engine.py, event_bus.py |
| `cross/` | 交叉编译 + SIL | sil_assert.py |
| `hardware/` | 烧录/监控/调试 | — |
| `api/` + `ui/` | Web 层 | server.py, dashboard.py |

---

## 二、完整 Pipeline 流程（104 个执行步骤，25 Gate 编排层）

> **当前事实源**：`src/yuleosh/pipeline/step_handlers/__init__.py` 中的 `PIPELINE_STEPS`，2026-12-13 实测长度为 **104**。
> **编排事实源**：`src/yuleosh/pipeline/gates.py` 中的 `GATES`，共 **25 Gate**（G0–G24）。
> **计数口径**：只统计顶层注册步骤；`verify-loop` 内部的 `self-test → codex-verify → self-test-review` 不重复计数，25 个 Gate 也不计入执行步骤数。
> **执行**：`yuleosh pipeline run docs/spec.md` → orchestrator 按注册表执行 → session.json 记录执行事实与产物。

### 过程域分组总览

```text
G0        SYS.1～SYS.5 系统工程
G1～G10   SWE.1～SWE.6、方案评审、测试规划、安全与合并门禁
G11～G16  VAL.1、MAN.5/6、ACQ.4、REU.2、PIM.3
G17～G24  HWE、MLE、SUP、MAN、ACQ、SPL、PIM、REU 扩展过程
```

### 编排层 25 Gate

| Gate | 名称 | 执行步骤数 |
|:--|:--|--:|
| G0 | SYS 系统层 Gate | 6 |
| G1 | SWE.1 需求 Gate | 4 |
| G2 | SWE.2 架构 Gate | 2 |
| G3 | SWE.3 实现 Gate | 4 |
| G4 | 方案评审 Gate | 1 |
| G5 | 测试规划 Gate | 1 |
| G6 | SWE.4 单元验证 Gate | 4 |
| G7 | SWE.5 集成 Gate | 5 |
| G8 | 安全门禁 Gate | 2 |
| G9 | 合并门禁 Gate | 1 |
| G10 | SWE.6 合格性 Gate | 1 |
| G11 | VAL.1 确认 Gate | 2 |
| G12 | MAN.6 测量 Gate | 2 |
| G13 | MAN.5 风险管理 Gate | 2 |
| G14 | ACQ.4 供应商监控 Gate | 2 |
| G15 | REU.2 复用管理 Gate | 2 |
| G16 | PIM.3 过程改进 Gate | 2 |
| G17 | HWE 硬件工程 Gate | 8 |
| G18 | MLE 机器学习工程 Gate | 8 |
| G19 | SUP 支持过程 Gate | 8 |
| G20 | MAN 管理过程 Gate | 8 |
| G21 | ACQ/SPL 采购与供应 Gate | 8 |
| G22 | SUP 扩展支持过程 Gate | 12 |
| G23 | PIM/REU 组织过程 Gate | 6 |
| G24 | SPL.2 产品发布 Gate | 3 |
| **合计** | **25 Gate / 104 个执行步骤** | **104** |

> 本文不复制另一份 104 步逐步清单；步骤 key、Agent 和顺序以 `PIPELINE_STEPS` 为准，Gate 归属以 `GATES` 为准。
> Gate 状态采用 worst-wins，报告聚合输出 `.osh/sessions/<id>/gate-summary.json`。

### 生成、验证与内部子活动

- 关键工作产品通过 `verified_by` 关联生成活动与验证活动，验证通道和证据进入活动结果模型。
- `codex-verify` 是 `verify-loop` 的内部验证动作，不是额外的顶层执行步骤。
- 嵌入式专项审查合并进 `code-review` 超集步骤，内部检查能力保留，但不重复增加顶层步骤数。
- 104 是注册表完整全集；按 Profile 或 diff 裁剪的运行必须显式记录跳过，不能把裁剪后的运行长度当作注册表总数。

### 角色矩阵（九角色链条）

| 链条 | 角色 | 职责 |
|:--|:--|:--|
| 项目 | 小明 | 编排 + 进度/风险 |
| 产品 | Hermes | PRD 生成，产品蓝图 product-blueprint 对齐 |
| 需求 | 小明 | S.U.P.E.R 分析，spec 契约 |
| 架构 | Claude | arch-review 外部评审 |
| 开发 | Claude/Codex | development/codegen + 测试验证 |
| 审查 | 小马 | prd-review/arch-review/development-review/code-review/misra-review |
| 测试 | Codex/小克 | codex-verify + 单测/集成 |
| 合规 | 小马(MISRA) + 小明(P0 门禁) | MISRA 合规 + P0 安全门禁 |
| 仓库管理 | 小仓(CM) | merge-gate CM Gate：工作区清洁/提交规范/产物泄漏/部署护栏 |

### 执行机制

```
用户输入 spec.md
    │
    ▼
[OpenSpec Engine] 解析 SHALL/SHOULD/MAY + GIVEN/WHEN/THEN
    │ 校验层级 ID（RS/SWR）· 状态机 PROPOSED→APPROVED→IMPLEMENTED→VERIFIED
    ▼
[orchestrator.py] 逐步骤:
    for step in PIPELINE_STEPS:
        session.add_step(step_key, agent, step_name)
        output = handler(session, ...)        # 调用 step handler
        session.set_artifact(step_key, path)  # 产物入 session.json
        _propagate_step_verdict(...)          # review 步骤的 PASS/FAIL 决策传播
        # profile 过滤: ci/profile.filter_steps_for_profile()
    ▼
[编排层聚合] gates.write_gate_summary() → .osh/sessions/{id}/gate-summary.json
    ▼
[产物] .yuleosh/sessions/{session_id}/session.json + 各步骤输出
    ▼
[可选] 证据包导出 → evidence/ → audit verify → 归档
```

**关键设计**:
1. **多 Agent 矩阵**: 小明（编排/合规）、Hermes（产品/需求）、Claude（生成/方案评审）、小克（嵌入式专家审查/测试）、小马（质量/合规审查）、小仓（仓库管理 CM）——关键活动生成与审查分离
2. **两层视图**: 执行层 `PIPELINE_STEPS` 当前 104 个子步骤（外部 agent 独立超时 / P0 门禁 / --from-step / step_cache 全保留）+ 编排层 `GATES` 当前 25 Gate（gate status = 子步骤最差状态）
3. **上下文安全**: context_guard 三档水位（≤50% 正常 / 50-80% 引用式注入 / >80% over_limit），禁止静默尾部截断
4. **⛔ P0 关键门**: review-critical-safety 是阻塞门，检测到关键安全异常直接卡停
5. **CM Gate**: merge-gate 扩展为仓库管理门禁（工作区清洁 warning / 提交规范 / 产物泄漏阻断 / 部署护栏），角色=小仓
6. **Profile 过滤**: 按项目类型（autosar/embedded/generic）过滤步骤

---

## 三、CI/CD 三层流水线（独立于 Agent Pipeline）

```
┌─────────────┐   ┌─────────────┐   ┌─────────────┐
│  L1 Dev     │▶▶▶│  L2 Integ   │▶▶▶│  L3 System  │
│  单元测试    │   │  交叉编译    │   │  系统测试    │
│  覆盖率门禁  │   │  MISRA 静态  │   │  证据包      │
│  plan-lint  │   │  4-Agent 审  │   │  签名归档    │
└─────────────┘   └─────────────┘   └─────────────┘
   每次 commit        MR / PR           release tag
```

- **L1**: Go/Python/Embedded 三种语言路径，MISRA profile 验证失败 abort
- **L2**: 交叉编译 + cppcheck MISRA（映射率 ~99%）+ 4 代理并行代码审查
- **L3**: QEMU 系统验证 + 证据包（7 层完整性 + RSA-2048 签名 + 审计哈希链证明）

---

## 四、自动闭环（Loop Engine）

```
                    ┌──────────────────────────────────────────┐
                    │          loop_engine/event_bus           │
                    └──────────────────────────────────────────┘
KPI 超阈值 ──▶ Loop3 工单(requirement_id) ──▶ 修复 ──▶ closed
                                                        │
                        gap close (ASPICE 差距) ──▶ 工单 ─┤
                                                        ▼
                              lesson create --ticket ──▶ Lesson 沉淀
                                                        │
                                   traceability report ◀─┘
                           (每需求: tickets/lessons/闭环标志)
```

- **确定性差距**（KPI 数值/覆盖率/MISRA 计数）→ Loop3 自动生成工单
- **判断性差距**（ASPICE BP 缺口）→ `gap close` 人工确认后生成工单（可审计）
- **知识沉淀** → closed 工单一键 `lesson create` → 回链 ticket_id/requirement_id

---

## 五、安全与合规（横向能力）

| 能力 | 实现 |
|------|------|
| 审计日志 | SHA-256 哈希链（prev_hash 锚链 + 跨日延续）+ `yuleosh audit verify` |
| 证据包 | 7 层完整性检查 + RSA-2048 签名 + audit-log-verification 内嵌证明 |
| 认证 | HttpOnly cookie + refresh 轮换 + 每请求 nonce CSP |
| 生产语义 | compose 密码 `:?` 强制 + AUTH_DISABLED 默认 false（fail-closed）|
| 限流 | per-IP 限流 + 429 拒绝 |
| MISRA 诚实化 | 已知工具链限制显式 skip，不冒充修复 |

---

## 六、部署形态

```
Docker Compose (prod):
  nginx (TLS + CSP) → backend (FastAPI, :8080) → postgres (多租户)
                    └── caddy/monitoring/prometheus 可选
GitHub Actions: ci.yml (3.10~3.13 矩阵) + nightly-compose.yml (每晚验证) + codeql
```

---

## 七、一句话架构总结

> **yuleOSH = OpenSpec 需求引擎 + 104 步多 Agent 流水线（关键活动生成/验证分离）+ 25 Gate + 3 层 CI/CD + 追溯知识图谱 + 审计哈希链**，为嵌入式软件提供 ASPICE SWE.1～SWE.6 及 SYS/SUP/MAN 等扩展过程域的合规工程与证据自动化能力。过程域映射覆盖不等于已通过外部 ASPICE 评估。
