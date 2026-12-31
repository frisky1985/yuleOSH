# 「门禁通过率」看板卡片 — 开发说明（第 3 阶段：审查修复）

- 仓库：`yuleOSH`，工作区 `/workspace/yuleOSH-hm8dy846`
- 分支：`trae/agent-4450ea9ff79a440b`（未提交、未推送）
- 本轮输入：代码审查结论「需修改」（无阻断项，3 个重要问题 P1/P2/P3 + 若干低风险打磨）
- 结论：3 个重要问题已全部修复；**首次出现后端改动**（`swe-status` 的 manifest 分支补 `gates`/`sys_status`，只加字段）；卡片侧 6 项打磨已完成；`len(GATES)==25`、`PIPELINE_STEPS=104`、`gate-summary-v1` 契约未动。

---

## 1. 改动文件（相对任务基线 `2dd7b0e`）

| 文件 | 类型 | 本轮变化 |
| --- | --- | --- |
| `frontend/src/components/dashboard/gate-pass-rate-card.tsx` | 新增 | P1 文案、P3 tooltip、两种空态、`role="status"`/`aria-live`/`aria-label`、删除未用的 `advisoryCount` |
| `frontend/src/__tests__/gate-pass-rate-card.test.tsx` | 新增 | 14 → **19 例**（补审查要求的所有缺口） |
| `frontend/src/app/dashboard/page.tsx` | 修改 | 栅格 `grid-cols-2 md:grid-cols-4`；清空项目时不再透出残留 `sweError`；注释改口径 |
| `src/yuleosh/api/dashboard.py` | 修改（+12/-2） | **P2**：`swe-status` 的 manifest 分支补 `sys_status` / `gates`（只加字段） |
| `tests/test_api_dashboard_unit.py` | 修改（+56） | 补 3 个 pytest：两分支都含 `gates`、无快照时 `gates==[]` |

未改动：`SysLayerSection`、既有 4 张小指标卡的 DOM/文案、`lib/api.ts` 类型、`gates.py`（25 门）、`gate-summary.json` 的 schema 与字段、`_load_gates_summary` 的排序逻辑。

---

## 2. 三个重要问题的处理

### P1 文案与后端实现不符（已修）

- 事实：`_load_gates_summary` 取 `sorted(sess_dir.glob("*/gate-summary.json"))[-1]`，而 session 目录名是随机 hex，**不是时间序**。
- 处理：卡片文案改为「**全局 · 最近可读的运行快照 · 硬门禁 24 门**」；组件头注释同步写明「目录名是随机 hex、不是时间序，所以只能称『最近可读的运行快照』」。
- **未改后端排序**（按审查要求）。

### P2 主路径不返回 gates（已修，唯一后端改动）

- 位置：`src/yuleosh/api/dashboard.py` `_dashboard_swe_status` 的 manifest 分支。
- 做法：调用 `_build_swe_from_manifest(swe_data)` 后，对返回体 `data` 用 `setdefault` 补 `sys_status` / `gates`（两处读取本身异常安全，读不到分别是 `{}` / `[]`）。`_build_swe_from_manifest` 的签名与返回值未变，既有 `swe` / `overall_pct` / `completed_count` / `total_count` / `note` 语义不变 → 只新增字段。
- 契约保护：未触碰 `GATES`、`PIPELINE_STEPS`、`gate-summary-v1` 的 schema/字段名。
- 新 pytest（`tests/test_api_dashboard_unit.py::TestSweStatus`）：
  - `test_manifest_branch_includes_gates_and_sys_status`：manifest 分支既含 `gates`（含 advisory 标记）也含 `sys_status`，且 `overall_pct`/`note` 不变；
  - `test_mock_fallback_includes_gates`：mock 分支（无 manifest）同样含 `gates`；
  - `test_no_gate_summary_yields_empty_gates`：无任何 gate-summary 时 `gates == []`（不是缺键），`sys_status` 仍在。

### P3 与同屏 Gates 徽标不自洽（按产品折中处理）

