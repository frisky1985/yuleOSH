# 多智能体协同工作空间 v2 设计文档（b2：多项目协同 + 分层记忆）

> 版本：v2（对应 v1 设计文档 §6「b2 多项目设计」的落地）
> 状态：待用户审阅
> 日期：2026-12-10
> 前置：v1（b1）已落地并合入 `origin/main`（`9024c9e`），数据模型从第一天起已为 b2 预留，本次**零改表、零数据迁移**。

## 1. 目标与范围

### 1.1 目标
在 v1「单项目看板」地基上，把一个 workspace 放开为**多项目协同空间**，并落地**分层记忆**的显式共享：
1. **多项目管理**：总览卡片、项目切换、添加 / 移除项目；project 始终唯一归属一个 workspace。
2. **分层记忆**：项目记忆（主）+ workspace 共享记忆（辅），分区展示来源；支持显式「共享到 workspace」。

### 1.2 硬边界（不做）
以下全部不碰，违反即视为越界：
- ❌ 不改 `orchestrator` / `async_runner` / `checkpoint` / pipeline 步骤逻辑，不新建 SSE 通道（实时仍复用 `GET /api/v1/events/stream?topics=pipeline`）。
- ❌ 不碰多租户 `org_*` / `org_projects` 与鉴权链路。
- ❌ 不改 pipeline 的记忆注入行为（`knowledge_injection` / `llm_context` 不动）；**不做 agent 自动写入共享 bank**；不做 project bank 的自动回填。
- ❌ 不做群聊、画布、自由拉起 / 自定义 agent 团队（留 v3+）。
- ❌ 不顺手清理历史样式、依赖、工具链（范围锁定，见经验 157140）。

### 1.3 与 v1 的关系
v1 设计文档 §6 已完整定义 b2 形态，本文档把它收敛为**可实现的精确契约**（接口形状、错误码、状态机、测试点），并修正 v1 spec 中与真实代码不一致之处（`project_id` 实际为 `TEXT`，无 `REFERENCES projects(id)`，桌面 project 不写主 store 的 `projects` 表）。

## 2. 数据模型（零改动，只放开应用约束）

v1 已建表，本次**不新增表、不改列、不 bump `_MIGRATION_VERSION`**（保持 12）。

```sql
-- 已存在（v12），形态从第一天起按 b2 建
workspaces(id PK, name, status, active_project_id TEXT, memory_bank_id TEXT, ...)
workspace_projects(workspace_id, project_id TEXT UNIQUE, role, joined_at, PK(workspace_id, project_id))
```

关键点：
- `workspace_projects.project_id` **UNIQUE** → project 侧始终 1:1 归属一个 workspace（v1/v2 不变量）。
- `role` 列已存在：`primary`（主项目，默认聚焦）/ `member`。
- `active_project_id` 已存在：v1 恒为唯一 project；v2 真正生效，由显式 `PUT` 切换。
- `project_id` 为 `TEXT`（桌面字符串 uuid / 云端整数 id 都兼容），store 层统一 `str()` coerce。

### 2.1 store 层唯一新增：`remove_project_from_workspace`
`AbstractStore` 声明 + `Store`(SQLite) + `PostgresStore`(PG) 同步实现：

```python
def remove_project_from_workspace(self, workspace_id: int,
                                  project_id: str | int) -> bool: ...
```
- 删除 `workspace_projects` 中 `(workspace_id, project_id)` 行；返回是否真的删了一行。
- SQLite：`DELETE ... WHERE workspace_id=? AND project_id=?`，`cursor.rowcount == 1`。
- PG：同语句 `%s` 占位，`cur.rowcount == 1`。
- **不删 project 本身**，不改 `pipeline_runs`，不动 memory bank 数据。

`add_project_to_workspace` / `set_active_project` / `get_workspace_by_project` / `list_workspace_projects` 已存在且**无需改实现**（`INSERT OR IGNORE` / `ON CONFLICT DO NOTHING` 的静默行为由 manager 层在调用前做归属校验来兜底，见 §3）。

## 3. 后端状态层（`workspace/manager.py`）

`WorkspaceManager` 新增方法（全部返回 dict 快照或抛出语义错误，由 API 层转 HTTP 码）：

