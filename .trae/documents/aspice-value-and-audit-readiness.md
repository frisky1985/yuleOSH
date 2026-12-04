# Web UI 价值首屏与 ASPICE 审核可信性改造

## Context

当前产品有较强的 fail-closed Gate、SHA256 证据包和 QA 审计基础，但首屏同时展示多套过程模型和“合规总分”，用户难以快速判断可交付性，也容易把工程健康度误解为正式 ASPICE 结论。此次改造以“真实、最新、可追溯的交付结论”为核心：首屏回答是否可交付、什么在阻塞、下一步做什么；Pipeline 收敛为过程 → Gate → Step 三层；所有标准和能力声明保持可验证边界。

不重写 `PIPELINE_STEPS`、`GATES`、CheckpointEngine 或证据链，不伪造官方 ASPICE BP/PAM 内容。没有权威原文和领域评审的部分统一标为 `custom / partial / unverified`。本轮不自动提交、推送或部署。

## 1. 统一可信的运行读模型

- 在 `src/yuleosh/pipeline/gates.py` 为每个 Gate 增加显式 `process_ids`、阶段和交付必需性元数据，继续用 `validate_gates_contract()` 保证 Gate/Step 唯一、完整、有序覆盖；禁止前端从名称猜过程。
- 在 `src/yuleosh/api/pipeline.py` 与 `src/yuleosh/ui/routes/pipeline_routes.py` 复用 `gate-summary.json` 和 `classify_run_outcome()`，输出 `processes / gates / steps / scope / mode / outcome / run_id`。保留旧 `steps/state` 字段供现有调用方使用。
- 修正 `_publish_orchestrator_checkpoint()`：整体 completed 时缺失步骤不得自动变成 PASSED；终态进度也不能掩盖未执行步骤。增加“缺步骤、部分运行、停止、重试、续跑”的回归测试。
- selected/scoped 运行明确标记 `is_partial` 和未选步骤状态；只有经过批准的裁剪项才可记 `not-applicable`，普通未选项为 `out_of_scope/not-run`。部分运行、存在 failed/stale/not-run 时均不可交付。

## 2. 首屏突出产品价值

- 扩展 `src/yuleosh/api/dashboard_v2.py`：新增项目级 `readiness`，包含 `status / deliverable / blockers / next_action / latest_run / evidence_package`；健康分与放行结论分离。
- 五维数据保留旧字段兼容，但增加 `score_status / known_weight / standard_claim`。无数据维度为 unknown；全部未知时前端不显示 0 分。SHA256 只声明完整性，不声明内容合规。
- 改造 `frontend/src/app/dashboard/page.tsx`：首屏优先显示项目/基线、可交付状态、失败/过期/未运行数量、唯一下一步和证据包入口；原五维卡改名为“工程证据健康度（审核准备参考）”，退居辅助信息。
- 移除首页静态九阶段看板及 `totalSteps=24` 等旧假设；清理引用后删除 `frontend/src/components/dashboard/pipeline-stage-board.tsx`，不得保留硬编码的“100%”“1020+ tests”。
- 同步改造 `frontend/src/app/dashboard/v-model/page.tsx` 和 `frontend/src/lib/api.ts`：统一“审核准备度/工程证据健康度”用语及 unknown 展示，避免页面各自解释 API。

## 3. Pipeline 改为过程 → Gate → Step

- 改造 `frontend/src/app/dashboard/pipeline/page.tsx` 的 `CheckpointPanel`：默认显示按过程分组的 Gate；Gate 展开后才显示真实 Step。组头显示通过/失败/过期/未运行徽标，折叠时不隐藏失败信息。
- 运行控制复用现有 `runControl` 和 `/pipeline/retry` 的 selected 能力，不另建执行引擎。主按钮根据状态提供全量/按范围运行、处理失败、续跑；部分运行显著提示“部分验证，不可交付”。
- 将阶段、Gate、Step 的术语和总步数全部改为后端读模型驱动，删除注释和 UI 中遗留的 24 步假设。
- 保留现有产出物、实时输出、运行记录和证据下载逻辑。

