# 多智能体协同工作空间 设计文档

> 版本：v1（b1 + b2 设计合一，实现分阶段）
> 状态：待用户审阅
> 日期：2026-12-10

## 1. 背景与目标

桌面端（Electron 壳 + Next.js 前端 + Python 后端端口 18788）已有：
- 8 个角色化 agent（小明/小克/小马/小仓/Hermes/Claude/Codex/QEMU），见 `src/yuleosh/agent_registry.py`
- Agent Pipeline（69 步，每步绑定 agent；25 Gate 覆盖 47 个 ASPICE 过程域）
- 实时事件通道：`EventBus` + SSE `/api/v1/events/stream`（`since_id` 去重、退避重连、topic 过滤），见 `src/yuleosh/realtime.py` / `api/events.py`
- 前端实时基建：`useRealtimeFeed`、`realtime-store.ts`、`sse.ts`
- 长期记忆子系统（banks / observations / mental models / fused recall），双后端（SQLite + PG，`YULEOSH_DB_URL` 分派）

**缺口**：这些能力是"隐性的流水线"，桌面端没有一个把多 agent 协作**显性化、可视化、可交互**的统一空间。

**目标**：新增「多智能体协同工作空间」，分阶段交付：
- **b1**：项目级 workspace 地基 + 看板视图（一个 workspace 对应一个项目）
- **b2**：一个 workspace 聚合多个项目（总览 + 项目切换 + 分层记忆）

b1 的地基数据模型**从第一天起就为 b2 预留**，b1→b2 不破坏数据、不改表结构。

## 2. 核心概念与层级

```
Workspace  ──1:N──>  Project  ──1:N──>  Pipeline Run  ──1:N──>  Step(绑定Agent)
   │                     │
   └─ workspace bank      └─ project bank
      (跨项目共享)           (项目专属)
```

| 概念 | 定义 | 身份键 |
|---|---|---|
| Workspace | 顶层协作容器，拥有 agent 团队、共享记忆、多个项目 | `workspace.id` |
| Project | 一个工程（对应现有 `projects` 表），有自己的 spec / 产物 / run | `project.id`（现有） |
| Pipeline Run | 一次流水线执行（现有 `pipeline_runs`），补 `project_id` 关联 | `run_id` |
| Step | run 内的一步，绑定一个 agent（`STEP_AGENT_MAP`） | step key |

**b1 约束**：一个 project 属于且仅一个 workspace；一个 workspace 只有一个 project（UI 层强制，表结构不强制）。
**b2 放开**：一个 workspace 可有多个 project；一个 project 仍只属于一个 workspace（`workspace_projects.project_id` UNIQUE，保持 project 侧 1:1，避免语义混乱）。

## 3. 数据模型（双后端一致，b1 已为 b2 预留）

> 硬约束（来自经验 100026114）：项目已有多方言抽象层 `AbstractStore`（`Store` SQLite + `PostgresStore` PG）。所有新表/迁移必须在 `store.py` 和 `store_pg.py` 同步实现，`AbstractStore` 声明方法，入口层读写全走抽象层。只在一个后端建表 = 缺陷。

落在**主 store**（`yuleosh.store`），非 memory store。

### 3.1 迁移 v12：`pipeline_runs` 加 `project_id`

```sql
ALTER TABLE pipeline_runs ADD COLUMN project_id INTEGER;  -- 可空，历史数据 NULL
```
- 新建 run 时由调用方传 `project_id` 写入
- `project_id IS NULL` 的 run = 未关联项目的历史 run，所有 workspace 查询**不过滤它们**（行为不变）
- 双后端同步：`store.py` 用 SQLite `ALTER TABLE ADD COLUMN`（`try/except OperationalError: pass` 守卫，幂等，与现有 v3/v10 同模式）；`store_pg.py` 用 PG 等价（`ADD COLUMN IF NOT EXISTS` 或异常守卫）；`_MIGRATION_VERSION` 常量与 `get_migration_version` 两边对齐到 12

### 3.2 新表 `workspaces`

```sql
CREATE TABLE workspaces (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,                     -- workspace 显示名
    status          TEXT NOT NULL DEFAULT 'idle',      -- idle | running | done | failed
    active_project_id INTEGER,                         -- 当前聚焦的 project（b2 用，b1 即唯一 project）
    memory_bank_id  TEXT NOT NULL DEFAULT 'default',   -- workspace 级共享记忆库
    created_at      TEXT,
    updated_at      TEXT
);
```

### 3.3 新表 `workspace_projects`（中间表，b2 的关键预留）