### 3.1 `get_snapshot(workspace_id, project_id=None)`（扩展，纯读取）
- 现状：只取持久化的 `active_project_id` 组装 `columns`。
- v2 扩展：`project_id` 可选**纯覆盖**——传入时按该 pid 组装 `columns` / `active_run`，**不写库**；用于「查看某项目看板但不切换当前项」。
- 校验：传入的 `project_id` 若不是该 workspace 成员 → 返回 `None`（API 转 404）。
- 快照形状（与 v1 一致，仅补充语义）：
  - 顶层 `active_project_id` = **当前正在查看的 pid**（覆盖传入值或持久化值），驱动 `columns` 渲染。
  - `workspace.active_project_id` = **持久化的当前项**，驱动前端 tab 高亮「当前」标记。
  - 两者通常相等；仅在「纯查看未切换」时不等，前端据此显示「查看中（未设为当前）」。

### 3.2 `add_project(workspace_id, project_id, name=None) -> dict`
1. `existing = get_workspace_by_project(pid)`。
2. 若 `existing` 存在：
   - `existing.id == workspace_id` → 已是本 workspace 成员 → **409**（`already_member`）。
   - 否则 → 归属其它 workspace → **409**（`belongs_to_other`，带 `other_workspace_id`）。
3. 否则：`store.add_project_to_workspace(ws, pid, role="member")`；`BankManager.ensure(f"project:{pid}")`（幂等，建项目 bank 行，不写 fact）。
4. 返回 `get_snapshot(ws)`。

> project 唯一归属是不变量；任何已归属的重复加入都 409，不静默忽略（覆盖 v1 store 层 `INSERT OR IGNORE` 的隐式行为，避免前端误以为成功）。

### 3.3 `remove_project(workspace_id, project_id) -> dict`
1. 校验 pid 是成员（`list_workspace_projects` 命中），否则 **404**。
2. `removed = store.remove_project_from_workspace(ws, pid)`。
3. **若移除的是持久化 active**：确定性选新 active——
   - 剩余成员中 `role='primary'` 者优先；
   - 否则 `joined_at` 最早的那个；
   - 都没有 → `None`（workspace 暂时无 active）。
   调 `store.set_active_project(ws, new_pid_or_none)`。
4. 不删 workspace（可后续再加回）；不删该 project 的 memory bank / pipeline_runs。
5. 返回 `get_snapshot(ws)`。

### 3.4 `set_active_project(workspace_id, project_id) -> dict`
1. 校验 pid 是成员，否则 **404**（区别于 v1 的盲写）。
2. `store.set_active_project(ws, pid)`。
3. 返回 `get_snapshot(ws)`。

### 3.5 记忆（新增，读多写少，不碰注入链路）
记忆子系统已有 `bank_id` 隔离（`memory_facts.bank_id`，默认 `'default'`）与 `BankManager.ensure`。v2 立两条**约定 bank**：
- **项目记忆 bank**：`bank_id = f"project:{project_id}"`（由代码推导，不单独存列，与 v1 spec §3.4 决策一致）。
- **workspace 共享 bank**：`bank_id = f"ws:{workspace_id}"`；写入 `workspaces.memory_bank_id`。

`ensure_workspace_for_project` 在**新建 workspace 时**：`BankManager.ensure(f"ws:{ws_id}", name)` 并把 `memory_bank_id` 设为 `f"ws:{ws_id}"`（替代硬编码 `'default'`）。已存在的 v1 workspace 保留原值（其 bank 行已存在，读取正常）——不做数据回填迁移。

Manager 新增：
- `get_memory(workspace_id, project_id) -> dict`：校验 pid 是成员；返回
  ```json
  {"project": [fact...], "shared": [fact...]}
  ```
  - `project` = `MemoryStore().list_facts(bank_id=f"project:{pid}", limit=50)`
  - `shared` = `MemoryStore().list_facts(bank_id=ws.memory_bank_id, limit=50)`
  - 每个 fact 字段：`id, content, entity, category, trust, tags, source, created_at, updated_at, bank_id`。
