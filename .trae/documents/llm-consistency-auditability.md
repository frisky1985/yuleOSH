# yuleOSH Pipeline LLM 一致性与可审计性优化计划

## 1. 摘要

为每次 pipeline 运行建立独立、可离线核验的 LLM provenance 证据链，把以下事实关联到同一个 `run_id` / `step_key`：

- 实际调用的模型、提供方与采样参数；
- pipeline 注入后的 system/user prompt 摘要；
- 原始 LLM 输出摘要、token 用量、耗时与调用状态；
- 步骤最终产物的路径与 SHA-256；
- 内部验证、replay bundle 与 evidence pack 中的对应证据。

采用双档策略：

- **record（默认）**：只增加记录，不改变现有 temperature、max_tokens、provider fallback、prompt 或运行结论；记录失败只告警，事后由对账命令报告缺口。
- **strict（显式开启）**：固定本计划规定的采样参数；LLM 步骤缺少完整证据或步骤收尾对账失败时，通过现有 `PipelineStepError` 链路将该步骤判为 failed，不产生假绿。

验收采用**静态证据对账**：重新计算摘要、哈希链和产物绑定，不为了验收再次调用 LLM，也不承诺不同时间、不同服务端或不同模型必然生成逐字相同的内容。“一致”在本计划中指证据内部一致、策略执行一致、产物与调用可对应；严格档只能提高可复现性，不能把它表述为外部模型 bitwise 确定性保证。

计划经用户确认后才实施。实施完成后提交并推送功能分支到远程仓库，不直接修改或推送 `main`。

## 2. 当前状态分析

### 2.1 调用入口与一致性现状

- [stages/llm.py](/workspace/src/yuleosh/pipeline/stages/llm.py) 的 `_call_llm` 是 pipeline step handler 的共同注入点。命中 `YULEOSH_LLM_GATEWAY_STEPS` 时走 gateway，否则走旧 `chat_completion` 或测试注入的 `session.llm_client`。
- 旧路径在 `_call_llm` 内加入 agent constraints、pipeline knowledge 和 context guard，因此必须在所有注入完成之后记录 prompt，不能只记录 handler 原始入参。
- [llm_gateway.py](/workspace/src/yuleosh/pipeline/llm_gateway.py) 的 `call_step_llm` 还会追加 confidence instruction，再通过 `LLMClient.call_sync` 调用；只记录 `_call_llm` 的原始 system prompt 会漏掉这段实际输入。
- [client.py](/workspace/src/yuleosh/llm/client.py) 的 `resolve_config` 仅对 `code_generation` 默认设置 `temperature=0.0, seed=42`；gateway 随后覆盖 temperature/max_tokens，不能据此推断所有 pipeline 步骤均固定参数。
- 旧 `chat_completion` 在未设置 `YULEOSH_LLM_UNIFIED=1` 时直接发送 OpenAI-compatible 请求，请求体没有 top_p/seed。严格档记录必须区分“实际发送”与“未发送”，不能把配置默认值伪装成已发送参数。

### 2.2 已有审计能力与缺口

- [audit/model.py](/workspace/src/yuleosh/audit/model.py) 已有 `ai.generation` / `ai.generation.sign`、SHA-256 事件链、`compute_prompt_hash` 和人工签署能力。
- [client.py](/workspace/src/yuleosh/llm/client.py) 已成功调用写入全局 `AuditLog`，但当前 target 通常只是 `llm:<task_type>`，主要记录原始 user prompt hash、模型和部分参数；它没有完整关联 pipeline run/step、最终 system prompt、原始输出和步骤产物。
- [cost.py](/workspace/src/yuleosh/llm/cost.py) 的 `.osh/logs/llm_calls.jsonl` 主要面向成本统计，不包含 run/step 证据链和产物绑定，不能替代 run-local provenance。
- 本次保留现有全局审计与成本日志格式，不改数据库 schema；新增 run-local 侧车文件，使单个 run 可脱离全局日志独立核验。

### 2.3 运行证据与导出现状