```sql
CREATE TABLE workspace_projects (
    workspace_id INTEGER NOT NULL,
    project_id   INTEGER NOT NULL UNIQUE,    -- project 侧 1:1：一个 project 只属一个 workspace
    role         TEXT NOT NULL DEFAULT 'primary',  -- primary | member（b2 区分主项目）
    joined_at    TEXT,
    PRIMARY KEY (workspace_id, project_id),
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
    FOREIGN KEY (project_id) REFERENCES projects(id)
);
```

- **b1**：每个 project 首次被访问时，`get_or_create_workspace_for_project(project_id)` 自动建一个 workspace，中间表插一条 `role='primary'`。UI 不展示多项目管理。
- **b2**：放开"一个 workspace 关联多个 project"，新增"向 workspace 添加 project"的 UI/API；`role='primary'` 的是 workspace 默认聚焦项目，其余 `role='member'`。
- `project_id UNIQUE` 保证 project 侧始终 1:1，无论 b1/b2 都不变 → b1→b2 数据零迁移。

### 3.4 记忆分层（复用 memory 子系统，零新表）

- **project bank**：workspace 首次创建 project 关联时，用 `BankManager` 建专属 bank `bank_id = "project:{project_id}"`，存到 `workspace_projects` 不需要——改为存在哪？

  > 决策：project bank_id 不单独存列，按约定 `project:{project_id}` 由代码推导（与 memory 子系统现有 `bank_id` 约定一致）。`workspaces.memory_bank_id` 存的是 **workspace 级共享 bank**（b2 才有实际意义，b1 可先 = default 或 = 第一个 project 的 bank）。

- b1：project 的 agent 记忆读写走 `project:{project_id}` bank（`remember/recall` 传 `bank_id`）
- b2：recall 时先查当前 project bank，再融合 workspace bank（复用 `FusedRecall` 多 bank 能力）；跨项目共享的决策/知识写 workspace bank

### 3.5 `AbstractStore` 新增方法

```python
def ensure_workspace_for_project(self, project_id: int, name: str | None = None) -> dict: ...
def get_workspace(self, workspace_id: int) -> dict | None: ...
def get_workspace_by_project(self, project_id: int) -> dict | None: ...
def list_workspace_projects(self, workspace_id: int) -> list[dict]: ...
def add_project_to_workspace(self, workspace_id: int, project_id: int, role: str = "member") -> None: ...
def set_active_project(self, workspace_id: int, project_id: int) -> None: ...
def set_workspace_status(self, workspace_id: int, status: str) -> None: ...
```
两个后端必须全部实现；缺一个 = 未完成（写进测试断言）。

## 4. 状态层（单一数据源，b2 可扩展）

### 4.1 后端：`src/yuleosh/workspace/` 新模块

**`WorkspaceManager`**（单例，复用现有 `Store()` / `MemoryStore` 工厂）：
- `get_or_create_for_project(project_id)` → workspace + 其 projects 列表
- `get_snapshot(workspace_id)` → 组装状态：
  - workspace 元信息（id/name/status/memory_bank_id）
  - projects 列表（含每个 project 的 active run 摘要）
  - **active project** 的完整看板数据：用 `resolve_agent_for_step` 把 run 的 steps 按 agent 分组 → `columns[]`（8 列，顺序随 `AGENT_ROLES`）
- 监听 `EVENT_BUS` 的 `pipeline` topic，按 `run_id` 过滤，投影成 workspace 状态变更：
  - `stage_start` → active project 的对应 agent 列 status=running、current 推进
  - `stage_end` / `file_produced` → 列状态、artifact 更新
  - `run_done` / `checkpoint` → workspace/project status 更新，写回 `workspaces.status` / `active_project_id`

**API**（新端点，挂现有 `/api/v1`）：
- `GET /api/v1/workspaces/by-project/{project_id}` → workspace 快照（含 active project 看板数据）——首屏用
- `GET /api/v1/workspaces/{workspace_id}/projects/{project_id}` → 单个 project 的看板数据（b2 切换项目时用）
- 实时**复用**现有 `GET /api/v1/events/stream?topics=pipeline`，前端按 `run_id` 自己过滤——**不新建 SSE 通道**（避免过度设计）

### 4.2 前端：`useWorkspace` hook（单一状态源）

新建 `frontend/src/lib/use-workspace.ts`：

```ts
interface WorkspaceState {
  workspace: { id, name, status, memoryBankId, activeProjectId } | null;
  projects: WorkspaceProject[];        // b1 长度 1，b2 可多个
  columns: AgentColumn[];              // active project 的看板投影
  activeRun: { runId, steps, artifacts } | null;
  connection: "connecting" | "live" | "degraded";
  lastEventId: number;
  error: string | null;
}
```