- `add_memory(workspace_id, project_id, scope, content, entity=None, category="general", tags="") -> dict`：
  - `scope="project"` → 写 `project:{pid}` bank（先校验 pid 是成员）；
  - `scope="shared"` → 写 `ws.memory_bank_id` bank；
  - 调 `BankManager.ensure(bank)` 幂等建行后 `MemoryStore().remember(..., bank_id=bank, source="workspace-ui")`；返回新 fact。
- `share_fact(workspace_id, project_id, fact_id) -> dict`：
  - 校验 pid 是成员；读原 fact（`get_fact`）；
  - 把 `content`（+ `category`/`tags`）复制写入共享 bank，`source=f"shared:project:{pid}#{fact_id}"`，便于分区展示追溯来源；
  - 返回新共享 fact。原 fact 不动。

> 记忆读取失败（MemoryStore 异常）**非致命**：manager 捕获后该分区返回 `[]` 并记 warning；看板不受影响（沿用 v1 降级策略）。

## 4. 后端 API（`api/workspaces.py`）

挂现有 `/api/v1`（`api/router.py` lazy handler 已注册）。统一信封沿用 `json_ok` / `json_error`。

### 4.1 现有端点行为修正
| 端点 | v1 行为 | v2 行为 |
|---|---|---|
| `GET /workspaces/by-project/{pid}` | 隐式建 workspace + 返回快照 | **不变**（首屏幂等创建仍合理） |
| `GET /workspaces/{wid}/projects/{pid}` | **有隐式 set_active 副作用** | **改为纯读取**：调 `get_snapshot(wid, pid)`；pid 非成员 → 404；绝不写库 |

### 4.2 新增端点
```
POST   /workspaces/{wid}/projects                 body {project_id, name?}
DELETE /workspaces/{wid}/projects/{pid}
PUT    /workspaces/{wid}/active-project           body {project_id}
GET    /workspaces/{wid}/memory?project_id={pid}
POST   /workspaces/{wid}/memory                   body {scope, project_id?, content, entity?, category?, tags?}
POST   /workspaces/{wid}/memory/share             body {project_id, fact_id}
```

错误码约定：
- `400`：body 缺必填字段（`project_id` 空 / `scope` 非法）。
- `404`：workspace 不存在 / pid 非成员 / fact 不存在。
- `405`：方法不允许。
- `409`：`{"ok":false,"error":"project_already_member"}` 或 `{"ok":false,"error":"project_belongs_to_other","details":{"other_workspace_id":<int>}}`（`json_error` 的 dict 形把额外字段归一到 `details`，见 `api/__init__.py`；前端 `apiFetch` 遇 `ok:false` 抛错，由 action 捕获置 `error`）。

`workspace_id` 路径段为 INTEGER PK → `int()` 解析失败 → 400；`project_id` 为 TEXT → 原样保留（与 v1 一致）。

### 4.3 `AbstractStore` 具体类断言
测试继续断言 `inspect.isabstract(PostgresStore) is False`（无需 PG 实例/DSN，防单后端遗漏 `remove_project_from_workspace`）。

## 5. 前端

### 5.1 路由（不变）
仍为静态页 `/desktop/workspace/`，用 `?projectId=...` query 传参（`output: export` 无 SPA 回退，沿用 v1 决策，不新增动态路由）。workspace id 从首屏快照的 `workspace.id` 取得，后续多项目操作都用它。

### 5.2 `useWorkspace` hook 扩展
`frontend/src/lib/use-workspace.ts`：保持 `snapshotToState` / `applyWorkspaceFrame` 不变，新增 actions（全部乐观更新 + 失败回滚 / 置 `error`）：

