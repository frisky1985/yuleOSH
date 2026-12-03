# Web UI 聚焦治理：新增治理驾驶舱 + 操作入口收敛

## Context（背景与目标)

Agents 时代 yuleOSH 的 Web UI 定位转型：**执行入口交给 Agent/CLI，信任界面留给人**。Web UI 砍掉操作功能、聚焦治理——服务审计师/QA/评审，而非操作员。已与用户确认两项决策：

1. **主战场 = legacy HTML 页面体系**（`ui/pages/` + `ui/routes/` + `api/`），不动 Next.js `frontend/`。
2. **操作功能 = 导航收敛**（不删代码、直接 URL 可访问、可回退），不物理删除。

目标产物：新增 `/governance` 治理驾驶舱，以 run 为中心聚合门禁裁决、契约合规、证据与最终报告；操作型页面从导航折叠为"开发者入口"。

## 已核实的现状（复用依据）

- 页面服务：`ui/routes/page_routes.py::serve_page()` 返回 `ui/pages/*.html`；GET 分发在 `ui/routes/handler_helpers.py::handle_get()`（`/demo`、`/pipeline-flow` 等分支在 L209-216）。
- API 注册：`api/router.py` 的 `_LAZY_HANDLERS`（L43/L93/L111），按 resource 名映射 handler。
- Session 定位：`pipeline/session.py::resolve_sessions_root()`（OSH_SESSIONS_DIR 优先，否则 `<OSH_HOME>/.osh/sessions`）；`api/artifacts.py` 已有 `_sessions_root()` / `_sessions_roots()` / `_discover_nested_session_roots()`（多根发现、缓存、run_id 防穿越），**直接复用，不另写**。
- 数据：`session.json` 含 `gate_verdict = {outcome, reason, worst_gate_status, blocking_gates, traceability}`（orchestrator.py:920 由 `classify_run_outcome()` 产出，session.py:342 持久化）、`errors`、`org_id`、`steps`；`gate-summary.json` 含 **25 个门禁（G0–G24，按数组渲染，勿硬编码 24）**；4 份 `*-contract-report.json`（contract_version / compliance=ok|partial|legacy / issues / patched_sections）。
- 既有端点复用：final-report 预览走 `/api/v1/artifacts/preview?run=...&file=final-report.md`；证据包走 `/api/v1/artifacts/evidence-pack?run=...`（勿用全局非 run 级 `/evidence/pack`）。
- `/api/v1/pipeline/runs` 是 async_runner 内存 job 视图、格式被旧消费者依赖——**不改它**。

## 改动清单

### 1. 新增 `src/yuleosh/api/governance.py`（聚合 API）
- `GET /api/v1/governance/runs`：run_id/name/status/project/created_at/updated_at/org、`gate_verdict.outcome`、`worst_gate_status`、`errors_count`，按 updated_at 倒序。复用 artifacts.py 的 roots 发现。
- `GET /api/v1/governance/runs/<run_id>`：聚合 session.json + gate-summary.json + 4 份契约报告。返回 verdict（**直接用持久化的 gate_verdict，不复制 classify_run_outcome 逻辑；缺失则显示"未判定"，绝不推断 GREEN**）、gates 数组/worst/not_run/stale/artifact_index_count、contracts[4]={available,version,compliance,issues,patched_sections}、errors、final-report/evidence-pack 的 URL。
- 容错：无根目录→200 空列表+note；坏 JSON→该项 `degraded+warnings` 不拖垮列表；缺文件→`available=false`。非法 run_id→400；不存在/跨租户→404。`@require_auth`，admin 全量、其他角色仅本 org（org_id=0 遗留数据仅 admin）。
- `api/router.py`：`_LAZY_HANDLERS` 注册 `"governance"`。

### 2. 新增 `src/yuleosh/ui/pages/governance.html`（治理驾驶舱）
- 风格对齐 `ui/pages/audit-dashboard.html`（暗色 token、header/card/table/badge、loading/empty、同源 Cookie fetch，注意解包 `data.data`）。
- 单页双栏：左 run 列表；右侧 verdict 横幅（outcome+reason+blocking_gates+traceability 覆盖率）、25 门禁状态网格、4 张契约合规卡（version/compliance/issues 数/patched_sections）、errors 列表、final-report 预览与证据包入口链接。`?run=<run_id>` 选择。
- **无任何触发/重跑/审批按钮**——纯只读治理视图。
- 页头建治理主导航（/governance、/health、/apikeys），默认收起的 `<details>开发者入口</details>` 放 /demo、/pipeline-board、/pipeline-flow、/spec-studio（原路由全部保留）。

### 3. 路由与导航收敛
- `ui/routes/handler_helpers.py`：新增受认证保护的 `/governance` 分支 → `handler._serve_page("governance.html", {})`；**不加入** `_PUBLIC_PATHS`。
- `demo.html`、`pipeline-flow.html` 页头主链接改指 `/governance`；其余两个操作页本无导航，不动。Next.js 导航不动。

### 4. 测试
- 新增 `tests/test_api_governance.py`：完整聚合、排序、四契约、空数据、缺/坏文件容错、租户隔离、非法 ID 400/404、final-report/evidence URL。
- 新增 `tests/test_ui_governance.py`：/governance 路由与认证、导航折叠、4 个操作页直接 URL 回归。
- 更新 `tests/test_api_router_ext.py` 的精确资源集合。
- 回归：`test_api_artifacts.py`、`test_sessions_root_isolation.py`、`test_coverage_phase3_lowcov.py`。

## 明确不做
- 不删操作型页面/端点；不动 `frontend/`（Next.js）；不改 `/api/v1/pipeline/runs`；不复制 verdict 判定逻辑。
- `/audit-dashboard` 现存 bug（handle_get 无分支 + JS 与 audit API 的 data.entries 结构不匹配）**另开修复项**，本期不纳入主导航。

## 实施顺序
1. governance.py 纯聚合函数 + 容错单测 → 2. router 注册 + API 合约测试 → 3. governance.html + /governance 路由 → 4. 导航收敛 + 旧 URL 回归 → 5. 聚焦测试 + UI/API 回归。

## 验证
```bash
PYTHONPATH=src python -m pytest -o addopts="" \
  tests/test_api_governance.py tests/test_ui_governance.py tests/test_api_router_ext.py \
  tests/test_api_artifacts.py tests/test_sessions_root_isolation.py tests/test_coverage_phase3_lowcov.py -q
```
端到端：以 mock 运行产物为数据源启动 UI（`OSH_SESSIONS_DIR=/workspace/.dod1/sessions-mock`），打开 `/governance` 应看到 run `cbda10cbcb62`：verdict=unverified、G2=failed（ARCH-DRIFT-HAL）、4 契约卡 compliance=legacy；操作页直接 URL 仍可访问。