- [session.py](/workspace/src/yuleosh/pipeline/session.py) 已持久化 `run_id`、steps、artifacts、token usage、mock_mode 和 verification independence，并有 `_usage_lock` / `_save_lock` 处理并行步骤。
- [orchestrator.py](/workspace/src/yuleosh/pipeline/orchestrator.py) 在 handler 成功后依次 `complete_step`、`set_artifact`、`run_internal_verification`；异常统一进入现有 fail-closed 分支，适合作为步骤产物绑定和严格档收尾检查点。
- [internal_verification.py](/workspace/src/yuleosh/pipeline/internal_verification.py) 已写 `<step>-verification.json`，并用产物 SHA-256 作为 `input_digest`，可附带 provenance 摘要而不改变现有 verifier 的判定逻辑。
- [replay.py](/workspace/src/yuleosh/pipeline/replay.py) 已导出 session、spec、artifacts 和 evidence-pack.zip，并复算导出文件 SHA-256；当前尚未包含 LLM provenance 侧车。
- [ci/config.py](/workspace/src/yuleosh/ci/config.py) 使用 dataclass + `_parse_ci_config`；[cli/main.py](/workspace/src/yuleosh/cli/main.py) 与 [cli/commands/misc.py](/workspace/src/yuleosh/cli/commands/misc.py) 分别负责 pipeline 参数解析和命令执行。

## 3. 统一数据契约

### 3.1 文件与策略

每个 run 目录新增 `llm-provenance.json`，顶层结构固定为：

```json
{
  "schema": "yuleosh-llm-provenance/1.0",
  "run_id": "...",
  "policy": "record|strict",
  "mock_mode": false,
  "calls": [],
  "artifact_bindings": [],
  "recording_errors": []
}
```

`session.json` 同步增加 `llm_calls`、`llm_artifact_bindings`、`llm_provenance_policy`、`llm_provenance_recording_errors`，供现有 session 查询和 replay 使用；侧车是独立对账输入。旧 run 没有这些字段时，CLI 明确报告 `missing`，不得猜补证据。

策略优先级固定为：

1. `pipeline run --strict-audit`；
2. `YULEOSH_LLM_STRICT_AUDIT=1|true`；
3. 项目 `ci-config.yaml` 根级 `llm.strict_audit`；
4. `session.config["llm"]["strict_audit"]`；
5. 默认 `record`。

显式 CLI `--strict-audit` 只负责开启；本期不增加反向的 `--no-strict-audit`。

### 3.2 调用记录

每条 call 至少包含：

```json
{
  "call_id": "uuid",
  "seq": 1,
  "run_id": "...",
  "step_key": "...",
  "started_at": "ISO-8601",
  "finished_at": "ISO-8601",
  "status": "success|failed",
  "requested": {
    "provider": "...",
    "model": "...",
    "temperature": 0.3,
    "max_tokens": 4096,
    "top_p": null,
    "seed": null
  },
  "actual": {"provider": "...", "model": "..."},
  "system_prompt_sha256": "64 hex",
  "user_prompt_sha256": "64 hex",
  "output_sha256": "64 hex or null",
  "usage": {"prompt": 0, "completion": 0, "total": 0},
  "duration_ms": 0,
  "determinism": "unpinned|greedy|seeded",
  "error": "failed 时必填，success 时为空",
  "prev_sha": "64 hex or empty",
  "record_sha": "64 hex"
}
```

约束：

- 摘要基于 UTF-8 原文；默认只保存摘要，不新落盘完整 prompt、LLM 原始输出、API key 或 Authorization header。
- gateway 必须记录追加 confidence instruction 后的 system prompt；旧路径必须记录 agent/knowledge/context guard 处理后的 prompt。
- `requested` 只记录实际下发或明确传给注入 client 的参数；旧路径没有发送 top_p/seed 时记 `null`，不得填写 `LLMConfig` 默认值。
- `actual` 优先使用响应中的 provider/model；注入 client 没有响应元数据时记 `null`，同时保留 requested 值，不伪造实际值。
- `determinism=seeded` 仅当 seed 实际发送；temperature 固定为 0 但未发送 seed 时为 `greedy`；默认档为 `unpinned`。
- `record_sha = sha256(canonical_json(不含 prev_sha/record_sha 的记录) + "|" + prev_sha)`；canonical JSON 使用排序 key、UTF-8、无多余分隔空白。
- 并行调用在 session 锁内分配连续 `seq` 并追加记录；顺序表示实际落盘顺序，不要求跨两次运行相同。
- 每次成功或失败的实际 LLM 调用都记录；`--mock` 占位内容不是 LLM 调用，不生成 call。

