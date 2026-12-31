# 「门禁通过率」看板卡片 — 开发说明（第 2 阶段）

- 仓库：`yuleOSH`，工作区 `/workspace/yuleOSH-hm8dy846`
- 分支：`trae/agent-4450ea9ff79a440b`（未提交、未推送；工作树改动见下）
- 结论：**零后端改动**，只新增 1 个前端组件 + 1 个测试文件，并对 `dashboard/page.tsx` 做 3 处最小接入改动。

---

## 1. 改动文件

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `frontend/src/components/dashboard/gate-pass-rate-card.tsx` | 新增（203 行） | `computeGatePassRate` 纯函数 + `GatePassRateCard` 组件（加载 / 空 / 错误 / 正常四态） |
| `frontend/src/__tests__/gate-pass-rate-card.test.tsx` | 新增（222 行） | 6 例纯函数单测 + 8 例组件测试，共 14 例 |
| `frontend/src/app/dashboard/page.tsx` | 修改（+19 / -1） | ① import 卡片；② 新增 `sweError` state；③ `loadSWE` 记录错误；④「合规总览」卡内 4 小卡之后另起一行渲染 |

未改动：任何 Python 后端代码、`SysLayerSection`、既有 4 张小指标卡的 DOM 与文案、`lib/api.ts` 类型、`gate-summary-v1` 相关任何文件。

---

## 2. 验收要点 ↔ 实际代码核对结果

逐条对读 `acceptance.md` 与仓库实际代码，**未发现实质性冲突**，只有 4 处需要在实现时做取舍的差异，均已按「以实际代码为准」处理：

1. **路径差异**：acceptance 第 4 行写的仓库是 `/workspace/yuleOSH-jsbcp367`，实际工作区是 `/workspace/yuleOSH-hm8dy846`；正文引用的行号（`sweData` L691、`complianceScoreColor` L218-L222、4 小卡栅格、`sys-layer.tsx` L44-L46）与当前代码一致，说明只是工作区路径不同，非代码版本差异。
2. **`loadSWE` 没有独立错误态**（acceptance 第 9 条要求错误态可重试）：实际 `loadSWE` 失败只写全局 `setError`，卡片无法区分「门禁数据加载失败」与其它错误。故新增 `sweError` state（`page.tsx` L693-L695、L807-L821），保留原 `setError` 行为不变。
3. **卡片外壳样式**（acceptance 第 3 条建议 `Card/CardContent` + `border-[#1e293b] bg-[#111827]`）：实际「合规总览」卡内 4 张小指标卡是裸 `div` + `rounded-xl border border-[#1e293b] bg-[#0a0e17] p-3`。验收第 23 条又要求新卡「另起一行（保持 md:grid-cols-4）」与既有小卡同排对齐。**取舍：沿用 4 小卡的样式**（`bg-[#0a0e17]`），以保证同屏视觉一致；`swe-card.tsx`/`sys-layer.tsx` 的 `Card` 风格是整块卡片，与小指标卡不同层级。
4. **`gates` 条件性缺失已核实**：`_build_swe_from_manifest` 返回体只有 5 个键（`dashboard.py` L1503-L1509），无 `gates`/`sys_status`；`_dashboard_swe_status` 走 manifest 分支时直接提前 return（L430-L437）。卡片按空态处理，不兜底 0%/100%。

另外核实（与 acceptance 一致，未改动）：
- `_load_gates_summary`（`dashboard.py` L488-L508）确实直接读 `<OSH_HOME>/.osh/sessions/*/gate-summary.json` 的最后一份：**未按 org 过滤**、**未遵循 `OSH_SESSIONS_DIR`** → 已在组件文件头注释中写明这两条限制与「全局最近一次运行」口径（acceptance 第 13/14 条）。
- `GATES` 侧静态校验：`len(GATES)=25`、`advisory=['G4']`、硬门 24、`validate_gates_contract` 违规项为空（见第 3 节命令）。

---

## 3. 实现要点

- **口径**：`passed 的硬门数 / 硬门总数`；`advisory === true` 的门既不进分子也不进分母，分母由 `gates[]` 动态计算（无 25/24 硬编码）。状态归一为 `trim().toLowerCase()` 并把 `not_run` 视为 `not-run`；只有 `passed` 计入分子，其余（`failed/skipped/stale/not-run/retry/warning` 与空串）一律计未通过（fail-closed）。
- **百分比**：`Math.round(passed / total * 1000) / 10`，渲染 `.toFixed(1)` → `91.7%`；分母为 0 时 `percent = null`，不产生 `NaN`/`Infinity`。
- **展示**：主数值 + 「最近一次运行 · 硬门禁 24 门」（数字来自实际计算）+ 「通过 22 / 24」+「未运行 N · 证据过期 N」+「不含咨询性门禁 G4」（advisory 门编号动态取，全无 advisory 时显示「无咨询性门禁」）。
- **颜色**：`≥80 #10b981 / ≥60 #faad14 / <60 #ff4d4f`，与 `page.tsx` 的 `complianceScoreColor` 阈值完全一致（该函数在 `page.tsx` 内未导出，为避免组件反向 import 页面模块，卡片内以同名阈值本地实现并加注释；属于已知的阈值重复点，见第 6 节）。
- **四态**：`loading` → `Loader2` 旋转 +「加载门禁数据...」（不渲染数值）；`error` → 「门禁数据加载失败」+ 错误详情 + 重试按钮（回调 `loadSWE(selectedProject)`）；`gates` 缺失/非数组/空数组 → `—` +「暂无门禁证据（未运行流水线或接口未返回门禁数据）」+ 可展开「说明」入口；正常 → 数值与明细。
- **接入位置**：`page.tsx`「合规总览（五维加权）」卡 `CardContent` 内、4 小卡栅格之后，`<div className="grid grid-cols-1 md:grid-cols-4 gap-3 mt-3">` 另起一行，卡片占 1 列。放在既有条件分支之外，因此 `v2Overview` 为空/加载中也照常渲染（不依赖 `SysLayerSection`、不依赖五维数据）。
- **刷新**：复用现有 `loadSWE` 触发点（切换项目、切回 `manage`、重试），未新增轮询。
- **认证/租户**：未新增请求，沿用 `swe-status` 既有认证；本指标当前未做租户隔离（已在注释与文案中体现「全局最近一次运行」）。