- **初始化**：`GET /api/v1/workspaces/by-project/{projectId}` 拿快照 → 填 state
- **实时增量**：`useRealtimeFeed({ topics: ["pipeline"], onEvent })`，handler 只处理 `payload.run_id === activeRun.runId` 的事件，reducer 更新 `columns` / `activeRun`
- **b2 切换项目**：调 `GET /workspaces/{id}/projects/{pid}` 替换 `columns` + `activeRun`，SSE 过滤的 run_id 随之更新；state 其余部分（workspace/projects/connection）不变 → 切换不丢上下文
- **单一数据源硬规则**：看板、未来群聊(B)、画布(C) 都从这一个 state 读；任何视图不得自建 SSE 或自维护 step 状态（防 experience 100029353「多处管状态→切换冲突」）
- `connection` 驱动顶部横幅：live=绿色「实时」，degraded=橙色「实时断开，已回退轮询」

## 5. 看板视图（b1）

### 5.1 入口与路由
- 桌面端 `app/desktop/page.tsx` 顶部导航加「协作空间」入口；项目卡片也加入口
- 路由 `app/desktop/workspace/[projectId]/page.tsx`（Next.js 动态路由），复用现有 desktop 壳（不新建窗口）

### 5.2 看板列（从注册表派生，不硬编码）
列定义来自后端 `get_snapshot` 的 `columns[]`（基于 `resolve_agent_for_step` + `AGENT_ROLES`）。前端只渲染，不写死 agent 名/数量/顺序——以后 agent 增减前端零改动。

每列内容：
- agent 头像/名 + 角色标签
- 当前 step（进行中高亮）+ 进度
- 该 agent 已产出的 artifact 卡片（可点开看详情）
- 状态色点（idle 灰 / running 紫脉冲 / done 绿 / failed 红）

### 5.3 复用与新增
- **复用**：`useRealtimeFeed`（SSE/去重/重连/连接状态）、`pipeline-stage-board.tsx` 的视觉风格（phase accent 色卡）、现有 `poll.ts` 兜底
- **新增**：`useWorkspace` hook、`<WorkspaceKanban>`、`<AgentColumn>`、`<ArtifactCard>`
- **不复用** `PipelineStageBoard` 本体（它是写死 9 阶段的概念板，数据模型不同；仅借鉴样式）

## 6. b2 多项目设计

### 6.1 数据模型：零改动，只放开逻辑约束
b1 已建 `workspace_projects` 中间表（`project_id UNIQUE`）。b2 不新增表、不改列，只：
- 放开"一个 workspace 只能关联一个 project"的**应用层约束**
- 新增 API：`POST /api/v1/workspaces/{id}/projects`（添加已有 project）、`DELETE .../projects/{pid}`（移除，不删 project 本身）
- `active_project_id` 真正生效（b1 恒为唯一 project）

### 6.2 UI：总览 + 项目切换
workspace 页面顶部加项目切换器（tabs 或下拉）：
- **总览视图**（workspace 级）：所有 project 的状态摘要卡片（每个 project 一行：名/状态/最近 run/进度），点击下钻
- **项目看板**：选中某 project 后，显示该 project 的 agent 工位看板（与 b1 相同）
- b1 时切换器只显示 1 个项目且不可添加（UI 隐藏添加按钮），b2 显示添加入口

### 6.3 状态层扩展
`WorkspaceState.projects` 在 b2 为多元素；切换项目只替换 `columns`/`activeRun`，`workspace`/`connection` 不变（见 4.2）。

### 6.4 记忆分层（b2）
- workspace 级共享 bank（`workspaces.memory_bank_id`）：跨项目共享的决策、术语、约束
- project 级 bank（`project:{project_id}`）：项目专属
- recall 融合：当前 project bank 为主，workspace bank 为辅（复用 `FusedRecall`，传多个 `bank_id`）
- 写入路由：agent 产生的项目内事实 → project bank；显式标记"全 workspace 适用"的 → workspace bank（b2 的 UI/标记规则可后置，先在 spec 定接口）

### 6.5 作用域隔离（经验 2195887）
b2 多项目时，每个 project 的 root dir 不同。所有 agent 操作、artifact 读取、安全校验必须基于**当前选中 project 的 root**：
- 引入 `ProjectContext`（后端）/ 作用域对象，把 `project.root` 集中传递，禁止散落全局路径常量
- 目录逃逸校验（`target.relative_to(project.root)`）收紧到当前 project 根，保证多项目隔离不串读
- b1 只有一个 project 时也要走同一套 ProjectContext（避免 b2 补改时漏改）—— 即 b1 实现就用 ProjectContext 模式