### 3.3 严格档参数

严格档对两类路径统一执行：

- `temperature = 0.0`；
- `max_tokens = 4096`；
- 支持 seed 的统一 client/provider 路径发送 `seed = 42`；
- 旧 `chat_completion` 路径不新增 top_p/seed 请求字段，记为 `null`，并标为 `greedy`；
- 不改任何 prompt 文本，不关闭 provider fallback，不修改 provider 支持矩阵；实际 fallback 后的 provider/model 必须如实记录。

### 3.4 产物绑定

每条 binding 包含 `run_id`、`step_key`、`artifact_key`、`artifact_path`、`sha256`、`size`、`call_ids` 和 `origin`（`generated|cached|restored`）。

- 在 orchestrator 注册最终步骤产物时计算绑定，`call_ids` 取该 step 已完成的调用记录。
- 一个步骤有多次调用时保留全部 call_ids；确定性步骤没有 LLM 调用是合法状态，记空列表，不算证据缺失。
- cached/restored 产物如实标来源，不伪造新 LLM 调用。
- mock run 的 `audit_run` 返回 `status=skipped, reason=mock_mode`，不对占位产物判红。

## 4. 静态对账规则

新增 `audit_run(session_dir, strict=False)`，输出结构化 rules 列表，每项含 `rule`、`status`、`message`、`details`。总体状态：任何 required rule 失败即 `failed`；mock 为 `skipped`；否则为 `passed`。

| 规则 | 检查内容 |
|---|---|
| R1 完整性 | schema/run_id/policy/calls/artifact_bindings 可读；每条 call 和 binding 的必填字段齐全、类型正确；旧 run 缺侧车判 failed，不自动补写。 |
| R2 顺序 | call_id 唯一；seq 从 1 开始连续且无重复；run_id 与当前 run 一致。 |
| R3 哈希链 | 首条 prev_sha 为空，其余指向前一条 record_sha；逐条按统一 canonical JSON 复算 record_sha。 |
| R4 调用自洽 | success 必须有 output_sha256/actual 响应元数据或明确 null 原因；failed 必须有 error；所有非空摘要为 64 位 hex；usage 三项齐全时 total 等于 prompt + completion。 |
| R5 严格策略 | strict 下每条 call 的 temperature 必须为 0.0、max_tokens 必须为 4096、determinism 必须为 greedy 或 seeded；seeded 时 seed 必须为 42。record 档只报告事实，不因未固定参数失败。CLI `--strict` 可要求被审计 run 的 policy 必须为 strict。 |
| R6 产物绑定 | 当前文件 SHA-256/size 与 binding 一致；binding 引用的 call_ids 存在且 step_key 相同；已注册 LLM 步骤产物必须有 binding。无 LLM 调用的确定性步骤不判失败。 |
| R7 双副本一致 | session.json 与 llm-provenance.json 中 policy、calls、artifact_bindings 逐项一致；任何一侧被篡改或缺字段均失败。 |

`pipeline provenance` 不再调用 LLM，输出人类可读摘要；`--json` 输出完整结构化结果。退出码：passed/skipped 为 0，failed、输入目录无效或证据不可读为 1，参数错误沿用 argparse 的 2。

## 5. 具体文件改动

### 5.1 新增 run-local provenance 模块

**新增** [pipeline/llm_provenance.py](/workspace/src/yuleosh/pipeline/llm_provenance.py)

- 定义 schema 常量、策略解析、canonical JSON 和摘要函数。
- 提供 `record_call`、`bind_artifact`、`write_sidecar`、`audit_run`。
- 只依赖 stdlib 与 session 类型，避免导入 orchestrator/stages 造成循环。
- 写侧车沿用 session 保存锁；record 档 I/O 异常写入 `recording_errors` 并告警，strict 档由调用方转换为 `PipelineStepError`。

### 5.2 记录两条 LLM 调用路径

**修改** [pipeline/stages/llm.py](/workspace/src/yuleosh/pipeline/stages/llm.py)

