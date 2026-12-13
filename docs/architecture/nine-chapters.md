# 九章结构 — 9×9 步位预算

> 2026-12-13 · 适用范围：`yuleosh.pipeline.chapters`

## 1. 定位

流水线有三层视图，职责互不替代：

| 视图 | 载体 | 数量 | 作用 |
|---|---|---|---|
| 执行 | `PIPELINE_STEPS` | 69 步 | 真实执行、断点、重试 |
| 门禁 | `GATES` | 25 Gate | 证据判定、放行/阻断 |
| 导航 | `CHAPTERS` | 9 章 | 进度归组、步位预算 |

九章是**只读视图**：不参与步骤执行，不参与 Gate 聚合，不产生通过/失败结论。

## 2. 设计原则

1. **81 是上限，不是指标**：9×9 共 81 个步位，当前使用 69，余 12。
2. **不为凑数造步骤**：空位优于假步骤。新增能力必须先占用余位并通过契约校验。
3. **章内连续**：每章是执行顺序上的一段连续区间，不跳步。
4. **单章不超过 9 步**：与 9×9 预算同构。
5. **归一即收束**：第九章以 `final-report` 结束，把前八章证据汇成一个结论。

## 3. 九章总览

| 章 | 名 | 步数 | 起始 → 结束 | 覆盖 Gate | 余位 |
|---|---|---|---|---|---|
| 一 | 立基 | 8 | `sys-requirements` → `super-analysis` | G0、G1 | 1 |
| 二 | 明需 | 8 | `prd` → `internal-code-review` | G1、G2、G3 | 1 |
| 三 | 谋测 | 7 | `claude-review` → `c-unit-test` | G4、G5、G6 | 2 |
| 四 | 集成 | 7 | `code-review` → `fault-injection` | G7、G8 | 2 |
| 五 | 守门 | 8 | `merge-gate` → `pim3-improvement` | G9–G16 | 1 |
| 六 | 拓域 | 8 | `hwe1-requirements` → `mle4-evaluation` | G17、G18 | 1 |
| 七 | 治事 | 8 | `sup1-quality` → `man4-quality` | G19、G20 | 1 |
| 八 | 供方 | 7 | `acq1-preparation` → `sup4-joint-review` | G21、G22 | 2 |
| 九 | 归一 | 8 | `sup5-audit` → `final-report` | G22、G23、G24 | 1 |

合计：**69 步 / 81 步位，余 12**。

## 4. 章节映射明细

> `全局序` 是 `PIPELINE_STEPS` 的 1-based 序号，也是 `--from-step` 使用的步号。
> 名称中带「（生成+门禁）」的条目是已合并的确定性评审对。

### 4.1 第一章 · 立基（8 步，余 1）

职责：建立系统层基线（SYS.1–SYS.5），完成合规检查与启动分析，为需求工程提供上游输入。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 1 | `sys-requirements` | 系统需求获取 (SYS.1) | 小明 | G0 |
| 2 | `sys-architecture` | 系统架构设计 (SYS.2) | Claude | G0 |
| 3 | `sys-verification` | 系统验证规划 (SYS.3) | 小克 | G0 |
| 4 | `sys-integration` | 系统集成测试规划 (SYS.4) | 小克 | G0 |
| 5 | `sys-validation` | 系统确认 (SYS.5) | 小明 | G0 |
| 6 | `sys-req-review` | 系统需求/架构评审 (确定性门禁) | Codex | G0 |
| 7 | `spec-check` | OpenSpec 合规检查 | 小明 | G1 |
| 8 | `super-analysis` | S.U.P.E.R 启动分析 | 小明 | G1 |

边界说明：G1 从本章第 7 步开始，延续到第二章。

### 4.2 第二章 · 明需（8 步，余 1）

职责：从 PRD 到架构、实现与预审，把需求变成可审查、可部署的代码前状态。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 9 | `prd` | 产品需求分析 | Hermes | G1 |
| 10 | `prd-review` | PRD 质量审查 | 小马 | G1 |
| 11 | `architecture` | 架构设计 | Claude | G2 |
| 12 | `arch-review` | 架构审查 | Codex | G2 |
| 13 | `development` | 开发计划与代码实现 | Claude | G3 |
| 14 | `development-review` | 开发产物审查 | Codex | G3 |
| 15 | `codegen-deploy` | 代码产物部署 | 小明 | G3 |
| 16 | `internal-code-review` | 代码实现预审 | Codex | G3 |

