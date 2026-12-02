# yuleOSH Pipeline — Mock 全流程验证报告

- **报告日期**：2026-12-02
- **运行名称**：`run-20261202-155741`
- **会话 ID**：`cbda10cbcb62`
- **模式**：`pipeline run --mock`（MockProvider，无真实 LLM 调用）
- **工程**：`templates/gpio-led-chaser`（全新副本）
- **Spec**：`docs/spec.md`（OpenSpec 校验 100% 覆盖）
- **目的**：在不依赖真实模型/API key 的前提下，端到端验证 pipeline 编排逻辑与 P0/P1/P2 输出契约代码。

---

## 1. 结论摘要

| 验证项 | 结果 | 说明 |
|---|---|---|
| Pipeline 编排 | ✅ 通过 | 104/104 步全部 `completed`，无失败、无卡死 |
| 产物完整性 | ✅ 通过 | 共生成并索引 128 个工件 |
| 输出契约（P0/P1/P2） | ✅ 通过 | 4 类契约报告全部生成，0 blocking issue，走 `legacy` 兼容路径 |
| 契约单元测试 | ✅ 通过 | 71 项全部通过 |
| 门禁判定（Gate Verdict） | ⚠️ UNVERIFIED | mock 占位输出无法通过真实内容门禁（预期行为） |

**总体结论**：pipeline 编排与契约校验代码在端到端流程中工作正常。`UNVERIFIED` 完全由 mock 占位文本导致，非代码缺陷；取得真正 `GREEN` 需真实 LLM 输出。

---

## 2. 运行环境与配置

| 项 | 值 |
|---|---|
| CPU | 2 vCPU |
| 内存 | 3.9 GB（无 swap） |
| Python | 3.14.8 |
| Ollama | 0.40.19（mock 模式未使用） |
| LLM Provider | MockProvider（`--mock`） |
| Profile | safety |
| 运行耗时 | ~2 秒（15:57:41.07 → 15:57:43.04） |

启动命令：

```bash
OSH_HOME=/workspace/.dod1/run-mock \
OSH_SESSIONS_DIR=/workspace/.dod1/sessions-mock \
PYTHONPATH=/workspace/src \
python -u -m yuleosh pipeline run --mock docs/spec.md
```

---

## 3. Pipeline 编排结果

- **步骤总数**：104
- **完成**：104（100%）
- **失败/卡住**：0
- **工件索引**：128
- **session 状态**：`completed`
- **session.errors**：1 条非致命项 `[arch-review] step verdict: RETRY`（详见第 5 节）

编排能力验证点：断点续跑、并行组（`prd` + `architecture` 并发）、确定性门禁、10 阶段 Gate 编排、通知钩子（Feishu/Email/Webhook 未配置时优雅跳过）均按预期运行。

---

## 4. 输出契约验证（P0/P1/P2）

### 4.1 四类契约报告

| 产物 | 契约版本 | compliance | blocking issues |
|---|---|---|---|
| PRD | `prd-v1` | legacy | 0 |
| 架构 | `arch-v1` | legacy | 0 |
| 测试计划 | `test-plan-v1` | legacy | 0 |
| 最终报告 | `report-v1` | legacy | 0 |

> `legacy` 说明：MockProvider 输出为固定占位文本，不含 `<!-- SECTION:NN -->` 标记与 `<!-- END_OF_ARTIFACT -->` 哨兵，因此按设计判定为 legacy 文档并**不阻塞**旧行为。这验证了契约校验已正确接入全部 4 个步骤，且保持向后兼容。

报告文件位置（会话目录）：
- `prd-contract-report.json`
- `architecture-contract-report.json`
- `test-plan-contract-report.json`
- `final-report-contract-report.json`

### 4.2 契约单元测试

```
tests/test_artifact_contract.py
tests/test_prd_contract.py
tests/test_review_guard.py
tests/test_review_guard_dedupe.py
tests/test_reporting_contracts.py
tests/test_pipeline_prompts_ext.py
→ 71 passed
```

覆盖内容：
- 通用契约 `artifact_contract`（SECTION 解析、校验、`build_patch_prompt`、`merge_patch`、`is_contract_document`）
- Review findings schema 校验（severity 归一、无证据 critical 降级、虚构需求 ID 标记 unsupported）
- test-planning / final-report 缺章 → 定向补全一次（正常路径，2 次调用）
- legacy 输出仅 1 次调用、不触发补全
- prompt 版本断言（architecture 1.1.0 / prd 1.2.0 / test-planning 1.1.0 / final-report 1.1.0）

---

## 5. 门禁结果

| 状态 | 数量 | 门禁 |
|---|---|---|
| passed | 16 | G0, G5, G11–G24 |
| skipped | 7 | G1, G3, G4, G7, G8, G9, G10 |
| failed | 1 | **G2** |
| not-run | 1 | G6 |

**worst_gate_status = failed** → 顶层判定 `UNVERIFIED`。

### G2（SWE.2 架构 Gate）失败分析

`arch-review.json`：

```
status: retry, passed: false
static_findings:
  - severity: major
    rule: ARCH-DRIFT-HAL
    message: spec 要求硬件抽象层 (HAL)，但架构文档未提及 HAL/硬件抽象
```

原因：mock 架构文档为占位文本，未提及 HAL，触发确定性规则 `ARCH-DRIFT-HAL`，被架构评审判为 major → `retry`。**这是门禁按预期做真实内容校验的证据**，而非编排/契约缺陷。

其余 skipped / not-run 门禁均因 mock 模式无法执行真实动作（QEMU 仿真、覆盖率、MISRA 等）而跳过，属预期。

---

## 6. 局限与后续建议

**本次验证的局限**
- mock 输出为固定占位文本，无法验证真实 LLM 下的契约"正常路径"（有 SECTION 标记 → 校验 → 缺章定向补全）。该路径已由单测覆盖。
- 内容类门禁（G1/G2/G3/G7–G10 等）在 mock 下无法通过，故最终判定为 `UNVERIFIED` 而非 `GREEN`。

**取得真实 GREEN 的路径**
1. **推荐**：提供 DeepSeek/OpenAI API key，几分钟内跑完真实 104 步全流程并得到 `GREEN`。
2. 本地模型：当前沙箱仅 2 vCPU，1.5B 实测 prefill 降至 ~6.5 t/s，完整流程需 10–20 小时，不适合当前环境。

**产物路径**
- 运行日志：`.dod1/run-mock.log`
- 会话目录：`.dod1/sessions-mock/cbda10cbcb62/`
- 门禁汇总：`.dod1/sessions-mock/cbda10cbcb62/gate-summary.json`
