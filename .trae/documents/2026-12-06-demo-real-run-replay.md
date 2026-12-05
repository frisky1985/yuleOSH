# Demo 真实历史运行回放实施计划

## Context

当前 `/demo` 已收敛为七阶段，但仍通过计时器推进模拟状态；构建期 `PIPELINE_STEPS` 快照只能证明步骤定义真实，不能证明 Pipeline 真正执行过。目标是用一个小型嵌入式样例产生一次 `mock_mode=false` 的完整 safety run，将同一 `run_id` 的 104 步、Gate、产物和证据包导出为静态 ReplayBundle。默认七阶段保持不变，所有状态、错误和最终结论均来自真实记录。

当前没有可复用的 `.osh/sessions/<run_id>`，环境也尚未配置 LLM 凭据；用户已选择“配置 LLM 后新跑”。缺失工具或真实执行失败时必须显式呈现，禁止 mock、伪造通过或静默放宽 Gate。

## 推荐方案：真实 run 导出为静态 ReplayBundle

线上和本地 Demo 都读取同一份静态回放包，不依赖公共后端，不新增实时 Pipeline 触发入口。回放游标只重放已记录的时间戳事件，不生成新的工程状态。

### 1. 建立可验证的回放数据契约

新增 `src/yuleosh/pipeline/replay.py`，复用：

- `PipelineSession` / `resolve_sessions_root()` 的 session 目录约定；
- `PIPELINE_STEPS` 的 key、Agent、名称和顺序；
- `gates.load_gate_summary()` 的 Gate 汇总；
- `gates.artifact_index()` / Gate 内 `artifact_hashes` 的原始哈希信息。

导出 DTO 包含：

- `schema`、`run_id`、项目名、真实状态、创建/完成时间、`gate_verdict`、源码 commit 与 spec 哈希；
- 104 个步骤的真实状态、起止时间、错误和产物引用；未执行保持 `not-run`，不得转为 completed；
- Gate 原始状态及关联 step keys；
- 产物相对 URL、大小和 SHA-256；
- 证据 ZIP 的 URL、大小和 SHA-256。

校验规则：请求 run 与 `session.json` 一致；`mock_mode` 必须为 false；步骤 key/顺序必须与导出时注册表一致；必须存在可读 Gate 汇总；产物路径必须留在本 session 内；禁止 symlink 越界。缺时间戳时仍允许静态浏览，但禁用自动播放。失败 run 可导出，页面必须显示 RED/失败，不能包装成成功。

### 2. 新增导出命令，生成静态包

新增 `scripts/export_demo_replay.py`，将指定 session 导出到 `frontend/public/demo-replay/`：

- `manifest.json`：上述统一 DTO；
- `artifacts/`：只复制允许预览的真实文档/机器证据，文件内容不改写；
- `evidence-pack.zip`：包含 manifest 和同一 run 的导出证据；
- 导出后重新读取全部文件，验证 run_id、路径封闭性、ZIP 完整性和 SHA-256。

真实 run 生成前不提交任何伪 ReplayBundle。测试使用 `tmp_path` 构造明确标注的单元测试 fixture，不作为页面默认数据。

Demo 改为读取回放 manifest 后，移除对旧模拟快照的运行时依赖，并清理不再使用的 `gen_demo_pipeline_snapshot.py`、生成 JSON、对应 package hooks 和旧快照测试；保留 `pipeline-stages.ts` 七阶段映射。

### 3. 将 Demo 改为真实记录浏览与时间线回放

新增 `frontend/src/lib/demo-replay.ts` 负责 manifest 获取、schema 校验、状态派生和真实时间线排序，更新 `frontend/src/app/demo/page.tsx`：

- 页首展示“真实历史运行回放”、`run_id`、样例项目、执行时间、源码 commit 和最终 Gate 结论；
- 七阶段卡片显示由真实步骤派生的最终状态，点击阶段查看该阶段 Gate、错误和真实产物；
- 104 步继续按需展开，逐步显示 completed/failed/skipped/not-run/stale 等真实状态；
- “播放真实记录”按 `started_at` / `completed_at` 重放，不支持时间线时隐藏播放，仅允许手动浏览；
- 明确区分“回放进度”和“本次真实 run 最终结果”；
- 将模拟提示及“查看定价”替换为“下载证据包”“查看源 spec”；
- manifest 缺失、哈希不符或产物不可读时显示明确错误，不回退到模拟动画。

产物预览使用静态相对 URL，限制文本预览大小；原文件下载和 ZIP 下载不经过前端重写。组件拆分为小型证据面板/预览组件，避免继续扩大 `page.tsx`。

### 4. 产生第一轮真实 run

代码和测试就绪后执行真实运行预检：

1. 检查真实 Provider 凭据和连通性；若仍缺失，请用户通过环境变量或 API 密钥页配置，不要求在聊天中粘贴密钥。
2. 检查并补齐可安装的 host 构建、覆盖率、静态分析、交叉编译/QEMU 工具；无法提供的硬件能力如实记录。
3. 将 `templates/gpio-led-chaser/` 复制到临时运行目录，避免真实 codegen 污染模板；该样例已有 host 可编译实现和测试。
4. 使用现有 `yuleosh pipeline run <docs/spec.md>` 执行 `safety` 全集，不使用 `--mock`、diff 裁剪或断点续跑。
5. 若因项目缺陷或工具链失败，按实际错误修复并重跑；不得为了让 Demo 变绿而降低覆盖率、安全或证据门禁。
6. 从本次输出的 `.osh/sessions/<run_id>/` 立即导出 ReplayBundle，确保页面所有数据只引用该 run。

### 5. 测试与端到端验收

后端：

- 新增 `tests/test_demo_replay.py`：拒绝 mock、跨 run、注册表不匹配、路径逃逸和缺 Gate；保留 failed/not-run 状态；验证哈希、ZIP 与 104 步映射。
- 运行相关 pipeline/gates/artifacts 回归测试及 Python 语法检查。

前端：

- 更新 `demo.test.tsx`，新增 `demo-replay` 数据/时间线测试；覆盖真实成功、失败、无时间戳、坏 manifest、阶段证据预览和 104 步下钻。
- 运行完整 Jest、`tsc --noEmit`、ESLint ratchet 和生产构建。

端到端：

- 对照真实 session 验证页面 run_id、步骤状态、Gate verdict、产物 SHA-256 和 ZIP；
- 静态服务下阻断所有 `/api/*`，确认七阶段、真实回放、产物预览和证据下载仍可用；
- Chromium 验证桌面与移动端，保存首屏、阶段证据和完整步骤截图；
- 构建产物继续检查全部 `/_next/` 与 `/yuleOSH/_next/` 资源引用。

## 本轮范围边界

不做公共实时 LLM 执行，不修改 Pipeline 为事件溯源，不新增 ASPICE 审核工作台，不调整 Gate 通过标准。完成后先提供本地及静态构建证据；提交、推送和部署仍等待用户明确指示。
