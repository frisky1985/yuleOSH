# ADR-003：多智能体协作的交互形态——要"对话式外壳"，不要"对话式内核"

- **状态**：Accepted（P0 / P1 / P2 已落地，见 §11）
- **日期**：2026-12-13
- **范围**：桌面端协作空间（`/desktop/workspace`）、workspace 事件流、agent 交互
- **相关**：ADR-001（知识子系统职责）、`docs/design-review.md`

---

## 1. 背景

桌面端现状（b1 已落地）：

| 能力 | 实现位置 | 形态 |
|---|---|---|
| 多智能体协同看板 | `frontend/src/components/workspace/workspace-kanban.tsx` | 8 列，agent 各占一列，显示当前 step / 步骤 / 产物 / 失败 |
| 单一状态源 | `frontend/src/lib/use-workspace.ts` | 快照 + SSE（`topics: ["pipeline"]`）增量投影 |
| agent 角色 | `src/yuleosh/agent_registry.py`（`AGENT_ROLES`） | 小明/PM、小克/developer、小马/QA、小仓/CM、Hermes/requirements、Claude/architect、Codex/verifier、QEMU/tool |
| 协作载体 | `src/yuleosh/workspace/manager.py` | 共享记忆（`add_memory` / `share_fact` / `archive_memory`）+ 产物传递 + 评审返工 |
| 对话 | `frontend/src/app/desktop/page.tsx`（`handleSendChat`） | 仅"需求导入 + `/` CLI 命令"，单助手回执 |

`use-workspace.ts` 的模块注释已声明：**"看板、未来群聊/画布都只读这一个 state"**——即"群聊"是规划位，尚未实现；后端 workspace 也没有 message/chat 端点。

由此产生的真问题不是"要不要写群聊 UI"，而是：**多 agent 协作应以什么交互形态存在，才不破坏产品根基。**

---

## 2. 第一性问题

### 2.1 价值内核：代码必须真的被写出来

yuleOSH 的价值内核是**真的生成、测试并部署可用代码**；缺了这一环，合规材料就是空壳。这条链路已落地：

| 环节 | 实现 |
|---|---|
| 代码生成 | `codegen-deploy` 步骤 → `CodegenEngine`（`src/yuleosh/codegen/engine.py`） |
| 产出目录 | `artifacts/generated-code/<session>/` + `codegen-report.md` |
| 可追溯 | 生成代码注入需求注解（`inject_requirement_annotations`） |
| 质量护栏 | `pipeline/step_classes.py` 中 codegen 的追加防护与回归预检 |
| 并行评审 | `development-review ∥ codegen-deploy ∥ claude-review`（`pipeline/orchestrator.py`） |

### 2.2 护城河：证据链与签批纪律

代码之外，两条已有硬约束决定了差异化：

1. 基线放行必须由具名责任人电子签批，**agent 只有否决权**（`src/yuleosh/api/desktop_domains/signoffs.py`）。
2. 上下文是稀缺资源：超 50% 强制引用式注入、超 80% 拒绝/降级（`agent_registry.py` 的 `AGENT_SAFE_BASELINE` + `pipeline/context_guard.py`）。

### 2.3 由此得到的两条第一性需求

> 1. **代码必须真的被生成、被测试、被部署**——否则产品没有价值。
> 2. **产出代码的路径必须唯一、可复现、可归因**——否则价值不可交付给车规客户。

第 2 条是本文档所有取舍的依据：因为代码是交付物，所以**不允许存在第二条绕过护栏与需求注解的代码产出路径**。

---

## 3. 判据与检验

用四条判据检验"多 agent 自由群聊"：

| # | 判据 | 群聊表现 | 结论 |
|---|---|---|---|
| 1 | 是否产出可审计工件 | 对话轮次不是 work product，挂不进需求→设计→测试的追溯链 | 不满足 |
| 2 | 是否可复现 | 自由对话非确定性，同输入两次结论不同 | 不满足，且与合规直接冲突 |
| 3 | 是否命中真实瓶颈 | 瓶颈是证据完整性、评审返工、签批纪律，不是"agent 之间没说话" | 不命中 |
| 4 | 边际成本 | N 个 agent 共享上下文，token 与 context guard 压力近似 N 倍 | 成本高、收益弱 |

**结论**：自由群聊不能作为主形态。

但"对话"这个词背后有三类**真实**需求，值得用别的方式满足：

- **中途干预与追问**："这一步为什么判失败？"
- **结论冲突裁决**：architect 判合规、verifier 判不过，谁说了算
- **阅读负担**：8 列看板信息密度高，用户想要一条时间线

---

## 4. 决策

**采用"对话式外壳 + 结构化内核"**，明确**不实现**多 agent 自由群聊。

核心原则：