- 在 `_call_llm` 获取 thread-local step_key，并在旧路径所有 prompt 注入完成后记录最终 system/user prompt 摘要。
- 旧路径在 client 返回或抛出异常时完成 success/failed 记录；保持原有返回 dict 和异常包装。
- gateway 分支只负责策略参数与元数据传递，避免和 gateway 内部重复记录。

**修改** [pipeline/llm_gateway.py](/workspace/src/yuleosh/pipeline/llm_gateway.py)

- 在追加 confidence instruction 后记录最终 prompt，并从 `LLMClient` 结果中提取实际 provider/model/usage。
- 用内部 meta 传递或内部记录辅助函数向 `_call_llm` 返回本次调用元数据，不改变公开返回值 `str`。
- 严格档固定上述参数；记录实际配置中已发送的 seed/top_p，不用默认值冒充发送值。
- 保持预算、confidence、grounding、ChangeSet rollback 和 mock 行为不变。

如实现时发现 gateway 经 `LLMClient` 额外注入 RAG/memory 导致记录点仍不是最终 provider messages，则在 [llm/client.py](/workspace/src/yuleosh/llm/client.py) 增加仅供当前 pipeline `LLMCallContext` 使用的内部元数据回传，记录构建完成后的 `msgs` 摘要；不得通过关闭 RAG/memory 来规避，也不得改变非 pipeline 调用行为。

### 5.3 持久化与步骤收尾

**修改** [pipeline/session.py](/workspace/src/yuleosh/pipeline/session.py)

- 初始化并序列化第 3.1 节新增字段。
- 提供线程安全追加调用/绑定及侧车保存能力；不修改 SQLite schema，新增数据只进入现有 JSON payload 和 run 侧车。
- 保持旧 session 反序列化/消费方对缺省字段的兼容性。

**修改** [pipeline/orchestrator.py](/workspace/src/yuleosh/pipeline/orchestrator.py)

- 在正常产物注册后绑定产物，并在 internal verification 前执行该 step 的 provenance 检查。
- strict 下缺调用证据、binding 失败或对账失败抛 `PipelineStepError`，由现有异常分支将 step 标记 failed；不新增另一套状态机。
- record 下只留记录和告警，不改变步骤完成结论。
- cached/restored 路径只添加真实来源 binding，不合成调用。

### 5.4 验证与 replay 证据

**修改** [pipeline/internal_verification.py](/workspace/src/yuleosh/pipeline/internal_verification.py)

- 在 `<step>-verification.json` 增加 `llm_provenance` 摘要：policy、该 step call_ids、output/artifact SHA-256、audit status。
- 不改变现有 verifier 的 pass/fail 算法；strict 的步骤级失败仍由 orchestrator 统一执行，避免重复报错。

**修改** [pipeline/replay.py](/workspace/src/yuleosh/pipeline/replay.py)

- manifest.run 增加 `llm_provenance`，包含 policy、call_count、audit status 和侧车 SHA-256。
- 导出时把 `llm-provenance.json` 放入 bundle 与 evidence-pack.zip；没有侧车的旧 run 标 `missing`，不伪造通过。
- `validate_replay_bundle` 复算侧车摘要并调用 `audit_run`；mock 仍沿用现有拒绝导出逻辑。

### 5.5 配置与 CLI

**修改** [ci/config.py](/workspace/src/yuleosh/ci/config.py)

- 新增 `LLMConfigPolicy(strict_audit: bool = False)` 及 `CiConfig.llm` 字段。
- 解析根级配置：

```yaml
llm:
  strict_audit: true
```

- 缺省、缺文件和现有配置行为保持不变。

**修改** [cli/main.py](/workspace/src/yuleosh/cli/main.py)、[cli/commands/misc.py](/workspace/src/yuleosh/cli/commands/misc.py)，必要时修改 [pipeline/run.py](/workspace/src/yuleosh/pipeline/run.py) 只透传策略

- `pipeline run` 新增 `--strict-audit`，沿现有 options 传入 session，不改其他 run 参数。
- 新增 `pipeline provenance <run_id|session_dir> [--json] [--strict]`。
- run_id 通过现有 `resolve_sessions_root()` 定位；直接目录必须包含 `session.json`。
- 输出 R1–R7 和总体结论，按第 4 节退出码返回。

## 6. 测试与验收

### 6.1 新增自动化测试