- 不改 `SysLayerSection`（徽标仍渲染全部 25 门）。
- 卡片保留「不含咨询性门禁 G4」明示；`title` tooltip 写明：「G4 为咨询性门禁，不计入本卡片的分子与分母；同屏『门禁状态 (Gates)』徽标含全部 25 门（含 G4），两处数量不同属预期」；无 advisory 时 tooltip 改为「本次快照无咨询性门禁；同屏徽标与本卡片口径一致」。测试用 `toHaveAttribute("title", stringContaining("含全部 25 门"))` 锁定。

---

## 3. 打磨项

1. **空态区分两种文案**：
   - `gates` 缺失/非数组/空数组 → 「暂无门禁证据（未运行流水线或接口未返回门禁数据）」；
   - 有 `gates` 但 `total === 0`（仅 advisory 门）→ 「仅咨询性门禁，无硬门可统计」。
2. **补「全局」字样**：口径行首加「全局 ·」，空态「说明」里也写明「口径为全局，不按项目、不按时间窗口」，避免被读成本项目。
3. **移动端栅格**：新行改为 `grid grid-cols-2 md:grid-cols-4 gap-3 mt-3`，与同排 4 小卡一致。
4. **可访问性**：loading / error / 空态 / 数值均加 `role="status"` + `aria-live="polite"`；百分比加 `aria-label="全局门禁通过率 91.7%，硬门禁通过 22 / 24"`。
5. **清空/切换项目重置 `sweError`**：切换项目由 `loadSWE` 开头 `setSweError(null)` 覆盖；清空项目（`selectedProject === ""`）改为**不透出错误**——JSX 传 `error={selectedProject ? sweError : null}`。
   - 说明：最初写在 effect 的 `if (!selectedProject)` 分支里 `setSweError(null)`，触发 `react-hooks/set-state-in-effect` **error**（本项目 ratchet 要求新文件 0 告警），故改成「派生传参」方案，语义等价且不引入新告警。
6. **删除未使用的 `advisoryCount`**：`GatePassRate` 接口与返回值中去掉；advisory 信息统一用 `advisoryGates: string[]`。

---

## 4. 测试与命令结果（均为实际执行）

### 前端

| # | 命令 | 结果 |
| --- | --- | --- |
| 1 | `npx jest src/__tests__/gate-pass-rate-card.test.tsx` | ✅ `Tests: 19 passed, 19 total` |
| 2 | `npm test`（全量） | ✅ `Test Suites: 50 passed, 50 total`，`Tests: 410 passed, 410 total`，`Time: 9.414 s` |
| 3 | `npm run lint:ratchet` | ✅ `ESLint ratchet passed（2 个存量文件，2 errors / 0 warnings；新文件须为 0）` |
| 4 | `npx tsc --noEmit` | ✅ 无输出（0 error） |
| 5 | `npm run build` | ✅ 成功，30 页；`meta CSP injected into 30 pages`、`[mirror] _next -> yuleOSH/_next` |
| 6 | `grep -o "暂无门禁证据" frontend/out/dashboard/index.html` | ✅ 命中 1 次（SSR 首帧无项目 → 空态，未出现 0%/100%） |

新增/扩展的 19 例覆盖（对应审查第 5 条）：
`gates` 非数组、`advisory` 字段缺失（视为硬门）、`not_run` 下划线（归一后计入未运行）、`0%` 合法值（渲染 `0.0%` 而非空态）、仅 advisory 的专属空态文案、四态优先级（loading > error > 数值 > 空态）、`onRetry` 缺省时点击不抛异常；另有 100%、83.3%、75%/50% 阈值色、22/24=91.7、空数组/undefined/null、advisory 排除与 tooltip。

### 后端 pytest

依赖安装（环境原本没有 Python 测试环境）：

```bash
python3 -m venv /tmp/oshvenv
/tmp/oshvenv/bin/pip install -q -e .            # 见下方说明
/tmp/oshvenv/bin/pip install -q pytest pytest-cov pytest-randomly
```