```ts
interface UseWorkspaceResult {
  state: WorkspaceState;
  refresh: () => Promise<void>;
  // v2 新增
  selectProject: (projectId: string) => Promise<void>;   // PUT active-project
  viewProject: (projectId: string) => Promise<void>;     // GET pure（不切持久化 active）
  addProject: (projectId: string, name?: string) => Promise<void>;  // POST
  removeProject: (projectId: string) => Promise<void>;  // DELETE
}
```
- `selectProject` / `addProject` / `removeProject` 成功后用返回快照整体替换 state（`snapshotToState`），保证与后端一致，不手搓局部 reducer。
- `viewProject` 仅替换 `columns` / `activeRun` / 顶层 `activeProjectId`，保留 `workspace.activeProjectId`（持久化）不动。SSE 过滤始终跟随 `state.activeRun.runId`（即当前展示的 run）——查看 pid2 时只响应 pid2 的 run 事件，其它 run（含持久化 active）的事件被忽略，互不串台；`selectProject` 切回持久化项后恢复其事件流。
- reducer 单测覆盖：切换项目后 `columns`/`activeRun` 替换、`workspace` 其余字段不变；移除最后一个项目后 `activeProjectId` 变 null。

### 5.3 新增 `useWorkspaceMemory` hook
`frontend/src/lib/use-workspace-memory.ts`（与 `useWorkspace` 解耦，单独可测）：
```ts
interface UseWorkspaceMemoryResult {
  project: MemoryFact[];
  shared: MemoryFact[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  addMemory: (scope: "project"|"shared", content: string, opts?) => Promise<void>;
  shareFact: (factId: number) => Promise<void>;  // project → shared
}
```
- `GET /workspaces/{wid}/memory?project_id={pid}` 拉取；`project` 随当前查看项目切换而重新拉取，`shared` 与具体项目无关但随 workspace 刷新。
- 空态：`project` 为空时显示「运行流水线或手动添加后，项目记忆会在此积累」（诚实：v2 不做 agent 自动写入，见 §1.2）。

### 5.4 新增组件（`frontend/src/components/workspace/`）
- `workspace-overview.tsx`：总览卡片网格，每个 project 一张卡（名 / 角色标记 primary / 状态色点 / 最近 run 摘要）；点击 → `selectProject`；当前项高亮。
- `project-manager.tsx`：项目管理面板——列出成员 + 「移除」按钮（primary 可移除？允许，但移除后确定性切到下一个，见 §3.3）+「添加项目」输入（输入 projectId / 从工程列表选）。
- `memory-panel.tsx`：记忆分区面板——上下两区「本项目记忆」/「共享记忆」，每条 fact 卡片；项目 fact 有「共享到 workspace」按钮（`shareFact`）；两区各有「+ 添加」输入（`addMemory`）。
- 全部复用现有深色主题样式，不引入新依赖。

### 5.5 页面装配（`app/desktop/workspace/page.tsx`）
v1 已渲染 `<WorkspaceKanban>`；v2 在其上方加 `<WorkspaceOverview>` + 侧边 `<ProjectManager>`，下方加 `<MemoryPanel>`。布局用现有 flex/grid，不新引入布局库。

## 6. 测试策略

### 6.1 后端（pytest，`-o addopts=""`，全局 python3 无 pytest-cov/randomly）
扩展现有文件，不新建：
- `tests/test_workspace_store.py`：
  - `remove_project_from_workspace`：删除存在行 → True；删除不存在 → False；双后端一致。
  - `PostgresStore` 为具体类（`inspect.isabstract is False`）——防遗漏新方法。
- `tests/test_workspace_manager.py`：
  - `add_project`：新成员成功；已属本 workspace → 409 `already_member`；已属其它 → 409 `belongs_to_other`。
  - `remove_project`：非成员 → 404；移除 active → 确定性切到 primary / 首个 / null 三分支。
  - `set_active_project`：非成员 → 404；成员 → 持久化切换。
  - `get_snapshot(wid, pid)` 纯覆盖：传入非成员 → None；传入成员 → columns 为该项目且不写库（断言 `active_project_id` 持久化值未变）。
  - `get_memory` / `add_memory` / `share_fact`：分区读写正确，`source` 追溯标记正确；读取异常降级为空。
- `tests/test_workspace_api.py`：
  - `GET /workspaces/{wid}/projects/{pid}` 纯读取：连续两次 GET 不改变持久化 active（断言 DB `active_project_id` 未变）。
  - POST/DELETE/PUT 全路径 + 409/404/400 分支。
  - 记忆端点 200 + 错误分支。

> 5 个预存在 collection 错误的测试文件（`test_alpha01_full_flow.py` 等，缺 bcrypt/jwt）与 v2 无关，忽略，不纳入本次验证数字。

