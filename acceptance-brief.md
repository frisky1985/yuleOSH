# yuleOSH「门禁通过率」看板卡片 — 一页验收要点

- 阶段：团队协作第 1 阶段（产品经理）
- 仓库：`yuleOSH`（当前工作区 `/workspace/yuleOSH-jsbcp367`）
- 目标：在 Next.js 看板「合规总览」区新增一张「门禁通过率」小卡片
- 范围：只做分析与验收定义；本文所有结论均来自实际代码阅读，未能确认处集中列在第 5 节

---

## 1. 主链路与关键数据结构（已核实）

**spec（输入，不参与通过率计算）**
- `src/yuleosh/spec/validate.py` 解析 OpenSpec 风格 Markdown，产出 `SpecDocument`：
  `requirements[{name, shall[], should[], may[], reason, req_id, level, parent, status}]`
  + `scenarios[{name, given[], when[], then[]}]`（[validate.py#L48-L118](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/spec/validate.py#L48-L118)）。
- 仓库内 spec 样例在 `specs/modules/*.md`、`specs/submodules/*.md`。

**pipeline 门禁（指标的唯一真源）**
- 编排层 `GATES` 共 **25 门 G0–G24**，每项 `{gate, name, step_keys[], advisory?}`；执行层 `PIPELINE_STEPS` 为 104 个子步骤（[gates.py#L61-L267](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/gates.py#L61-L267)）。
- 门状态 = 门内子步骤**最差**状态（worst-wins），优先级 `failed > stale > not-run > retry > warning > skipped > passed`（[gates.py#L269-L279](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/gates.py#L269-L279)、`_worst_status` L323-L353）。空状态列表 → `not-run`（fail-closed）。
- 运行结束写 `<session_dir>/gate-summary.json`（[orchestrator.py#L1155-L1163](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/orchestrator.py#L1155-L1163) → [gates.py#L766-L882](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/gates.py#L766-L882)），schema = `gate-summary-v1`，关键字段：
  `gates[{gate, name, status, step_keys, advisory, artifact_hashes?}]`、`worst_gate_status`（**只统计非 advisory 的硬门禁**）、`not_run_gates`、`stale_gates`、`artifact_index`。

**证据包（消费产物，不吃门禁状态）**
- `src/yuleosh/evidence/pack.py` 四阶段（prepare→reports→pack）产出合规 ZIP（[pack.py#L161-L206](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/evidence/pack.py#L161-L206)）。
- `audit-manifest.json` 由 `evidence/manifest.py` 生成，只是**文件清单**（`path/size_bytes/sha256/content_type/description/required`，[manifest.py#L164-L185](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/evidence/manifest.py#L164-L185)），**不含任何门禁状态**。
- ⚠️ 另有「证据链门禁」`evidence/chain.py` 的 `gates`（`G-REQ/G-CODE/G-TEST/G-REVIEW/G-CI` + `E-CHAIN-*`，状态 `PASS/FAIL/WARNING`，[chain.py#L749-L772](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/evidence/chain.py#L749-L772)）。**这是另一套门禁语义，与 25 门 G0–G24 不可混用、不可互换。**

**数据流一句话**：spec(Markdown) → pipeline 104 子步骤 → `<session_dir>/session.json` + `gate-summary.json` + 各步骤产物 JSON → 证据链/证据包（只消费产物与摘要，不回写门禁状态）。

---

## 2. 指标口径与数据源（建议开发按此实现）

**指标定义**
```
门禁通过率 = passed 的硬门数 / 硬门总数 × 100%   （保留 1 位小数）
```
- 门域：25 门 G0–G24；`advisory: true`（当前仅 G4 `claude-review`）**不计入分子与分母**。
- 分母必须由 `gates[].advisory` **动态计算**（当前应为 24），**禁止硬编码 25 或 24**。
- 分子只认 `status === "passed"`；`skipped / stale / not-run / retry / warning / failed` 一律计为「未通过」（与 `GATE_STATUS_ORDER` 的 fail-closed 语义保持一致）。
- 作用域：**最近一次 pipeline run**，即最新一份 `gate-summary.json` 所代表的 session；全局口径，**不按项目、不按时间窗口**。理由：卡片挂在「合规总览（五维加权）」卡内，该卡本身是全局座舱数据，`/api/v1/dashboard-v2/overview` 无 project 维度。

**推荐数据源（方案 B：零后端改动）**
- `GET /api/v1/dashboard/swe-status` → 响应中的 `gates[]`（[dashboard.py#L446-L457](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/api/dashboard.py#L446-L457) → `_load_gates_summary` 读 `$OSH_HOME/.osh/sessions/*/gate-summary.json` 的最后一份，[dashboard.py#L488-L508](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/api/dashboard.py#L488-L508)）。
- 该数组已含 25 门的 `gate/name/status/advisory`，前端纯函数聚合即可，**不新增接口、不改后端契约**。看板页面当前已加载该接口并持有 `sweData`，卡片可复用同一份数据，无需新增请求。

**明确不建议的数据源**
- `/api/v1/desktop/projects/{id}/quality-gates`（[quality_gates.py#L288-L321](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/api/desktop_domains/quality_gates.py#L288-L321)）：结构最好（`latest_run.gates / worst_gate_status / not_run_gates / stale_gates`），但 ① 其 `project_id` 是桌面 workspace 目录名（[workspace.py#L68](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/desktop/workspace.py#L68)），看板 `selectedProject` 来自 store 项目列表（`/api/v1/dashboard/projects`），两者不是同一命名空间，直接传会 404；② 该分支 GET 未做用户校验（[projects.py#L212-L214](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/api/desktop_domains/projects.py#L212-L214)）。
- `/api/v1/pipeline/stats`（[async_runner.py#L657-L667](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/async_runner.py#L657-L667)）：只统计进程内 job 的 passed/failed，不是门禁。
- `evidence/chain.py` 的 `gates_pass/(gates_pass+gates_fail)`（[chain.py#L1420-L1422](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/evidence/chain.py#L1420-L1422)）：分母会丢掉 `WARNING` 行，口径不适用。

**已知风险（必须在实现中处理）**
- `swe-status` 命中 `audit-manifest.json` 的 `swe_status` 分支时会**提前返回、不包含 `gates` 字段**（[dashboard.py#L430-L437](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/api/dashboard.py#L430-L437) → `_build_swe_from_manifest` 返回体仅 5 个键，[dashboard.py#L1503-L1509](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/api/dashboard.py#L1503-L1509)）。因此 `gates` 缺失是**正常可能发生**的状态，卡片必须按空态处理，**绝不能默认 0% 或 100%**。

---

## 3. 看板现状与接入点

- 页面：`frontend/src/app/dashboard/page.tsx`（单文件大页面，client component）。
- 目标区域：`perspective === "manage"` 分支下「合规总览（五维加权）」Card 内现有的「一行 4 个小指标卡」栅格（[page.tsx#L1513-L1561](file:///workspace/yuleOSH-jsbcp367/frontend/src/app/dashboard/page.tsx#L1513-L1561)，`grid-cols-2 md:grid-cols-4`，现有：代码覆盖率 / 测试通过率 / MISRA 违规 / 活跃流水线）。
- 既有可复用数据：`sweData`（state 定义 [page.tsx#L691](file:///workspace/yuleOSH-jsbcp367/frontend/src/app/dashboard/page.tsx#L691)，取数 `loadSWE` → `getSWEStatus` [page.tsx#L804-L815](file:///workspace/yuleOSH-jsbcp367/frontend/src/app/dashboard/page.tsx#L804-L815)）；`gates` 已在下游被 `SysLayerSection` 渲染成徽标（[page.tsx#L1898](file:///workspace/yuleOSH-jsbcp367/frontend/src/app/dashboard/page.tsx#L1898)、[sys-layer.tsx#L84-L106](file:///workspace/yuleOSH-jsbcp367/frontend/src/components/dashboard/sys-layer.tsx#L84-L106)）。
- 组件建议：新建 `frontend/src/components/dashboard/gate-pass-rate-card.tsx`，与 `swe-card.tsx` / `sys-layer.tsx` 同目录同风格（`"use client"` + `Card/CardContent` + Tailwind `border-[#1e293b] bg-[#111827]`）；把聚合逻辑抽成导出的纯函数 `computeGatePassRate(gates)`，**不要**把计算塞进 `page.tsx`。
- 数据通道（仅当将来改走后端字段时才需要）：`frontend/src/lib/api-fetch.ts`（same-origin cookie、`{ok,data}` 解包、401 跳登录）、`frontend/src/lib/api.ts#L1009` `getDashboardOverview`。
- 刷新机制：跟随现有 `loadSWE` 的触发点（切换项目 / 切页签，[page.tsx#L968-L989](file:///workspace/yuleOSH-jsbcp367/frontend/src/app/dashboard/page.tsx#L968-L989)）。页面**没有**数据轮询（唯一的 `setInterval` 在 L410，只驱动时间显示）。**不要求**为卡片新增轮询。

---

## 4. 验收要点（DoD）

**指标与展示**
1. 主数值形如 `91.7%`，保留 1 位小数。
2. 副文案必须写清口径：`最近一次运行 · 硬门禁 24 门`（数字来自实际计算），避免被读成「全部 25 门」或「本项目的全部历史」。
3. 明细行给出 `通过 22 / 24`，空间允许再给 `未运行 N · 证据过期 N`。
4. advisory 门（G4）不参与计算但不得隐形：明细或 tooltip 注明「不含咨询性门禁 G4」。
5. 颜色阈值**沿用**页面既有 `complianceScoreColor`（[page.tsx#L218-L222](file:///workspace/yuleOSH-jsbcp367/frontend/src/app/dashboard/page.tsx#L218-L222)）：≥80 `#10b981` / ≥60 `#faad14` / <60 `#ff4d4f`，**禁止另立阈值**。
6. 自洽性：卡片分子（passed 数）必须与同屏「门禁状态 (Gates)」徽标中 `通过` 的数量一致。

**加载 / 空 / 错误**
7. 加载中：与「合规总览」卡一致（`Loader2` 旋转 + 文案），**不得先渲染 0%**。
8. 空态：`gates` 缺失 / 非数组 / 长度为 0 → 数值位显示 `—`，文案「暂无门禁证据（未运行流水线或接口未返回门禁数据）」，并提供跳转/说明入口。
9. 错误态：`swe-status` 失败 → 「门禁数据加载失败」+ 重试按钮（复用 `loadSWE`）；不得抛未捕获异常、不得导致整页空白。
10. 卡片在 `gates` 缺失而 `sys_status` 存在时仍应正常渲染（`SysLayerSection` 当前会整块返回 null，见 [sys-layer.tsx#L44-L46](file:///workspace/yuleOSH-jsbcp367/frontend/src/components/dashboard/sys-layer.tsx#L44-L46)，卡片不得依赖它）。

**刷新与权限/租户**
11. 刷新：切换项目、切回 `manage` 视角、点击重试均需重新取数并更新卡片。
12. 认证：`swe-status` 走 `@require_auth`；本地 `AUTH_DISABLED` 模式注入 dev 用户放行（[middleware.py#L143-L147](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/api/middleware.py#L143-L147)），两种模式都要正常显示。
13. 租户：`_load_gates_summary` 直接读 `<OSH_HOME>/.osh/sessions`，**未按 org 过滤**。验收要求：卡片口径文案必须是「全局最近一次运行」，并在代码注释中写明「本指标当前未做租户隔离」；若产品要求按租户，另开后端任务，不在本次范围。
14. 数据目录：`resolve_sessions_root()` 支持 `OSH_SESSIONS_DIR` 覆盖（[session.py#L64-L83](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/session.py#L64-L83)），而 `_load_gates_summary` 未遵循该变量。README/注释需标注此限制，避免运维改目录后卡片恒为空。

**测试要求**
15. 新增 `frontend/src/__tests__/gate-pass-rate-card.test.tsx`（jest + RTL，`testMatch` 见 [jest.config.ts#L14](file:///workspace/yuleOSH-jsbcp367/frontend/jest.config.ts#L14)），参考 [quality-gates-dialog.test.tsx](file:///workspace/yuleOSH-jsbcp367/frontend/src/__tests__/quality-gates-dialog.test.tsx) 的 mock fetch + RTL 写法。至少覆盖：全 passed→100%；含 `failed/skipped/stale/not-run` 均计未通过；advisory 被排除；`gates` 为空→空态；加载态；请求失败→错误态+重试。
16. 纯函数 `computeGatePassRate` 需独立单测（不依赖 DOM），覆盖：空数组、全 advisory、status 大小写/空串、分母为 0 时不产生 `NaN`。
17. 回归命令：`cd frontend && npm test`、`npm run lint:ratchet`（不得新增告警，基线见 `.eslint-ratchet.json`）。
18. 若最终选择改后端（新增字段）：必须补 pytest 用例，并跑 `pytest tests/test_gate_summary_hash.py tests/test_step_handlers_init_deep.py`。

**不得破坏的既有契约**
19. `len(GATES) == 25` 被 3 处测试断言：[test_process_coverage.py#L34](file:///workspace/yuleOSH-jsbcp367/tests/test_process_coverage.py#L34)、[test_step_handlers_init_deep.py#L189](file:///workspace/yuleOSH-jsbcp367/tests/test_step_handlers_init_deep.py#L189)、[test_remaining_domains.py#L211](file:///workspace/yuleOSH-jsbcp367/tests/test_remaining_domains.py#L211)；且 `GATES ↔ PIPELINE_STEPS` 全覆盖/无重复/无悬挂/顺序一致由 `validate_gates_contract` 守护（[gates.py#L26-L31](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/gates.py#L26-L31)）。
20. `gate-summary.json` 的 `schema: gate-summary-v1` 及字段名被 [replay.py#L227](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/replay.py#L227)、[consistency.py#L61-L96](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/cli/commands/consistency.py#L61-L96) 消费，**不得改名或删字段**。
21. `swe-status` 与 `dashboard-v2/overview` 的响应只允许**新增**字段，不得改变既有字段语义（前端类型见 [page.tsx#L111-L122](file:///workspace/yuleOSH-jsbcp367/frontend/src/app/dashboard/page.tsx#L111-L122)、[api.ts#L977-L988](file:///workspace/yuleOSH-jsbcp367/frontend/src/lib/api.ts#L977-L988)）。
22. 不得把「25 门 pipeline 门禁」与「证据链 gates（PASS/FAIL）」混算或互相换算；不得复用 chain 的 donut 口径。
23. 不改 `SysLayerSection` 与「合规总览」卡现有 4 张小指标卡的 DOM 结构与文案；新增卡片另起一行（保持 `md:grid-cols-4`），避免影响既有视觉与 e2e。

---

## 5. 不确定点（需开发/架构确认，勿擅自决定）

- **U1 口径是否要按项目**：若产品希望「本项目的门禁通过率」，必须改走 `quality-gates` 接口，并先解决 store 项目 id ↔ 桌面 workspace 目录名的映射，否则 404。本brief默认全局口径。
- **U2 `swe-status` 的 `gates` 字段条件性缺失**是否算缺陷、是否本次一并修（属后端改动，需评审 + 单测）。
- **U3 是否要时间窗口口径**（如最近 N 次 run 的通过率）：`gate-summary.json` 是单次 run 快照，`session_prune` 会清理会话（仅永久保留 `session.json`/`gate-summary.json`，[session_prune.py#L61](file:///workspace/yuleOSH-jsbcp367/src/yuleosh/pipeline/session_prune.py#L61)），跨 run 聚合需另建索引，本次不做。
- **U4 未执行门是否计入分母**：本条建议计入（fail-closed，与引擎语义一致）。若产品要「只统计已执行门」，需改口径并同步文案与测试。
- **U5** 卡片放置位置最终由设计与前端确定：本次按「合规总览卡内、4 卡之后另起一行」给出验收假设，若改放他处（如 SWE 卡旁）需重新确认作用域是否仍为全局。