1. **代码产出路径唯一**：代码只能由 `codegen-deploy` 生成（带需求注解与护栏）。协作界面**不提供**任何直接产出代码的通道，对话不得替代或绕过 codegen。
2. **事件即消息**：每条消息都是一条结构化事件，含 `actor / role / kind / artifact_ref / evidence_id`，可回放。
3. **只允许结构化意图**：`question`（追问）、`interrupt`（中断）、`reject`（驳回）、`approve`（批准）四类；不接受自由闲聊式指令驱动状态变更。
4. **定向单 agent 问答**：用户 @ 某角色提问，回答必须引用工件与证据 ID，并写入审计日志。
5. **冲突走裁决记录**：不让 agent 互吵，产出 conflict record + 人工仲裁。

协作界面的定位是**让写代码的过程可读、可追问、可干预**，而不是成为第二个代码生成器。

---

## 5. 备选方案对比

| 方案 | 审计性 | 复现性 | 成本 | 命中瓶颈 | 结论 |
|---|---|---|---|---|---|
| A. 多 agent 自由群聊（真对话） | 差 | 差 | 高 | 否 | **否决** |
| B. 结构化协作时间线（事件→消息投影） | 好 | 好 | 低（纯前端，复用现有 state） | 是 | **采纳（P0）** |
| C. 定向单 agent 问答（带引用约束） | 好（落审计） | 中 | 中 | 是 | **采纳（P1）** |
| D. 冲突裁决记录 | 好 | 好 | 中 | 是 | **采纳（P2）** |
| E. 维持现状（仅看板） | 好 | 好 | 零 | 部分 | 可接受的下限 |

---

## 6. 详细设计

### P0——结构化协作时间线（纯前端，不改后端）

- **复用**：`useWorkspace` 已是单一状态源（`columns / activeRun / workspace / lastEventId`），时间线视图**只读**同一 state，禁止自建 SSE（沿用模块注释的约束）。
- **投影规则**：把 `applyWorkspaceFrame` 已处理的事件（`stage_start` / `stage_end` / `file_produced` / `run_done`）额外投影成有序消息列表：

  ```ts
  interface CollabMessage {
    id: string;            // `${runId}:${seq}`，保证可回放去重
    seq: number;           // 单调递增
    actor: string;         // "小明" / "小马" / "system"
    role: string;          // "pm" / "qa" / ...
    kind: "stage_start" | "stage_end" | "file_produced" | "run_done"
        | "question" | "answer" | "interrupt" | "reject" | "approve";
    status?: string;       // passed / failed / skipped
    artifactRef?: string;  // 产物路径，如 evidence/xxx.md
    evidenceId?: string;   // 证据链 ID（若可解析）
    text: string;          // 渲染文案（由事件字段生成，不由 LLM 生成）
    ts: string;
  }
  ```

- **渲染约束**：`text` 必须由事件字段**确定性生成**，禁止调用 LLM 生成摘要，避免引入不可复现内容。
- **入口**：协作空间增加「时间线 / 看板」切换，默认保留看板，不改变既有行为。
- **空状态**：与看板一致（引导返回桌面启动流水线）。

### P1——定向单 agent 问答

- **优先级最高的问句类型**（围绕代码，而非泛泛而谈）：
  - "这段生成代码为什么这样写？对应哪条需求？"
  - "小马为什么判测试失败？失败用例在哪个产物里？"
  - "这次 codegen 的护栏拦了什么？"
- **接口草案**：`POST /api/v1/workspaces/{wid}/questions`
  ```json
  { "agent": "小马", "question": "覆盖率为什么不足？", "project_id": "p1" }
  ```
- **响应约束**：`{ answer, citations: [{artifact, evidence_id}], grounded: bool }`；`citations` 为空时回答必须显式标注"无工件依据"，不得编造。
- **代码相关硬约束**：涉及"为什么这样写/为什么失败"的回答，`citations` 必须至少包含一个代码或报告工件（`artifacts/generated-code/**` 或 `codegen-report.md`），否则视为未落地回答。
- **审计**：问答对写入审计表（见 §7），带 `run_id`，可回放到时间线。
- **权限**：仅 workspace 成员；demo 租户只读（与既有 demo 计费/升级限制一致）。
- **成本护栏**：单次问答限定一个 agent 角色；上下文组装走 `context_guard`，超阈值降级而非静默截断。
- **明确不做**：不接受"帮我直接改这段代码"这类指令——改代码必须回到 `codegen-deploy` 流程。

### P2——冲突裁决记录

- 当同一 `step_key` 出现互斥结论（如 `review_arch` 通过 / `review_build` 失败），生成 `conflict` 事件：
  ```json
  { "kind": "conflict", "step_key": "...", "agents": ["Claude", "Codex"],
    "claims": [{ "agent": "Claude", "verdict": "pass", "evidence_id": "..." }],
    "resolution": null }
  ```