- **新增** `tests/test_llm_provenance.py`：schema、canonical hash、seq、prev/record 链、success/failed 自洽、R1–R7、mock skip、record/strict 和策略优先级。
- **新增** `tests/test_pipeline_llm_provenance.py`：旧 client 与 gateway 两路径、最终 prompt 摘要、实际参数、失败调用、并行 seq、产物 binding、严格档 fail-closed、默认档结论不变、无 LLM 确定性步骤不误报。
- **新增** `tests/test_replay_llm_provenance.py`：manifest、zip 成员、侧车 SHA-256、bundle 篡改检测和旧 run missing。
- **新增** `tests/test_ci_config_llm_policy.py`：默认配置、YAML 开关、CLI/env/config 优先级、provenance 命令 JSON 与退出码。

同时回归现有 [test_audit_ai_provenance_unit.py](/workspace/tests/test_audit_ai_provenance_unit.py)、[test_demo_replay.py](/workspace/tests/test_demo_replay.py)、pipeline session/gateway/orchestrator 和 ci config 测试，确保原全局 `ai.generation` 链、成本日志和 replay 旧契约不被破坏。

### 6.2 命令验证

使用项目虚拟环境执行（若环境已重建则先按项目 dev extras 安装）：

```bash
python -m pytest tests/test_llm_provenance.py \
  tests/test_pipeline_llm_provenance.py \
  tests/test_replay_llm_provenance.py \
  tests/test_ci_config_llm_policy.py \
  tests/test_audit_ai_provenance_unit.py tests/test_demo_replay.py \
  tests/test_ci_config.py tests/test_ci_config_defaults.py \
  -q --no-cov -p no:cacheprovider
```

再运行现有 pipeline/session/gateway/orchestrator 相关回归；若存在与本次改动无关的既有失败，单独复跑并如实记录，不把其算作本功能通过。

### 6.3 端到端验收

1. **默认 mock 回归**：使用 `--mock --only super-analysis,prd`，确认原产物和步骤结论不变，provenance 为 skipped，无真实 call。
2. **默认非 mock 假客户端**：用确定性的本地 fake client 跑同一组步骤，确认产生 calls、bindings 和侧车，`pipeline provenance --json` 全规则通过，退出码 0。
3. **篡改检测**：复制该 run，分别篡改产物、call record、session/侧车单副本；对应 R6、R3、R7 必须失败且退出码 1。
4. **严格档成功路径**：开启 `--strict-audit`，确认记录 temperature=0.0、max_tokens=4096，determinism 与实际 seed 发送情况一致。
5. **严格档失败路径**：模拟缺调用记录或产物摘要不一致，确认对应 step failed，不能显示 completed/green。
6. **replay**：非 mock run 导出后包含 provenance 侧车；修改侧车或产物后 bundle validation 失败。
7. 不使用真实付费模型作为通过验收的必要条件；如额外做真实模型冒烟，只作补充事实，不宣称逐字确定性。

## 7. 明确边界与假设

- 不修改任何 prompt 文本，不统一迁移旧 LLM 路径，不关闭 RAG/memory/fallback，不改数据库 schema。
- 不实现“同输入再次生成并比较”的 replay，不引入多模型投票或新的输出质量门禁。
- 不保存 API key、请求头或新的完整 prompt 明文；现有产物仍按原逻辑保存。
- 默认档只增加证据，不让审计记录故障改变原运行结论；严格档只通过现有 step failed 机制 fail-closed。
- AI 产物仍是草稿；是否成为合规证据继续沿用现有人工评审/`ai.generation.sign` 机制，本计划不自动签署。
- 本计划文件即实施规范。若实施中发现与其冲突，先停下并请求计划变更，不自行扩展设计。

## 8. 提交与推送

1. 计划获确认后，从最新 `origin/main` 创建功能分支 `trae/agent-llm-provenance`，确保工作区干净。
2. 按上述范围实施并完成自动化及端到端验收。
3. 使用中文语义化提交信息提交功能代码和测试；不纳入临时日志、会话产物、截图或虚拟环境。
4. 推送 `trae/agent-llm-provenance` 到 `origin`，核对远程分支 HEAD 与本地一致。
5. 最终报告提交哈希、改动文件、测试数字、篡改/严格档验收结果和远程分支地址；未获另行明确授权，不 cherry-pick、不合并、不推送 `main`。