### 4.3 第三章 · 谋测（7 步，余 2）

职责：方案评审与测试规划/生成，随后自测、独立审查与单元测试。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 17 | `claude-review` | Claude 方案评审 (外部 agent) | Claude | G4 |
| 18 | `test-planning` | 测试规划 | Claude | G5 |
| 19 | `test-case-gen` | 结构化测试用例生成 (RTM) | 小克 | G6 |
| 20 | `test-codegen` | 单元测试代码生成 (SWE.4 覆盖证据) | 小克 | G6 |
| 21 | `verify-loop` | 自测 + Codex 验证 (合并) | 小克 | G6 |
| 22 | `self-test-review` | 自测结果独立审查 | Codex | G6 |
| 23 | `c-unit-test` | C 单元测试 (Unity) | 小克 | G6 |

### 4.4 第四章 · 集成（7 步，余 2）

职责：集成审查、MISRA、集成/QEMU 验证、覆盖率、P0 安全与故障注入。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 24 | `code-review` | 集成代码审查 + 嵌入式专项 (合并超集) | Codex | G7 |
| 25 | `misra-review` | MISRA 合规审查 | 小马 | G7 |
| 26 | `integration-test` | 接口集成测试 | 小克 | G7 |
| 27 | `qemu-verify` | QEMU 仿真 + 覆盖率门禁 (合并) | 小克 | G7 |
| 28 | `coverage-review` | 测试覆盖审查 | 小马 | G7 |
| 29 | `review-critical-safety` | 关键安全异常阻塞检查 (P0 GATE) | 小明 | G8 |
| 30 | `fault-injection` | 故障注入测试 (SWE.5/SWE.6) | 小克 | G8 |

### 4.5 第五章 · 守门（8 步，余 1，合并步 6）

职责：放行前的门禁与治理 —— CM Gate、合格性、VAL.1、MAN.6/5、ACQ.4、REU.2、PIM.3。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 31 | `merge-gate` | CM Gate — KG 一致性 + 仓库管理检查 | 小仓 | G9 |
| 32 | `test-qualification` | 合格性测试 | 小明 | G10 |
| 33 | `val-validation` | 产品确认计划/报告 (VAL.1)（生成+门禁） | 小明 | G11 |
| 34 | `measurement` | 测量计划/报告 (MAN.6)（生成+门禁） | 小仓 | G12 |
| 35 | `risk-assessment` | 风险评估与登记 (MAN.5)（生成+门禁） | 小仓 | G13 |
| 36 | `acq4-monitoring` | 供应商监控 (ACQ.4)（生成+门禁） | 小仓 | G14 |
| 37 | `reu2-reuse` | 复用识别与评估 (REU.2)（生成+门禁） | 小仓 | G15 |
| 38 | `pim3-improvement` | 过程改进 (PIM.3)（生成+门禁） | 小仓 | G16 |

### 4.6 第六章 · 拓域（8 步，余 1，合并步 8）

职责：条件域 HWE.1–4 与 MLE.1–4，按客观文件信号启用；无信号即如实记录「无该域范围」。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 39 | `hwe1-requirements` | 硬件需求分析 (HWE.1)（生成+门禁） | 小仓 | G17 |
| 40 | `hwe2-design` | 硬件设计 (HWE.2)（生成+门禁） | 小仓 | G17 |
| 41 | `hwe3-implementation` | 硬件实现核对 (HWE.3)（生成+门禁） | 小仓 | G17 |
| 42 | `hwe4-verification` | 硬件验证 (HWE.4)（生成+门禁） | 小仓 | G17 |
| 43 | `mle1-requirements` | 机器学习需求分析 (MLE.1)（生成+门禁） | 小仓 | G18 |
| 44 | `mle2-approach` | 机器学习方案 (MLE.2)（生成+门禁） | 小仓 | G18 |
| 45 | `mle3-training` | 机器学习训练记录 (MLE.3)（生成+门禁） | 小仓 | G18 |
| 46 | `mle4-evaluation` | 机器学习评估 (MLE.4)（生成+门禁） | 小仓 | G18 |

