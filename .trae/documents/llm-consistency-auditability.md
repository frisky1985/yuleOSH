# yuleOSH Pipeline LLM 一致性与可审计性优化计划

状态：待用户确认。确认前不修改业务代码、不提交、不推送。

## 1. 摘要

从 `origin/main`（当前为 `9ca29cb`）重新实现 pipeline 级 LLM 调用证据链：

- **默认档 `record`**：记录每次 pipeline 逻辑 LLM 调用的最终 prompt 指纹、实际下发参数、模型/提供方元数据、原始及返回内容指纹，并把步骤产物哈希绑定到对应调用；不改变现有 prompt、采样参数、步骤结论或数据库 schema。
- **严格档 `strict`**：通过 CLI、环境变量或 ci-config 开启；固定调用链可支持的解码参数（`temperature=0`，支持时再固定 `top_p=1`、`seed=0`），证据缺失、链断裂、参数漂移或产物哈希不符时，该步骤走现有 `PipelineStepError` fail-closed 链路。
- 提供 `yuleosh pipeline provenance` 静态对账命令，并将 run 级审计事件纳入 replay bundle。
- 复用现有 `AuditLog` / `compute_event_hash` 哈希链，不另造审计哈希算法。

“一致”在本计划中指**输入、参数、输出和产物之间可复算、可核对的一致性**，不是承诺模型服务在不同时间必然返回字节相同内容。不实施“同输入重新生成一次再比对”，不增加额外 LLM 调用成本。

## 2. 当前状态分析