## 4. 项目范围与裁剪

- 新增轻量 `src/yuleosh/pipeline/scope.py`，把 `SWE / SYS_SWE / VDA / HWE / MLE / ORG / FULL_CUSTOM` 映射到过程、Gate 和 Step；项目配置存于项目内 `.osh/pipeline-scope.json`，同时适用于 Web 项目目录和 Desktop 项目。
- API 沿用 `project_dir` 的 OSH_HOME 边界校验与认证，提供范围读取/保存；裁剪必须记录理由、操作者和时间。证据检查与 QA 审计读取同一范围，不再各自默认全量。
- 首次从 UI 运行必须显式选择范围；旧 API 调用未提供范围时保留 `legacy_full` 行为并明确标记，避免静默改变既有自动化。
- `evidence/aspice_check.py`、`desktop/audit.py` 和审核包记录实际范围、裁剪依据和未覆盖过程，不把未选择解释为官方 N/A。

## 5. 标准声明与本地工作记录

- 扩展 `compliance/profile.py` 的元数据，增加 `authority / content_status / reference_version / source_note`；现有 BP/GP 全部声明为 yuleOSH 自定义裁剪，未经权威校准不得标为官方完整映射。
- 修正 HWE/MLE/VAL 等 profile 的版本与命名声明；文件名可暂时保留以兼容旧引用，但输出中必须清楚区分 ASPICE 3.1、4.0 扩展和 yuleOSH 自定义检查。
- `compliance/bp_gp_mapping.py` 消费项目实际范围，保留能力边界声明，不把自定义 GP 目录作为官方能力等级结论。
- `frontend/src/app/dashboard/traceability/page.tsx` 将 localStorage “审核”改为“本地工作标记/日志（非正式证据）”；该记录不得进入健康度、可交付性或审核包。

## 6. 扩展正式审核工作流

- 在现有 `src/yuleosh/desktop/qa.py` 上扩展，而非新建平行系统：增加过程/BP 的 N/P/L/F 内部评级、理由、证据引用、评估师、抽样项和访谈记录。
- 不符合项补充 CAPA：根因、纠正措施、责任人、期限、验证证据和复核人；关闭必须满足证据与复核要求，沿用现有签名失效和 fail-closed 状态机。
- 在对应 desktop QA API 中强制认证、RBAC 和服务端 actor；追加服务端审计事件（时间、操作者、request_id、实体、动作、前后摘要）。内容变化后旧签名失效。
- 扩展 `frontend/src/components/desktop/qa-audit-dialog.tsx`，按“BP 评级 / 抽样访谈 / 不符合项与 CAPA / 批准签名”分区；所有结论醒目标注为内部评估，不是官方认证。
- 审核包纳入上述服务端记录和范围声明；localStorage 工作日志永远不入包。未取得权威标准原文前，不宣称官方 BP 全覆盖或正式能力等级通过。

## 验证

1. 后端新增/更新测试：25 Gate 与 104 Step 契约、缺步骤不假绿、failed/stale/not-run/partial 阻塞、scope 裁剪交集、旧 API 兼容、无数据 unknown、QA 越权拒绝、CAPA 闭环、修改后签名失效、服务端审计追加。
2. 证据集成测试：ZIP 逐文件重算 SHA256，确认范围声明、BP 评级和 QA 记录入包，本地工作日志不入包。
3. 前端 Jest：首屏阻塞与下一步、unknown 不显示 0、默认 Gate 视图、折叠组失败徽标、部分运行不可交付、范围选择、QA 工作流。
4. 运行 `pytest` 相关套件、前端 `npx tsc --noEmit`、`npm run lint:ratchet`、`npx jest --runInBand` 和生产构建。
5. 浏览器验收：用临时项目分别构造无数据、失败、过期、未运行、部分运行和完整通过状态；检查 1440px/390px 首屏、Pipeline 展开、证据下载和 QA 审核闭环，保存 full-page 截图与控制台结果。