### 4.7 第七章 · 治事（8 步，余 1，合并步 8）

职责：支持与管理过程 —— SUP.1/8/9/10 与 MAN.1–4。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 47 | `sup1-quality` | 质量保证计划 (SUP.1)（生成+门禁） | 小仓 | G19 |
| 48 | `sup8-config` | 配置管理与基线 (SUP.8)（生成+门禁） | 小仓 | G19 |
| 49 | `sup9-problem` | 问题与缺陷记录 (SUP.9)（生成+门禁） | 小仓 | G19 |
| 50 | `sup10-change` | 变更请求记录 (SUP.10)（生成+门禁） | 小仓 | G19 |
| 51 | `man1-charter` | 项目章程 (MAN.1)（生成+门禁） | 小仓 | G20 |
| 52 | `man2-requirements` | 需求基线与变更 (MAN.2)（生成+门禁） | 小仓 | G20 |
| 53 | `man3-project` | 项目计划与里程碑 (MAN.3)（生成+门禁） | 小仓 | G20 |
| 54 | `man4-quality` | 质量管理 (MAN.4)（生成+门禁） | 小仓 | G20 |

### 4.8 第八章 · 供方（7 步，余 2，合并步 7）

职责：采购与供方 —— ACQ.1–3、SPL.1，以及 SUP.2–4 的验证/确认/联合评审。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 55 | `acq1-preparation` | 采购准备 (ACQ.1)（生成+门禁） | 小仓 | G21 |
| 56 | `acq2-selection` | 供应商选择 (ACQ.2)（生成+门禁） | 小仓 | G21 |
| 57 | `acq3-contract` | 合同协议 (ACQ.3)（生成+门禁） | 小仓 | G21 |
| 58 | `spl1-tendering` | 供方投标 (SPL.1)（生成+门禁） | 小仓 | G21 |
| 59 | `sup2-verification` | 验证 (SUP.2)（生成+门禁） | 小仓 | G22 |
| 60 | `sup3-validation` | 确认 (SUP.3)（生成+门禁） | 小仓 | G22 |
| 61 | `sup4-joint-review` | 联合评审 (SUP.4)（生成+门禁） | 小仓 | G22 |

边界说明：G22 从本章第 59 步开始，延续到第九章。

### 4.9 第九章 · 归一（8 步，余 1，合并步 7）

职责：SUP.5–7、PIM.1–2、REU.1、SPL.2 与最终报告，收敛为发布结论。

| 全局序 | step_key | 名称 | Agent | Gate |
|---|---|---|---|---|
| 62 | `sup5-audit` | 审计 (SUP.5)（生成+门禁） | 小仓 | G22 |
| 63 | `sup6-evaluation` | 产品评价 (SUP.6)（生成+门禁） | 小仓 | G22 |
| 64 | `sup7-documentation` | 文档管理 (SUP.7)（生成+门禁） | 小仓 | G22 |
| 65 | `pim1-establishment` | 过程建立 (PIM.1)（生成+门禁） | 小仓 | G23 |
| 66 | `pim2-assessment` | 过程评估 (PIM.2)（生成+门禁） | 小仓 | G23 |
| 67 | `reu1-assets` | 复用资产管理 (REU.1)（生成+门禁） | 小仓 | G23 |
| 68 | `spl2-release` | 产品发布清单 (SPL.2)（生成+门禁） | 小仓 | G24 |
| 69 | `final-report` | 最终报告 | 小明 | G24 |

## 5. 跨章边界与合并步

### 5.1 Gate ↔ 章对应

| Gate | 步数 | 所属章 | Gate | 步数 | 所属章 |
|---|---|---|---|---|---|
| G0 | 6 | 一 | G13 | 1 | 五 |
| G1 | 4 | 一、二 | G14 | 1 | 五 |
| G2 | 2 | 二 | G15 | 1 | 五 |
| G3 | 4 | 二 | G16 | 1 | 五 |
| G4 | 1 | 三 | G17 | 4 | 六 |
| G5 | 1 | 三 | G18 | 4 | 六 |
| G6 | 5 | 三 | G19 | 4 | 七 |
| G7 | 5 | 四 | G20 | 4 | 七 |
| G8 | 2 | 四 | G21 | 4 | 八 |
| G9 | 1 | 五 | G22 | 6 | 八、九 |
| G10 | 1 | 五 | G23 | 3 | 九 |
| G11 | 1 | 五 | G24 | 2 | 九 |
| G12 | 1 | 五 | — | — | — |