> `pip install -e ".[dev]"` **失败**：dev extra 里的 `pgserver>=0.1.4` 在 PyPI 上没有适配 Python 3.13 的发行版（`No matching distribution found`）。故改为安装运行时依赖 + 单独装 pytest 家族。

| # | 命令 | 结果 |
| --- | --- | --- |
| 7 | `pytest tests/test_api_dashboard_unit.py -q -p no:randomly` | ✅ `78 passed in 21.85s`（含新增 3 例） |
| 8 | `pytest tests/test_process_coverage.py tests/test_step_handlers_init_deep.py tests/test_remaining_domains.py tests/test_gate_summary_hash.py -q -p no:randomly --no-cov` | ✅ `100 passed, 1 skipped in 2.02s` |
| 9 | AST 静态校验 `GATES` 契约 | ✅ `len(GATES)=25`、`len(PIPELINE_STEPS)=104`、`contract violations=[]`、`advisory=['G4']`、硬门 24 |

未执行：`npm run test:e2e`（playwright，需启动后端与浏览器环境）；全量 pytest（本任务只跑受影响的 dashboard 单测 + 门禁契约 4 个文件）。

---

## 5. 补丁基线说明（重要）

本轮开始时，协作平台已自动把第 1 阶段的改动提交为 `f30d3ff feat: update workspace`（3 个前端文件），并把交付副本提交为 `f836814`（`gate-card/`）。因此：

- `change.patch` 以**任务起始基线 `2dd7b0e`** 为基准生成（`git diff 2dd7b0e -- <5 个文件路径>`），这样补丁**自包含**、含 2 个新增文件，可直接应用到未含本卡片的仓库；
- 已校验：`git worktree add /tmp/osh-verify 2dd7b0e` → `git apply --check` 通过 → 实际 `git apply` 后 5 个文件与当前工作区**逐字节一致**，临时工作树已删除；
- 若你只想拿「本轮审查修复」的增量（相对当前 `HEAD=f836814`），用：
  `git diff HEAD -- frontend/src/app/dashboard/page.tsx frontend/src/components/dashboard/gate-pass-rate-card.tsx frontend/src/__tests__/gate-pass-rate-card.test.tsx src/yuleosh/api/dashboard.py tests/test_api_dashboard_unit.py`
- 应用方式（在仓库根目录）：`git apply /home/trae/yuleosh-gate-card/change.patch`

补丁规模：5 个文件，674 行（新增 `change.patch` 行数），其中 2 个 `new file mode`。

---

## 6. 遗留问题

1. **P3 的根因仍在**：徽标（25 门，含 G4）与卡片（24 硬门）数量差异靠文案/tooltip 说明，属本轮产品折中；若要彻底一致，需产品决定是给徽标加 advisory 标识，还是卡片改为「24/25」双计数（涉及 `SysLayerSection`，本轮明确不动）。
2. **`_load_gates_summary` 取的是「目录名排序最后一份」**，不是时间序；文案已诚实表述为「最近可读的运行快照」，但若要真正的「最近一次 run」，需要后端按 `generated_at`/mtime 选择（属后端改动，需要单独评审）。
3. **租户隔离**：`_load_gates_summary` 直接读 `<OSH_HOME>/.osh/sessions`，未按 org 过滤；卡片已标「全局」。
4. **`OSH_SESSIONS_DIR` 未遵循**：运维改会话目录后 `gates` 恒为空（卡片按空态处理，不伪造数值）。
5. **U1 是否按项目口径**、**U3 是否时间窗口口径**：均需产品决策，不在本次范围。
6. **阈值重复**：卡片内 `gateRateColor` 与 `page.tsx` 的 `complianceScoreColor` 阈值相同但代码重复；抽公共工具会牵动 `page.tsx` 多处调用，本轮未做。
7. **页面级集成测试**：按审查要求由测试工程师后续补充（本卡片的四态与优先级已由 19 例组件/纯函数测试覆盖）。
8. **`gates` 语义边界**：「25 门 pipeline 门禁」与「证据链 gates（PASS/FAIL）」仍是两套口径，本卡片只用前者，未混算。