- 人工仲裁写入 `resolution: { by, decision, rationale, ts }`，作为签批前置条件之一。
- 不实现"agent 互相辩论"——辩论过程不是工件，裁决结论才是。

### 明确不做

- ❌ 多 agent 自由群聊 / 广播消息
- ❌ agent 之间以自然语言协商状态变更
- ❌ 由对话内容直接触发流水线状态跃迁（必须经过 gate / signoff）

---

## 7. 数据模型草案（最小）

不改造现有表；仅新增一张协作审计表（P1 起需要）：

```sql
CREATE TABLE IF NOT EXISTS collab_messages (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  workspace_id  INTEGER NOT NULL,
  project_id    TEXT,
  run_id        TEXT,
  seq           INTEGER NOT NULL,
  actor         TEXT NOT NULL,
  role          TEXT,
  kind          TEXT NOT NULL,     -- question/answer/interrupt/reject/approve/conflict
  status        TEXT,
  artifact_ref  TEXT,
  evidence_id   TEXT,
  text          TEXT NOT NULL,
  created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_collab_ws_run ON collab_messages (workspace_id, run_id, seq);
```

- `kind` 限定枚举，拒绝自由文本类型。
- PG 侧同步等价 DDL（沿用 `store_pg.py` 的幂等建表模式）。
- P0 阶段**不需要**该表（事件可由既有 run 快照重放）。

---

## 8. 风险与取舍

| 风险 | 影响 | 缓解 |
|---|---|---|
| 时间线与看板双视图状态不一致 | 用户困惑 | 强制共用 `useWorkspace`，时间线只读 |
| 问答答案看似合理但无依据 | 破坏审计诚信 | `citations` 强制非空或显式标注"无依据"；不写审计不入时间线 |
| 事件量过大导致时间线噪声 | 可用性下降 | 默认折叠 `file_produced`，按 run 分段 |
| 用户仍期待"群聊" | 期望落差 | UI 文案明确"结构化协作"，不承诺自由对话 |
| 群聊诱导用户绕过 codegen 直接要代码 | 出现第二条不可审计的代码产出路径，破坏护栏与需求注解 | 界面不提供任何代码写入通道；问答只读，改码必须回 `codegen-deploy` |
| 上下文成本随 agent 数上升 | 延迟/费用 | 单角色问答 + `context_guard` 阈值 |

**主要取舍**：放弃"演示效果更炫的自由多 agent 对话"，换取**可复现、可审计、与签批纪律一致**的协作形态。这符合产品定位，但会牺牲一部分"AI 感"。

---

## 9. 验收标准

- **P0**
  - 时间线视图与看板在**同一 run** 下步骤数、状态、产物数完全一致（以快照为准）。
  - 断线重连后时间线不重复、不丢消息（按 `runId:seq` 去重）。
  - 不新增任何 SSE 连接（复用 `useRealtimeFeed`）。
  - 现有 `pricing` / `use-workspace` 等测试全绿，看板默认行为不变。
- **P1**
  - 问答回答的每条结论都能在 `citations` 找到对应工件或证据 ID；无引用时返回 `grounded: false`。
  - 问答记录可在时间线回放，且审计表可按 `run_id` 检索。
  - demo 租户调用问答返回明确的只读提示，不产生计费副作用。
- **P2**
  - 冲突事件在存在互斥结论时必被生成；未裁决时签批被阻断。

---

## 10. 未决问题

1. `evidence_id` 与 `artifact_ref` 的解析边界：是否需要在事件产生时就写入证据链 ID，还是问答阶段回填？
2. 时间线是否需要支持"按 agent 过滤"，或只按 run 分段？
3. 冲突判定的规则来源：硬编码"互斥结论对"，还是从 `review_*` handler 的 verdict 聚合？
4. 是否需要把"发现期"（pre-spec 头脑风暴）单独做一套自由对话模式，并与交付期隔离？

---

## 11. 变更记录

| 日期 | 版本 | 说明 |
|---|---|---|
| 2026-12-13 | v0.1 | 初稿，确立"对话式外壳 + 结构化内核"，待评审 |
| 2026-12-13 | v0.2 | 修正 §2 表述：明确"写代码是价值内核、证据链是护城河"；新增"代码产出路径唯一"原则；P1 问答改为以代码为中心并加硬引用约束 |
| 2026-12-13 | v0.3 | P0/P1/P2 落地：`lib/collab-timeline.ts` 纯投影时间线；`POST/GET /workspaces/{wid}/questions` + `collab_messages`（迁移 v16）；`GET /workspaces/{wid}/conflicts` + resolve + 未裁决阻断签批（迁移 v17 payload）。P2 冲突规则取"同一 run 内 review 类步骤 pass/fail 并存"（§10 问题 3 的临时裁决） |