---

## 4. 命令与结果（均为本机实际执行）

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `cd frontend && npm ci --no-audit --no-fund` | ✅ `added 965 packages in 30s`（原工作区无 `node_modules`） |
| 2 | `npx jest src/__tests__/gate-pass-rate-card.test.tsx` | ✅ `Test Suites: 1 passed`，`Tests: 14 passed, 14 total` |
| 3 | `npm test`（全量 jest） | ✅ `Test Suites: 50 passed, 50 total`，`Tests: 405 passed, 405 total`，`Time: 10.608 s` |
| 4 | `npm run lint:ratchet` | ✅ `ESLint ratchet passed（2 个存量文件，2 errors / 0 warnings；新文件须为 0）` |
| 5 | `npx tsc --noEmit` | ✅ 无输出（0 error） |
| 6 | `npm run build` | ✅ 构建成功，30 个页面；`meta CSP injected into 30 pages`、`[mirror] _next -> yuleOSH/_next` |
| 7 | `grep -ro "门禁通过率" --include=*.html frontend/out` | ✅ 命中 `frontend/out/dashboard/index.html`；该静态快照中卡片为**空态**（`—` + 暂无门禁证据），未出现 0%/100% |
| 8 | `PYTHONPATH=src python3 …`（AST 读 `PIPELINE_STEPS` + 导入 `GATES`，跑 `validate_gates_contract`） | ✅ `len(GATES) = 25`、`len(PIPELINE_STEPS) = 104`、`contract violations = []`、`advisory = ['G4']`、`hard gates = 24` |
| 9 | `git status --short` | ✅ 仅 3 个预期文件：`M page.tsx`、`?? gate-pass-rate-card.tsx`、`?? gate-pass-rate-card.test.tsx`（`frontend/out/` 被 gitignore） |

未执行（环境/范围原因，非失败）：
- `pytest tests/test_process_coverage.py tests/test_step_handlers_init_deep.py tests/test_remaining_domains.py`：本机未安装 pytest 及后端依赖（`import pytest` 与 `cryptography` 均缺失），且本次**零后端改动**，故改用第 8 条的静态契约校验代替；`len(GATES)==25`、`validate_gates_contract` 均通过，`git status` 可证后端文件未被改动。
- `npm run test:e2e`（playwright）：需要 running 后端与浏览器环境，未在本次范围内启动。

---

## 5. 补丁使用方式

```bash
# 在仓库根目录执行（patch 内路径为 a/frontend/... 相对仓库根）
git apply /home/trae/yuleosh-gate-card/change.patch
```

补丁由 `git add -N` + `git diff HEAD` 生成，含 2 个新增文件；已用 `git apply --check -R` 反向校验通过（即补丁与当前工作树一致、可正反向应用）。

---

## 6. 遗留问题与未决点

1. **U1 口径是否按项目**：本实现为全局口径（复用 `swe-status` 的 `gates[]`）。若产品要「本项目」，必须改走 `quality-gates` 接口，并先解决 store 项目 id ↔ 桌面 workspace 目录名映射（否则 404），属新任务。
2. **U2 `gates` 条件性缺失**：`swe-status` 命中 `audit-manifest` 分支时不返回 `gates`，本卡片已按空态兜底，但根因仍在后端。是否修（补齐 `gates`）需评审，本次未动后端契约。
3. **U3 时间窗口口径**：`gate-summary.json` 是单次 run 快照，跨 run 聚合需另建索引，本次不做。
4. **U4 未执行门计入分母**：本实现按 fail-closed 计入分母（`not-run` 计未通过，另在明细里单列「未运行 N」）。若产品要「只统计已执行门」，需改口径并同步文案与测试。
5. **U5 位置**：按 acceptance 假设放在「合规总览」卡内、4 小卡之后另起一行；该行只有 1 张卡，右侧 3 列为空。若设计要它与 4 小卡合成 5 列/或移到 SWE 卡旁，需重新确认作用域。
6. **阈值重复定义**：卡片内 `gateRateColor` 与 `page.tsx` 的 `complianceScoreColor` 阈值相同但代码重复。后续若要抽公共工具（如 `lib/score-color.ts`），会牵动 `page.tsx` 多处调用，本次刻意未做（避免无关重构）。
7. **`gates` 只在 `manage` 视角可见**（卡片挂在管理视角的合规总览卡内），工程视角不展示；与 acceptance 假设一致。
8. **无项目时**：`selectedProject` 为空时 `loadSWE` 不会触发，卡片按空态展示（不是永久 loading）；此举为有意选择，避免无项目时卡在加载态。
9. **静态快照仅为初始态**：`frontend/out/dashboard/index.html` 是 SSR 首帧（无项目、无 gates），只验证了「不伪造 0%/100%」，不代表真实数据渲染；真实数据渲染由 14 例 jest（含 100%、83.3%、空态、错误态）覆盖。