## 7. 演进路线 b1 → b2（平滑，不破坏数据）

| 阶段 | 表结构 | 应用约束 | UI |
|---|---|---|---|
| b1 | 建 `workspaces` + `workspace_projects`（已含 b2 所需列） | 1 workspace : 1 project | 单项目看板，隐藏多项目入口 |
| b2 | **零改动** | 放开 1:N | 总览 + 切换 + 添加项目 + 分层记忆 |

关键点：b1 的中间表 `workspace_projects` 从第一天就按 b2 形态建（`role` 列、`active_project_id` 列都在），b1 只是 UI/逻辑不用它们。所以 b2 上线**不跑数据迁移**，历史 b1 数据直接可用。

## 8. 不变量与降级

### 不变量
- `project_id IS NULL` 的 run 不被任何 workspace 纳入（历史行为不变）
- `workspace_projects.project_id` UNIQUE：一个 project 始终只属一个 workspace（b1/b2 都成立）
- 单一状态源：前端 workspaceState 是 workspace 页面的唯一真相，所有视图共享
- 双后端一致：所有新表/迁移/方法在 SQLite 和 PG 同步实现

### 降级（非致命）
| 故障 | 行为 |
|---|---|
| SSE 断连 | 自动回退 `GET` 轮询（现有 `poll.ts`），横幅标「实时断开」；数据不丢 |
| 无 active run | 看板空状态「该项目还没有运行」+「启动流水线」入口（跳转现有启动页），不崩 |
| memory bank 读失败 | 看板正常显示 run 状态，仅记忆摘要区标「不可用」 |
| PG 未配置 | 自动走 SQLite（已有 `YULEOSH_DB_URL` 分派），行为不变 |
| project 无对应 workspace | `get_or_create` 幂等创建，不报错 |

## 9. 测试策略

### 后端（pytest，双后端各跑一遍）
- `tests/test_workspace_store.py`：
  - `workspaces` / `workspace_projects` CRUD
  - `pipeline_runs.project_id` 迁移 v12 幂等（重复跑不报错）
  - `ensure_workspace_for_project` 幂等
  - `project_id IS NULL` 的 run 不被纳入
  - b2 路径：一个 workspace 加多个 project、`project_id` UNIQUE 约束生效
  - **断言 `AbstractStore` 新方法在两个后端都有实现**（防单后端遗漏）
- `tests/test_workspace_manager.py`：
  - `get_snapshot` 按 agent 分组正确（8 列、顺序随 AGENT_ROLES）
  - SSE 事件投影 reducer：给定一串 pipeline 事件 → state 演进正确
  - b2：切换 active project 后 columns/run 替换，workspace 级状态不变

PG 测试用现有 `tests/test_memory_store_pg.py` 的模式（mock 连接 / 或 `YULEOSH_DB_URL` 真机，环境无 PG 时 skip 而非 fail）。

### 前端
- `useWorkspace` reducer 单测：初始快照 + SSE 事件序列 → state 演进、连接降级正确
- b2：切换项目时只替换 columns/activeRun，其余 state 不变
- 组件渲染：无 run 空状态、有 run 8 列渲染、active step 高亮

## 10. 不做的事（v1 范围边界）

- ❌ 不做群聊视图（B）、画布视图（C）—— 留 v2/v3，但状态层接口已预留
- ❌ 不做 agent 自由拉起 / 自定义 agent 团队 —— 先用现有注册表
- ❌ 不改现有 pipeline 执行逻辑 —— 只补 `project_id` 关联 + 事件投影
- ❌ b1 不做 workspace 级共享记忆的实际写入 —— bank 建好但 b1 不用，b2 才启用
- ❌ 不碰多租户 `org_projects` —— 桌面 workspace 绑 `projects.id`

## 11. 待确认 / 开放问题

1. ~~`project_id` 绑 `projects.id` 还是 `org_projects.id`？~~ → **已确认：`projects.id`**
2. ~~b1 还是直接 b2？~~ → **已确认：b1 先落地，b2 设计在本 spec 覆盖，实现后置**
3. workspace 的 `name` 从哪来？b1 自动用 project 名；b2 用户可改。是否需要专门的"创建 workspace"入口，还是永远从 project 隐式创建？（倾向：b1 隐式创建，b2 加显式 workspace 管理页）—— 待确认
4. b2 时一个 project 能否被移出 workspace 后加入另一个？（`project_id UNIQUE` 允许：先删旧关联再插新关联）—— 倾向允许，但需确认
