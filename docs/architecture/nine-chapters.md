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

## 3. 九章映射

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

> 章边界按执行顺序切分，Gate 边界可以跨章（如 G1 横跨一、二章，G22 横跨八、九章）。这是刻意的：章是导航，Gate 是判定，两者不强行对齐。

## 4. 契约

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

## 5. 与执行层、门禁层的关系

```
PIPELINE_STEPS（69 步，顺序执行）
        │
        ├── 按 Gate 分组 ──▶ GATES（25）──▶ gate-summary.json ──▶ 放行/阻断
        │
        └── 按连续区间切分 ─▶ CHAPTERS（9 章，≤9 步/章）──▶ 进度归组/预算
```

- 执行顺序是唯一事实源；九章与 GATES 都是它的投影。
- 九章不改变失败语义：某章“看起来未完成”不构成门禁结论，仍以 Gate 状态为准。

## 6. 扩展规则

新增一个步骤时：

1. 先判断它属于哪个生命周期阶段，落入对应章；
2. 修改 `CHAPTER_RANGES` 的起止 key，保持章内连续；
3. 该章步数不得超过 9；
4. 总步数不得超过 81；
5. 运行 `tests/test_pipeline_chapters.py` 与 Gate 契约测试。

若目标章已满 9 步，只有两个选择：合并现有步骤，或重新划分章边界。**不允许**为容纳新步骤而突破单章上限或总预算——这正是预算存在的意义。

## 7. 非目标

- 不是门禁：九章不判定通过/失败，也不写 `gate-summary.json`。
- 不是执行单元：不参与 checkpoint、重试、缓存与 `--from-step`。
- 不是 KPI：81 不是完成度指标，当前 69 也不代表“差 12 步”。
- 不替代 ASPICE 过程域：过程域映射仍以 `GATES` 与证据链为准。

## 8. 参考

- 实现：`src/yuleosh/pipeline/chapters.py`
- 回归：`tests/test_pipeline_chapters.py`
- 门禁契约：`src/yuleosh/pipeline/gates.py`（`GATES` / `validate_gates_contract`）