1. [stages/llm.py](file:///workspace/src/yuleosh/pipeline/stages/llm.py) 的 `_call_llm` 是 pipeline handler 的共同入口，现有 `_call_llm` 调用点均汇聚到这里；但内部有旧 `chat_completion` 与灰度 `llm_gateway.call_step_llm` 两条路径。
2. 真正发送给模型的 prompt 会在 `_call_llm` 中经过 agent constraints、knowledge injection、context guard；gateway 还会追加 confidence instruction 并剥离响应中的 confidence 行。因此必须在两条路径的最终生效位置记录，不能只记录 handler 原始 prompt。
3. [llm/client.py](file:///workspace/src/yuleosh/llm/client.py) 已在统一 `LLMClient` 路径写 `ai.generation`，但默认旧路径可不经过该层；现有事件也没有完整的 pipeline run/step/产物绑定。不能直接把全局 `ai.generation` 视为某次 run 的完整证据。
4. [audit/model.py](file:///workspace/src/yuleosh/audit/model.py) 已提供带文件锁、`prev_hash`/`hash`、篡改验证的 `AuditLog`，应复用其写入和哈希语义。
5. [session.py](file:///workspace/src/yuleosh/pipeline/session.py) 当前只保存 token usage、步骤和产物索引，没有 run 级 LLM 审计策略或证据摘要。
6. [orchestrator.py](file:///workspace/src/yuleosh/pipeline/orchestrator.py) 在 handler 后注册产物并执行 internal verification，但当前没有“产物由哪些 LLM 调用产生”的绑定或严格档检查。
7. [internal_verification.py](file:///workspace/src/yuleosh/pipeline/internal_verification.py) 已记录产物 `input_digest` 和验证独立性，可附加 LLM 溯源摘要，但不应改变现有验证判定。
8. [replay.py](file:///workspace/src/yuleosh/pipeline/replay.py) 已对 spec、产物和 evidence pack 做 SHA-256 校验，但尚未包含 LLM 调用证据。
9. [step_cache.py](file:///workspace/src/yuleosh/pipeline/step_cache.py) 已明确 `LLM_STEPS` 永不缓存；严格档的“应有调用”判断复用该集合，不维护第二份步骤清单。
10. [ci/config.py](file:///workspace/src/yuleosh/ci/config.py) 与 [cli/main.py](file:///workspace/src/yuleosh/cli/main.py) 当前没有 LLM 审计策略或 provenance 对账入口。
11. 远程旧草案 `trae/agent-llm-provenance`（`b564a99`）仅保留作历史，不合入、不作为实施基线。

## 3. 已确认的决策与边界

- 验收口径：默认留痕 + 严格档，不做重跑比对。
- 基线：从 `origin/main` 新开 `trae/agent-llm-auditability`；旧草案分支不修改。
- 发布：实施、测试完成后提交并只推送新功能分支，不修改 `main`。
- 不修改任何现有 prompt 文本；严格档只改变解码参数和证据强制行为。
- 不统一两条 LLM 调用路径、不重排 pipeline、不改数据库 schema、不把 mock 产物伪装成真实 LLM 证据。
- provider 内部 HTTP 重试/降级仍由现有 provider/cost/fallback 日志负责；本计划的一条记录对应一次 **pipeline 逻辑 LLM 调用**，不虚构每次传输重试的细节。
- 通用 evidence pack 本计划只通过 `session.json` 获得溯源摘要；完整 run 级事件随 replay evidence pack 导出，不扩展通用 evidence 报告 schema。

## 4. 审计规范

### 4.1 策略解析

新增 `record` / `strict` 两档，优先级如下：

1. `pipeline run --strict-audit`：显式开启严格档。
2. `YULEOSH_LLM_STRICT_AUDIT`：若变量存在，`1/true/yes/on` 开启，`0/false/no/off` 关闭；非法值按配置错误处理，不静默选择档位。
3. `.yuleosh/ci-config.yaml`（或项目根 `ci-config.yaml`）中的 `llm.strict_audit: true|false`。
4. 默认 `record`。

ci-config 只增加布尔开关，不开放 temperature/top_p/seed 数字配置，避免“严格档”各项目含义漂移。

- `record`：调用参数原样传递，只记录。
- `strict`：`max_tokens` 保留各 handler 原值，避免改变输出长度契约；`temperature=0.0`。gateway 路径同时给 config 赋 `top_p=1.0`、`seed=0`；旧 `chat_completion` 路径只下发其接口支持的 `temperature` 和原有 `max_tokens`，`top_p`/`seed` 明确标为 `not_sent_legacy_path`。
- 严格档审计要求实际记录与上述路径能力一致；不声称 provider 服务端一定支持或 honor seed，也不因旧路径不能发送 seed 而误判失败。
- mock run 不写真实 LLM 调用事件，静态对账结果为 `skipped`。

### 4.2 run 级证据文件与事件

使用：

```text
<session_dir>/llm-provenance/audit/YYYY-MM-DD.jsonl
```

由 `AuditLog(data_root=<session_dir>/llm-provenance)` 写入，事件沿用现有 `actor/action/target/timestamp/detail/model/prompt_hash/hash/prev_hash` 结构。保留现有全局 `ai.generation` 行为，不关闭、不改写；本计划的 run 内事件用于自包含审计和 replay。

新增两类 action：

- `pipeline.llm_call`：成功和失败的逻辑 LLM 调用都记录。
- `pipeline.llm_artifact`：把一次步骤执行产生的产物绑定到该次执行尚未绑定的成功调用。

`pipeline.llm_call` 的 `detail` 固定包含：

```text
schema_version, run_id, step_key, seq, call_id, policy, status,
call_path (legacy|gateway), provider_configured, provider_reported,
requested_params, transport_params, unsupported_params,
system_sha256, system_chars, user_sha256, user_chars,
raw_output_sha256, raw_output_chars,
returned_output_sha256, returned_output_chars,
usage, duration_ms, error
```

约定：

- 顶层 `model` 使用响应报告的实际模型；无法取得时写 `unknown`，审计不得伪造。
- 顶层 `prompt_hash` 对 canonical JSON `{"system": <最终system>, "user": <最终user>}` 计算 SHA-256；canonical JSON 使用 UTF-8、`ensure_ascii=False`、`sort_keys=True`、紧凑分隔符，避免简单拼接产生边界歧义。
- `requested_params` 是 handler 请求值；`transport_params` 只记录 pipeline 实际赋值/发送的值；`unsupported_params` 记录未下发原因。三者不得混写。
- 成功调用的模型、prompt 指纹、返回内容指纹和解码参数必须完整；失败调用允许 output 为 null，但必须有 `status=failed` 与错误摘要。
- 不保存完整 prompt 或完整 LLM 响应，只保存哈希和长度；产物正文仍由现有 artifact 文件保存。
- `seq` 在 run 内从 1 连续递增，`call_id=<run_id>-<六位seq>`；并行步骤按获得 session 级锁的顺序编号。初始化时读取已有事件末尾，避免同 run_id 重入产生重号。
- `pipeline.llm_artifact` 的 detail 固定包含 `run_id/step_key/artifact_key/file/sha256/size/call_ids/bound_at`；路径只保存 session/project 内的相对路径，不泄露任意主机路径。

`session.json` 增加摘要而非复制全部事件：

```text
llm_provenance = {
  schema_version, policy, audit_root, call_count,
  artifact_binding_count, last_event_hash, write_errors
}
```

### 4.3 静态对账规则

`audit_session` 输出 `status=pass|fail|skipped`、规则列表和计数摘要，规则代码固定为：

- **P1 证据可读性**：session 与事件 JSONL 可读，schema/run_id 匹配，摘要计数与事件数一致。
- **P2 链与序号完整性**：逐文件、跨日事件复算 `compute_event_hash`，校验 `prev_hash/hash`；`seq/call_id` 唯一且连续，事件顺序不可变。
- **P3 调用记录完整性**：成功调用的模型、最终 prompt 指纹、原始/返回内容指纹、参数与用量字段齐全；失败调用必须有错误状态。
- **P4 产物绑定**：每个有 LLM 调用且注册产物的步骤执行都有绑定；绑定引用的 call_id 存在；当前产物 SHA-256 与最新绑定一致；历史绑定保留用于返工审计。
- **P5 应有调用缺口**：`step_cache.LLM_STEPS` 中状态为 completed 的步骤必须有成功调用和绑定。合法例外仅为已有 skipped JSON 产物、resume/not-run/cached 状态；其他 completed-but-zero-call 一律判红。
- **P6 严格档策略**：strict run（或 CLI `--strict` 重判）中每次调用 `transport_params.temperature` 必须为 `0.0`；gateway 的 `top_p=1.0/seed=0`，legacy 必须明确标 `not_sent_legacy_path`；证据写入错误不得存在。

旧 real run 完全没有 `llm_provenance` 摘要时返回 `fail/P1=evidence_unavailable`，不能将“旧格式无数据”当成通过。新 real run 若 RunPlan 仅包含确定性步骤，可为零调用并通过。mock run 返回 `skipped`，退出码 0；对账失败或目标不可读退出码 1。

### 4.4 严格档运行时强制

- 调用记录写失败：默认档只 warning，pipeline 继续；严格档抛 `PipelineStepError`。
- 步骤产物注册后立即追加绑定；随后 internal verification 写入溯源摘要但不改变其 pass/fail；最后执行严格档单步对账。
- 单步对账失败抛 `PipelineStepError`，复用 orchestrator 当前失败处理：该步骤 failed、记录错误和 verification child，不新增第二套失败流程。
- 返工重跑同一步骤时，新绑定只引用上次绑定之后的新调用；旧绑定不可变，最新绑定对应当前产物。

## 5. 具体文件改动

### 5.1 新增 `src/yuleosh/pipeline/llm_provenance.py`

实现唯一的策略与证据 API：

- `resolve_policy(session, strict_audit=None)`：按 4.1 优先级解析。
- `init_run(session, strict_audit=None)`：创建 run 级 `AuditLog`、恢复序号/链头、写 session 摘要。
- `record_call(...)`：记录成功/失败调用，维护线程安全序号与摘要；按档位处理写错误。
- `bind_artifact(session, step_key, artifact_key, output_path)`：写不可变绑定。
- `step_summary(session, step_key)`：供 internal verification 使用。
- `audit_step(session, step_key)`：严格档运行时检查。
- `audit_session(target, strict=False)`：从 run_id、session 目录或 session.json 执行 P1–P6，返回结构化报告。

本模块只依赖现有 `audit.model`、`session`、`step_cache` 和标准库，不引入第三方依赖。

### 5.2 修改 `src/yuleosh/pipeline/stages/llm.py`

- 在 `_call_llm` 同时包住 legacy 与 gateway 分支，记录成功和异常。
- legacy 在所有 prompt 注入和 context guard 完成后取最终 system/user；默认参数和返回 dict 形态不变。
- 严格档按 4.1 覆盖 legacy temperature；不得把未发送的 top_p/seed 写成已发送。
- mock 模式不产生真实调用证据；非 mock 的注入测试 client 也照常留痕。

### 5.3 修改 `src/yuleosh/pipeline/llm_gateway.py`

- `call_step_llm` 增加可选 `top_p/seed/meta_out` 参数；未传时现有行为不变。
- `meta_out` 回填最终 system/user、原始响应与 confidence 处理后的返回内容哈希、实际 model/provider/usage、config 中实际赋值的参数。
- 严格档由 `_call_llm` 传入固定值，gateway 不在别处另作策略判断。

### 5.4 修改 `src/yuleosh/pipeline/session.py`

增加 run 内 provenance 状态、锁和 `to_dict()` 摘要字段；不保存完整 prompt/response，不改 SQLite schema。

### 5.5 修改 `src/yuleosh/pipeline/orchestrator.py`

- `run_pipeline` 增加 `strict_audit: bool | None = None`，session 建立后调用 `init_run`。
- `_execute_step` 在 `set_artifact` 后绑定产物，在 internal verification 后执行严格档单步对账。
- 保持缓存、resume、rework、parallel 和现有 fail-closed 分支不变。

### 5.6 修改 `src/yuleosh/pipeline/internal_verification.py`

在 `<step>-verification.json` 中附加 `llm_provenance` 摘要（policy、call_ids、绑定产物哈希）；仅在有调用时添加，不改变 checker 结果。

### 5.7 修改 `src/yuleosh/ci/config.py`

增加 `LlmAuditConfig(strict_audit=False)` 和 `CiConfig.llm`，解析 `llm.strict_audit`；缺省及旧配置完全兼容，非布尔值报配置错误。

### 5.8 修改 `src/yuleosh/cli/main.py` 与 `src/yuleosh/cli/commands/misc.py`

- `pipeline run` 增加 `--strict-audit`，仅在用户指定时向 `run_pipeline` 传 `True`，否则保留 env/ci 决定权。
- 新增 `pipeline provenance <run_id|session_dir|session.json> [--json] [--strict]`；target 必填，run_id 通过 `resolve_sessions_root()` 解析。
- 人类可读输出逐项显示 P1–P6；JSON 输出仅供自动化，不另造字段。

### 5.9 修改 `src/yuleosh/pipeline/replay.py`

- manifest `run.llm_provenance` 增加 `status=policy/counts/files/last_event_hash`；旧 session 为 `status=unavailable`，保持旧 bundle 可导出。
- evidence-pack.zip 增加 `llm-provenance/audit/*.jsonl`，每个文件在 manifest 记录 SHA-256/size。
- `validate_replay_bundle` 对声明存在的审计文件检查 ZIP 成员、SHA-256 和 P2 哈希链；声明 available 却缺文件必须失败。零调用的新 run 可用空 files 表示。

## 6. 测试计划

新增：

1. `tests/test_pipeline_llm_provenance_unit.py`
   - 策略优先级、非法 env/ci 值、strict 参数矩阵。
   - canonical prompt hash、事件字段、成功/失败、并发序号、跨日链。
   - P1–P6：删证据、改事件、改 seq、删绑定、篡改 artifact、严格档漂移。
   - mock/zero-call/old-run 三种边界。
2. `tests/test_pipeline_llm_provenance_integration.py`
   - legacy 与 gateway 均留痕；默认档请求参数和返回结构不变。
   - 严格档 legacy 不伪报 top_p/seed，gateway 实际 config 为固定值。
   - LLM 异常留痕后仍走现有异常；写证据失败时 record 继续、strict failed。
   - orchestrator 产物绑定、返工新绑定、resume/skipped 例外、并行步骤。
3. `tests/test_pipeline_llm_provenance_replay.py`
   - 新 run manifest、ZIP 成员和链复算；删/改审计成员判红。
   - 无 provenance 的旧 session 导出保持兼容。
4. `tests/test_ci_config_llm_audit.py`
   - 默认值、两个配置路径、true/false、非法值、CLI/env/ci 优先级。

回归现有：

```bash
python -m pytest \
  tests/test_pipeline_llm_provenance_unit.py \
  tests/test_pipeline_llm_provenance_integration.py \
  tests/test_pipeline_llm_provenance_replay.py \
  tests/test_ci_config_llm_audit.py \
  tests/test_pipeline_llm_gateway.py \
  tests/test_audit_ai_provenance_unit.py \
  tests/test_demo_replay.py \
  tests/test_internal_verification.py \
  tests/test_internal_verification_execution.py \
  tests/test_pipeline_session.py \
  tests/test_pipeline_session_ext.py \
  tests/test_pipeline_orchestrator_ext.py \
  tests/test_pipeline_orchestrator_ext2.py \
  tests/test_ci_config.py tests/test_ci_config_deep.py \
  tests/test_ci_config_defaults.py tests/test_ci_config_smoke.py \
  tests/test_ci_config_unit.py \
  -q --no-cov -p no:cacheprovider
```

如沙箱 pytest 出现既有 basetemp 权限问题，使用 `/tmp` 下独立 `--basetemp`；不得为通过测试而放宽断言。

## 7. 端到端验收

在 `/tmp` 创建一次性项目，不污染仓库：

1. **默认兼容**：用非 mock 的确定性假 LLM client 跑 `super-analysis,prd`，断言 handler 收到的参数与当前 main 相同；P1–P5 pass，退出码 0。
2. **双路径**：分别设置 `YULEOSH_LLM_GATEWAY_STEPS` 命中与不命中，校验最终 prompt（含 gateway confidence 变换）与返回内容哈希。
3. **严格档**：通过 CLI `--strict-audit` 跑同一组步骤，校验温度与路径能力矩阵，P1–P6 pass。
4. **篡改产物**：运行完成后改写 `prd.md`，`pipeline provenance <run_id>` 必须 P4 fail、退出码 1。
5. **篡改事件**：修改一条已落盘事件的 output hash 或参数，必须 P2/P6 fail，不得仅凭 session 摘要通过。
6. **删除证据**：删除 run 的 `llm-provenance` 目录，必须 P1 fail；严格运行时写证据失败必须使对应步骤 failed。
7. **mock**：mock run 不生成真实调用事件，provenance 为 skipped；replay 继续按现有规则拒绝 mock。
8. **replay**：真实非 mock run 导出并 validate 成功；篡改包内审计文件后 validate 失败。
9. 可选真实 provider 仅作冒烟，不作为验收必需；不得因模型服务非确定性而把“字节不完全相同”误判为本计划失败。

## 8. 完成判定与交付

- 所有新增测试及以上相关回归通过；如有失败，必须证明是 main 上既有问题才能排除，并如实报告。
- 默认档不改变请求参数、prompt 文本、返回结构、步骤结论；严格档只产生本计划明确允许的变化。
- `pipeline provenance` 能检测产物篡改、事件篡改、证据缺失和严格档参数漂移。
- replay bundle 自包含 run 级 LLM 证据并可复算。
- 从最新 `origin/main` 创建 `trae/agent-llm-auditability`，将本计划与实现一起提交，推送该功能分支；不 cherry-pick、不推送 main、不修改旧草案分支。
- 最终报告给出 commit hash、远程分支、测试数字、端到端篡改检测结果和任何未验证项。