### 5.2 唯一的两处跨章 Gate

| Gate | 章界位置 | 说明 |
|---|---|---|
| G1 | `super-analysis` → `prd` | 第一章收尾与第二章开篇同属需求门禁 |
| G22 | `sup4-joint-review` → `sup5-audit` | 供方验证确认与审计同属 SUP 扩展支持门禁 |

跨章不代表门禁被拆分：`GATES` 仍按原 `step_keys` 聚合，章界只是导航切分。

### 5.3 合并步分布

36 个「生成 + 确定性门禁」合并步全部落在第五至第九章：

| 章 | 五 | 六 | 七 | 八 | 九 | 合计 |
|---|---|---|---|---|---|---|
| 合并步 | 6 | 8 | 8 | 7 | 7 | 36 |

原评审 key 不再作为流水线节点，例如：

| 原评审步骤 | 现合并入 |
|---|---|
| `hwe1-review` | `hwe1-requirements` |
| `sup1-review` | `sup1-quality` |
| `man3-review` | `man3-project` |
| `spl2-review` | `spl2-release` |

完整 36 对映射以 `gates.DETERMINISTIC_GATE_PAIRS` 为准。

## 6. 契约

`validate_chapters(step_keys)` 校验四项，任一不满足即返回违规：

1. 章数恰为 9；
2. 九章连续且完整覆盖 `PIPELINE_STEPS`，无重叠、无遗漏；
3. 每章步数 ≤ 9；
4. 总步数 ≤ 81。

```python
from yuleosh.pipeline.chapters import (
    STEP_BUDGET, build_chapters, chapter_of, validate_chapters, budget,
)

validate_chapters(step_keys)   # [] 表示契约成立
budget(step_keys)              # {"used": 69, "limit": 81, "reserved": 12, ...}
chapter_of("final-report", step_keys)["name"]   # "归一"
```

## 7. 与执行层、门禁层的关系

```
PIPELINE_STEPS（69 步，顺序执行）
        │
        ├── 按 Gate 分组 ──▶ GATES（25）──▶ gate-summary.json ──▶ 放行/阻断
        │
        └── 按连续区间切分 ─▶ CHAPTERS（9 章，≤9 步/章）──▶ 进度归组/预算
```

- 执行顺序是唯一事实源；九章与 `GATES` 都是它的投影。
- 九章不改变失败语义：某章“看起来未完成”不构成门禁结论，仍以 Gate 状态为准。

## 8. 扩展规则

新增一个步骤时：

1. 先判断它属于哪个生命周期阶段，落入对应章；
2. 修改 `CHAPTER_RANGES` 的起止 key，保持章内连续；
3. 该章步数不得超过 9；
4. 总步数不得超过 81；
5. 运行 `tests/test_pipeline_chapters.py` 与 Gate 契约测试。

若目标章已满 9 步，只有两个选择：合并现有步骤，或重新划分章边界。**不允许**为容纳新步骤而突破单章上限或总预算——这正是预算存在的意义。

## 9. 非目标

- 不是门禁：九章不判定通过/失败，也不写 `gate-summary.json`。
- 不是执行单元：不参与 checkpoint、重试、缓存与 `--from-step`。
- 不是 KPI：81 不是完成度指标，当前 69 也不代表“差 12 步”。
- 不替代 ASPICE 过程域：过程域映射仍以 `GATES` 与证据链为准。

## 10. 参考

- 实现：`src/yuleosh/pipeline/chapters.py`
- 回归：`tests/test_pipeline_chapters.py`
- 门禁契约：`src/yuleosh/pipeline/gates.py`（`GATES` / `validate_gates_contract`）
- 步骤注册表：`src/yuleosh/pipeline/step_handlers/__init__.py`（`PIPELINE_STEPS`）
