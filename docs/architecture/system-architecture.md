# yuleOSH 系统架构与 Pipeline 流程详解

> **版本**: 2026-12-13 | 69 步执行层 / 25 Gate（G0–G24）/ 九章导航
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
│   (SHALL 解析/校验/   (69 步编排)        (L1/L2/L3)      (KPI→工单   │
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
| `pipeline/` | 69 步 Agent 编排 | step_handlers/__init__.py, orchestrator.py |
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

## 二、完整 Pipeline 流程（69 步，25 Gate，九章导航）

> 来源: `src/yuleosh/pipeline/step_handlers/__init__.py` PIPELINE_STEPS（真实注册清单）
> 编排: `src/yuleosh/pipeline/gates.py` GATES（25 Gate，G0–G24，对外稳定契约）
> 导航: `src/yuleosh/pipeline/chapters.py` CHAPTERS（九章，9×9 步位预算）
> 执行: `yuleosh pipeline run docs/spec.md` → orchestrator 逐步骤执行 → session.json 记录产物

### 阶段总览（九章）

| 章 | 名 | 步数 | 步范围 | 覆盖 Gate |
|---|---|---|---|---|
| 一 | 立基 | 8 | `sys-requirements` → `super-analysis` | G0、G1 |
| 二 | 明需 | 8 | `prd` → `internal-code-review` | G1、G2、G3 |
| 三 | 谋测 | 7 | `claude-review` → `c-unit-test` | G4、G5、G6 |
| 四 | 集成 | 7 | `code-review` → `fault-injection` | G7、G8 |
| 五 | 守门 | 8 | `merge-gate` → `pim3-improvement` | G9–G16 |
| 六 | 拓域 | 8 | `hwe1-requirements` → `mle4-evaluation` | G17、G18 |
| 七 | 治事 | 8 | `sup1-quality` → `man4-quality` | G19、G20 |
| 八 | 供方 | 7 | `acq1-preparation` → `sup4-joint-review` | G21、G22 |
| 九 | 归一 | 8 | `sup5-audit` → `final-report` | G22、G23、G24 |

合计 **69 步 / 81 步位，余 12**。九章只做导航与预算约束，不参与执行与门禁判定。
完整映射见 [nine-chapters.md](nine-chapters.md)。

### 编排层 25 Gate（G0–G24，对外稳定契约）

| Gate | 名称 | 章 | 步数 |
|:----:|:-----|:--:|:----:|
| G0 | SYS 系统层 Gate | 一 | 6 |
| G1 | SWE.1 需求 Gate | 一、二 | 4 |
| G2 | SWE.2 架构 Gate | 二 | 2 |
| G3 | SWE.3 实现 Gate | 二 | 4 |
| G4 | 方案评审 Gate | 三 | 1 |
| G5 | 测试规划 Gate | 三 | 1 |
| G6 | SWE.4 单元验证 Gate | 三 | 5 |
| G7 | SWE.5 集成 Gate | 四 | 5 |
| G8 | 安全门禁 Gate | 四 | 2 |
| G9 | 合并门禁 Gate | 五 | 1 |
| G10 | SWE.6 合格性 Gate | 五 | 1 |
| G11 | VAL.1 确认 Gate | 五 | 1 |
| G12 | MAN.6 测量 Gate | 五 | 1 |
| G13 | MAN.5 风险管理 Gate | 五 | 1 |
| G14 | ACQ.4 供应商监控 Gate | 五 | 1 |
| G15 | REU.2 复用管理 Gate | 五 | 1 |
| G16 | PIM.3 过程改进 Gate | 五 | 1 |
| G17 | HWE 硬件工程 Gate | 六 | 4 |
| G18 | MLE 机器学习工程 Gate | 六 | 4 |
| G19 | SUP 支持过程 Gate | 七 | 4 |
| G20 | MAN 管理过程 Gate | 七 | 4 |
| G21 | ACQ/SPL 采购与供应 Gate | 八 | 4 |
| G22 | SUP 扩展支持过程 Gate | 八、九 | 6 |
| G23 | PIM/REU 组织过程 Gate | 九 | 3 |
| G24 | SPL.2 产品发布 Gate | 九 | 2 |

> gate status = 内部子步骤最差状态（failed > retry > skipped > passed），
> 报告聚合输出 `.osh/sessions/<id>/gate-summary.json`。
> G11–G24 的「生成 + 确定性门禁」已合并为单步：门禁仍执行，只是不再单列节点；
> 36 对映射以 `gates.DETERMINISTIC_GATE_PAIRS` 为准。

### 逐步骤清单

69 步完整清单（全局步号、step_key、Agent、Gate）见
[nine-chapters.md §4](nine-chapters.md#4-章节映射明细)，此处不再重复维护，避免两处漂移。

分布要点：

- 第 1–38 步：系统层 + SWE.1–SWE.6 核心软件链路（对应 G0–G16）；
- 第 39–69 步：HWE/MLE/SUP/MAN/ACQ/SPL/PIM/REU 过程证据（G17–G24）；
- 其中 36 步是「生成 + 确定性门禁」合并步，全部位于第五至第九章。

> 注: 嵌入式专项审查（linker/startup/rtos/memory/bsp/build/power/stack/mmio +
> interrupt/nvm/watchdog/timing = 12 专项）已合并进 `code-review` 超集步骤，
> 对外显示一个步骤，内部顺序执行保留各自专属 prompt/检查深度（能力不损失）。

### 审查步骤归属表

| 类别 | 步骤（审查者） |
|:--|:--|
| 系统/文档审查 | G0 `sys-req-review`(Codex)、G1 `prd-review`(小马)、G2 `arch-review`(Codex)、G3 `development-review`(Codex)、G6 `self-test-review`(Codex)、G7 `misra-review`/`coverage-review`(小马) |
| 代码审查 | G3 `internal-code-review`(Codex)、G7 `code-review` 超集(Codex：集成审查 + 12 专项) |
| 阻断门禁 | G8 `review-critical-safety`(小明，P0 不可跳过) |
| 外部评审 | G4 `claude-review`(Claude，咨询性) |
| 过程证据 | G11–G24 的「生成 + 确定性门禁」合并步（确定性校验，归属对应生成步骤） |

### 角色矩阵（八 Agent，生成与审查分离）

| 链条 | Agent | 职责 |
|:--|:--|:--|
| 项目/交付 | 小明 | 编排、进度/风险、`codegen-deploy`、`test-qualification`、`final-report` |
| 产品 | Hermes | `prd` 产品需求分析 |
| 系统层 | 小明/Claude/小克 | SYS.1–5 系统需求/架构/验证/集成/确认；`spec-check`、`super-analysis` 归小明 |
| 架构 | Claude | `architecture` 设计；`claude-review` 外部评审 |
| 实现 | Claude | `development` 代码实现 |
| 测试工程 | 小克 | 用例/测试代码生成、`verify-loop`、单元/集成/QEMU/故障注入 |
| 验证 | Codex | `arch-review`、`development-review`、`internal-code-review`、`code-review`、`self-test-review`、`sys-req-review` |
| 质量 | 小马 | `prd-review`、`misra-review`、`coverage-review` |
| 合规 | 小明 + 小马 | P0 安全门禁 + MISRA 合规 |
| 仓库管理 | 小仓 | `merge-gate` CM Gate + 第五至九章过程证据 |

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
1. **多 Agent 矩阵**: 小明（编排/合规）、Hermes（产品/需求）、Claude（架构/方案评审）、小克（测试工程）、Codex（独立验证）、小马（质量审查）、小仓（仓库管理 CM + 过程证据）——**生成与审查分离：小克只生产，Codex 只验证**
2. **三层视图**: 执行层 69 步（外部 agent 独立超时 / P0 门禁 / --from-step / step_cache 全保留）+ 编排层 25 Gate（G0–G24，gate status = 子步骤最差状态）+ 九章导航（81 步位预算，只读）
3. **上下文安全**: context_guard 三档水位（≤50% 正常 / 50-80% 引用式注入 / >80% over_limit），禁止静默尾部截断
4. **⛔ P0 关键门**: review-critical-safety 是阻塞门，检测到关键安全异常直接卡停
5. **CM Gate**: merge-gate 扩展为仓库管理门禁（工作区清洁 warning / 提交规范 / 产物泄漏阻断 / 部署护栏），角色=小仓
6. **Profile 过滤**: 按项目类型（autosar/embedded/generic）过滤步骤
7. **确定性评审合并**: 36 个「生成 + 确定性门禁」合并为单步，任一半失败即整步失败；证据文件与过程级状态由步骤报告保留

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

> **yuleOSH = OpenSpec 需求引擎 + 69 步多 Agent 流水线（生成/审查分离）+ 3 层 CI/CD + 追溯知识图谱 + 审计哈希链**，覆盖 ASPICE SWE.1~SWE.6 全过程的嵌入式合规自动化平台。