### 6.2 前端（jest + RTL）
- `use-workspace.test.ts`：补 `selectProject`/`viewProject`/`addProject`/`removeProject` 的 reducer 与 fetch 断言；`viewProject` 不改持久化 active。
- 新建 `use-workspace-memory.test.ts`：分区拉取 / addMemory / shareFact / 空态。
- 新建 `workspace-overview.test.tsx`、`project-manager.test.tsx`、`memory-panel.test.tsx`：渲染与交互（mock `fetch`）。
- 全量 `npx tsc --noEmit` + `npx jest` + `npm run build`（`cwd` 必须显式 `/workspace/frontend`，见经验坑点）。

## 7. 不变量与降级

### 不变量
- `workspace_projects.project_id` UNIQUE → 一个 project 始终只属一个 workspace（任何重复加入 409）。
- 双后端一致：`remove_project_from_workspace` 在 SQLite + PG 同步实现。
- 单一状态源：workspace 页面所有视图仍只读 `useWorkspace` 一份 state（看板 / 总览 / 项目管理共享），不新建 SSE。
- v2 不改表结构、不 bump 迁移版本 → 与 v1 数据零冲突，可灰度上线。

### 降级（非致命）
| 故障 | 行为 |
|---|---|
| SSE 断连 | 沿用 v1：回退轮询、横幅标「实时断开」，看板不崩 |
| 查看非当前项目 | 该项目看板跟随其自身 run 事件更新；其它 run 事件被忽略，不串台；切回持久化项后恢复 |
| 记忆读取失败 | 记忆面板该分区显示空 + 「不可用」，看板不受影响 |
| workspace 无项目（全移除） | `activeProjectId=null`，看板空态「请添加项目」，不崩 |
| PG 未配置 | 自动走 SQLite（`YULEOSH_DB_URL` 分派），行为不变 |

## 8. 不做的事（v2 范围边界，再强调）
- ❌ 不改 pipeline 记忆注入（`FusedRecall` 多 bank 融合留 v3）；v2 只做**分区展示 + 显式写**。
- ❌ 不做 agent 自动写入 project/shared bank；project bank v2 由用户显式添加或 v3 流水线接入后积累。
- ❌ 不做 project bank 的历史数据回填 / 迁移。
- ❌ 不做 workspace 的创建 / 重命名 / 删除管理页（仍由 project 隐式创建）。
- ❌ 不做群聊 / 画布 / 自由 agent。

## 9. 交付物清单
1. 后端：`store_interface.py` +1 抽象方法；`store.py` / `store_pg.py` 各 +1 实现；`workspace/manager.py` 扩展 + 记忆方法；`api/workspaces.py` 端点扩展。
2. 前端：`use-workspace.ts` 扩展 actions；新增 `use-workspace-memory.ts`；新增 3 个组件；`page.tsx` 装配。
3. 测试：后端 3 文件增补 + 前端 1 文件增补 + 3 新组件测试。
4. 文档：本 spec + 实现计划 `docs/workspace-collab-v2-plan.md`。
5. 验证：后端相关测试全绿 + `tsc --noEmit` + `jest`（≥305 存量 + 新增）+ `npm run build` 成功。
6. 提交：功能分支规范 commit（targeted `git add`，不 `-A`）→ cherry-pick 到 `main` → 复跑校验 → 推 `origin/main` → 切回功能分支。

## 10. 待确认（合并为一次审阅）
1. 重复加入 project **一律 409**（含已属本 workspace）是否符合预期？还是「已属本 workspace → 200 幂等」更友好？（当前 spec 取一律 409，以强制「唯一归属」语义可观测。）
2. `role='primary'` 的 project 是否允许移除？（当前 spec：允许，移除后确定性切到下一个；若禁止移除 primary，请告知。）
3. 记忆面板「本项目记忆」v2 起始为空（因不做 agent 自动写入）是否可接受？还是 v2 也要把 pipeline 现有 `default` bank 的事实按某种规则归入项目记忆？（当前 spec：保持空 + 引导，避免把全局事实误标为单项目记忆。）
