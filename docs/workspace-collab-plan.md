# 多智能体协同工作空间 · b1 实现计划 + 验收清单

> 依据：[workspace-collab-design.md](file:///workspace/docs/workspace-collab-design.md)（已确认）
> 范围：**b1**（项目级地基 + 看板视图）。b2 设计已在 spec 覆盖，实现后置。
> 开放问题默认决策：①workspace b1 隐式自动创建，b2 加显式管理页；②b2 允许 project 跨 workspace 迁移（`project_id UNIQUE` 支持删旧插新）。

## 验收清单（Definition of Done）—— 与 spec 逐条映射

| # | 验收点（可观察） | spec 条目 | 验证方式 |
|---|---|---|---|
| A1 | `pipeline_runs` 存在 `project_id` 列；迁移重复执行不报错 | §3.1 | pytest 迁移幂等测试 + PRAGMA 断言 |
| A2 | `workspaces` / `workspace_projects` 表存在；`workspace_projects.project_id` UNIQUE | §3.2/3.3 | pytest 表结构断言 |
| A3 | `store.py`（SQLite）与 `store_pg.py`（PG）同步实现迁移 v12 + workspace 方法；`AbstractStore` 声明方法两边都有 | §3 硬约束 | pytest 断言两后端方法存在；PG 无环境时 skip |
| A4 | `get_or_create_for_project(pid)` 幂等：同 project 只建一个 workspace，中间表一条 `role=primary` | §3.3 | pytest |
| A5 | `project_id IS NULL` 的历史 run 不被 workspace 纳入 | §3.1/8 | pytest |
| A6 | `get_snapshot` 返回 8 个 agent 列（顺序随 `AGENT_ROLES`），active run 的 steps 按 `resolve_agent_for_step` 正确分组 | §4.1/5.2 | pytest 给定 mock run → 断言列数与分组 |
| A7 | `GET /api/v1/workspaces/by-project/{pid}` 返回 200 + 快照 JSON（含 columns） | §4.1 | curl / pytest API |
| A8 | 看板首屏无 active run 时显示空状态 + 「启动流水线」入口，不崩 | §5/8 | 前端渲染测试 / 手测 |
| A9 | `useWorkspace` 首屏 GET 快照 + SSE `pipeline` 事件 reducer 更新 columns；连接断降级标横幅 | §4.2 | jest reducer 测试 |
| A10 | 看板渲染 8 列、active step 高亮、artifact 卡片可点开 | §5.2 | 前端渲染测试 + build 通过 |
| A11 | 全量回归绿：`tests/test_memory_*.py` + 新增 workspace 测试 + 前端 `npm test` + `next build` 不报错 | §9 | 命令行 |
| A12 | 行为不变：未关联 project 的旧路径（无 workspace 调用）一切如常 | §8 | 现有测试全绿即证 |

## 文件结构

**后端（新建）：**
- `src/yuleosh/workspace/__init__.py` — 包导出
- `src/yuleosh/workspace/manager.py` — `WorkspaceManager`（get_or_create / get_snapshot / 事件投影）
- `src/yuleosh/api/workspaces.py` — API handler `handle_workspaces`

**后端（修改）：**
- `src/yuleosh/store.py` — 迁移 v12 + workspace 表/方法（SQLite）
- `src/yuleosh/store_pg.py` — 迁移 v12 + 同方法（PG）
- `src/yuleosh/store_interface.py` — `AbstractStore` 声明新方法
- `src/yuleosh/api/router.py` — 注册 `workspaces` lazy handler
- pipeline run 创建处 — 传入 `project_id`（可用时）

**前端（新建）：**
- `frontend/src/lib/use-workspace.ts` — hook + 类型（单一状态源）
- `frontend/src/components/workspace/workspace-kanban.tsx`
- `frontend/src/components/workspace/agent-column.tsx`
- `frontend/src/components/workspace/artifact-card.tsx`
- `frontend/src/app/desktop/workspace/[projectId]/page.tsx` — 路由页

**前端（修改）：**
- `frontend/src/app/desktop/page.tsx`（或其导航）— 加「协作空间」入口

**测试（新建）：**
- `tests/test_workspace_store.py` — SQLite + 双后端一致性断言
- `tests/test_workspace_store_pg.py` — PG（无环境 skip）
- `tests/test_workspace_manager.py` — snapshot 分组 + reducer
- `tests/test_workspace_api.py` — 端点
- 前端 jest：`use-workspace` reducer + 组件渲染

---

## Task 1：store.py 迁移 v12（SQLite 地基）

**Files:** Modify `src/yuleosh/store.py`; Test `tests/test_workspace_store.py`

- [ ] 写失败测试：断言 `pipeline_runs` 有 `project_id` 列、`workspaces`/`workspace_projects` 表存在、`workspace_projects.project_id` UNIQUE、迁移重复跑不抛异常
- [ ] 实现：`_MIGRATION_VERSION` 11→12；`_init_db` 加 `CREATE TABLE IF NOT EXISTS workspaces` / `workspace_projects`（idempotent）；新增 `_run_migration_v12()`：`ALTER TABLE pipeline_runs ADD COLUMN project_id INTEGER` 用 `try/except OperationalError: pass` 守卫；在 `_migrate` 加 `if version < 12: self._run_migration_v12()`
- [ ] 实现 store 层 workspace 方法：`ensure_workspace_for_project` / `get_workspace` / `get_workspace_by_project` / `list_workspace_projects` / `add_project_to_workspace` / `set_active_project` / `set_workspace_status`
- [ ] 跑测试通过
- [ ] 暂不 commit（与 Task 2/3 合并提交，保持双后端一致）

## Task 2：store_pg.py 镜像迁移 v12（PG 地基）

**Files:** Modify `src/yuleosh/store_pg.py`

- [ ] 镜像 Task 1：`_MIGRATION_VERSION`→12；同表 CREATE（PG 语法）；`ALTER TABLE pipeline_runs ADD COLUMN IF NOT EXISTS project_id INTEGER`；同 workspace 方法实现
- [ ] 无 PG 环境时：`tests/test_workspace_store_pg.py` skip，但代码必须存在且通过语法检查（`python -c import`）
- [ ] 验证 `python3 -c "import yuleosh.store_pg"` 不报错

## Task 3：AbstractStore 声明 + 双后端一致性断言

**Files:** Modify `src/yuleosh/store_interface.py`; Test `tests/test_workspace_store.py`

- [ ] 在 `AbstractStore` 声明 7 个 workspace 抽象方法
- [ ] 测试断言：`Store()` 与 `PostgresStore`（可实例化时）实例都具备这些方法（`hasattr` / `inspect`），防单后端遗漏

## Task 4：WorkspaceManager（状态层后端）

**Files:** Create `src/yuleosh/workspace/{__init__,manager}.py`; Test `tests/test_workspace_manager.py`

- [ ] 写失败测试：给定一个 mock run（steps 含不同 agent），`get_snapshot` 返回 8 列、分组正确；`project_id=NULL` 的 run 不出现
- [ ] 实现 `WorkspaceManager`：
  - `get_or_create_for_project(project_id, name=None)`：查 `get_workspace_by_project`，无则建 workspace + 中间表 `role=primary` + `set_active_project`
  - `get_snapshot(workspace_id)`：取 workspace + projects；对 active project，取其最新 run 的 steps，用 `resolve_agent_for_step` 按 agent 分组（顺序 `AGENT_ROLES`），输出 `columns[]`
  - 事件投影：监听 `EVENT_BUS` `pipeline` topic（`subscribe`），按 run_id 过滤，更新内存列状态 + 写回 `workspaces.status`/`active_project_id`（非致命，异常吞掉记日志）
- [ ] 跑测试通过

## Task 5：API 端点 + 路由注册

**Files:** Create `src/yuleosh/api/workspaces.py`; Modify `src/yuleosh/api/router.py`; Test `tests/test_workspace_api.py`

- [ ] 实现 `handle_workspaces(method, path_tail, body, query, handler)`：
  - `GET by-project/{pid}` → `WorkspaceManager.get_or_create_for_project(pid)` 后 `get_snapshot` → `json_ok`
  - `GET {wid}/projects/{pid}` → 单 project 看板数据（b2 预留，b1 等同 active）
- [ ] `router.py` `_LAZY_HANDLERS` 加 `"workspaces": ("yuleosh.api.workspaces", "handle_workspaces")`
- [ ] 测试：构造请求 → 200 + JSON 含 `columns`（8 列）

## Task 6：pipeline run 写入 project_id

**Files:** Modify pipeline run 创建处（desktop trigger / pipeline api）

- [ ] 定位 `INSERT INTO pipeline_runs` / `save_pipeline_run` 调用方，在已知 project 时传入 `project_id`（desktop 触发点有 project 上下文）
- [ ] 保持 `project_id` 默认可空：无 project 上下文的旧调用不破坏（传 None）
- [ ] 测试：新建 run 时 project_id 被写入；旧调用路径仍工作

## Task 7：前端 useWorkspace hook（单一状态源）

**Files:** Create `frontend/src/lib/use-workspace.ts`; Test jest

- [ ] 定义 `WorkspaceState` 类型（workspace/projects/columns/activeRun/connection/lastEventId/error）
- [ ] 实现：`GET /api/v1/workspaces/by-project/{projectId}` 初始化；`useRealtimeFeed({topics:["pipeline"]})` reducer 过滤 `run_id` 更新 columns；连接状态横幅驱动
- [ ] jest 测试：给定快照 + 事件序列 → state 演进；断连 → connection=degraded

## Task 8：前端看板组件

**Files:** Create `frontend/src/components/workspace/{workspace-kanban,agent-column,artifact-card}.tsx`; Test jest

- [ ] `AgentColumn`：agent 名/角色/状态色点/current step 高亮/artifact 卡片列表
- [ ] `ArtifactCard`：标题 + 类型，点击展开详情（b1 先显示路径/大小，可跳转现有产物查看）
- [ ] `WorkspaceKanban`：消费 `useWorkspace` state，渲染 8 列；无 run 空状态 + 启动入口
- [ ] 视觉风格借鉴 `pipeline-stage-board.tsx` 的 accent 色卡
- [ ] jest 渲染测试：8 列渲染、active 高亮、空状态

## Task 9：路由页 + 导航入口

**Files:** Create `frontend/src/app/desktop/workspace/[projectId]/page.tsx`; Modify desktop 导航

- [ ] 路由页取 `projectId`，渲染 `<WorkspaceKanban projectId={...} />`
- [ ] 桌面主导航 / 项目卡片加「协作空间」入口链接到该路由
- [ ] `cd frontend && npm run build` 通过（不破坏现有构建）

## Task 10：全量回归 + 提交 + 验收交付

- [ ] 后端：`cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_*.py tests/test_memory_*.py -q` 全绿
- [ ] 前端：`cd frontend && npm test` + `npm run build` 通过
- [ ] 验收清单 A1–A12 逐条核对
- [ ] 提交功能分支（规范消息 + Co-authored-by）
- [ ] 呈现验收报告，待用户确认后 cherry-pick 到 main（按既定发布流程）

## 自检（plan vs spec）

- spec §3 数据模型 → Task 1/2/3 覆盖（双后端、迁移 v12、中间表、记忆 bank 推导）
- spec §4 状态层 → Task 4（后端 manager）+ Task 7（前端 hook）覆盖
- spec §5 看板 → Task 8/9 覆盖
- spec §8 不变量/降级 → A5（NULL run 排除）、A8（空状态）、A9（降级）覆盖
- spec §9 测试 → 各 Task 测试 + Task 10 全量回归覆盖
- spec §10 不做的事 → b2/群聊/画布均未纳入，符合
- 无占位符；类型/方法名前后一致（`get_snapshot`、`columns`、`ensure_workspace_for_project`）
