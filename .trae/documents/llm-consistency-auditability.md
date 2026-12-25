# LLM 产物「一致 + 可审计」优化计划

## 1. Summary

给 pipeline 的每一次 LLM 调用建立**可核对的证据链**，并提供一个**严格模式**把证据缺失变成失败：

1. 每次调用落盘一条 `llm-calls.jsonl` 记录：实际 provider/model、采样参数（temperature/top_p/seed/max_tokens）、prompt 指纹与版本、响应指纹（可选保存原文）、usage、耗时、重试/降级事件。
2. 每个 LLM 产物旁边写 `*.provenance.json` 侧车，绑定「产物 sha256 ↔ 调用 ID ↔ 生效策略」。
3. 新增 `yuleosh pipeline provenance <session|run>` 做静态对账；把摘要接入 replay bundle 与 evidence pack。
4. **双档策略**（用户已确认）：
   - 默认档：只记录、不改变现有生成行为（temperature 仍为 0.3 / 无 seed），运行结论不变；
   - 严格档：`--strict-audit` 或 `ci-config.yaml llm.strict_audit: true` 时固定参数（temperature=0、固定 seed 或贪心解码），任一证据缺失/不符 → 该步骤 failed（fail-closed）。

不做「重新生成并比对响应」的在线复现（用户已选择静态对账方案）。

## 2. Current State Analysis（已读代码，含位置）

| 环节 | 现状 | 缺口 |
|---|---|---|
| `llm/providers/base.py:67-96` `LLMConfig` | 已有 temperature=0.3、top_p=0.95、seed=None、max_retries=3 | pipeline 步骤从不显式设置 seed；参数来源不落盘 |
| `pipeline/stages/llm.py:132-191` `_call_llm` | pipeline 唯一 LLM 注入点；gateway 分支默认 `temperature=0.3` | 调用后不记录任何证据，只回 `{"content": ...}` |
| `pipeline/llm_gateway.py:193-202` `_record_usage` | 只把 usage 累加到 `session.token_usage_total/steps` | 无模型/参数/prompt/响应对应关系 |
| `llm/client.py:657-676` `CostLogger.log_dict` | 记录 timestamp/task_type/model/provider/tokens/cost/duration/status | 无 run/step 关联、无参数、无 prompt/响应指纹、无降级明细 |
| `llm/cost.py:51-75` | 日志固定写 `<cwd>/.osh/logs/llm_calls.jsonl`；`CostLogger.init` 从未被调用 | 多 run 混写、无法按会话审计 |
| `pipeline/session.py:261-289` `set_artifact` / `add_token_usage` | 产物登记 + usage 累加 | 无 `llm_calls` 列表、无产物侧车 |
| `pipeline/internal_verification.py:1288-1316` | 写 `<step>-verification.json`，`input_digest=sha256(产物)` | 不知道产物由哪个模型/参数/prompt 产生 |
| `pipeline/replay.py:169-275` | bundle 含产物/spec/evidence pack 的 sha、run 元数据、gate 结论 | 不含 LLM 调用证据与策略 |
| `pipeline/step_cache.py:133-135` | LLM 步骤永不缓存（正确） | — |
| `pipeline/verification_independence.py:41-83` | 通道映射（`llm-same-model` → degraded） | 与 LLM 调用证据无关联 |
| `ci/config.py:241-255` `CiConfig` | 无 LLM 策略配置块 | 无法按项目声明严格度/参数 |
| `cli/main.py:256-280` | `pipeline run/status` | 无 provenance 校验入口 |

结论：pipeline 已有「产物 sha + 验证记录 + replay 校验」骨架，但**LLM 调用本身没有 provenance**，因此无法回答"这份 PRD 是哪个模型、用哪版 prompt、什么参数、哪次调用生成的，事后有没有被改过"。

## 3. Proposed Changes

### 3.1 新增核心模块 `src/yuleosh/pipeline/llm_provenance.py`

职责：记录、绑定、对账。全部纯函数 + 显式参数，不引入新依赖（hashlib/json/uuid/pathlib）。

**A. 策略解析**
```python
DEFAULT_POLICY = {
    "temperature": 0.0, "top_p": 1.0, "max_tokens": 4096,
    "seed": 20260101, "strict": False, "store_response": True,
}
def resolve_policy(session) -> dict
```
优先级：`session.pipeline_llm_policy`（CLI `--strict-audit` 注入）> 环境变量
`YULEOSH_STRICT_AUDIT` / `YULEOSH_LLM_TEMPERATURE` / `YULEOSH_LLM_SEED` /
`YULEOSH_LLM_STORE_RESPONSE` > `ci-config.yaml: llm:` > `DEFAULT_POLICY`。
**默认档不改生成行为**：`strict=False` 时调用方仍用现有 0.3 / 无 seed，策略里的
temperature/seed 仅作为"严格档应满足的目标值"参与对账（并在报告中标注
`applied: false`）。

**B. 记录一次调用**
```python
def record_call(session, *, activity_id, step_key, provider_requested,
                provider_actual, model_requested, model_actual, params,
                system_prompt, user_prompt, effective_system_prompt,
                response_text, usage, duration_s, attempts=1,
                fallbacks=None, status="success") -> dict
```
- 追加到 `<session_dir>/llm-calls.jsonl`（每行一个 JSON）。
- 同时 `session.add_llm_call(summary)` 把轻量摘要写进 `session.json`（供 replay/dashboard，不重复存正文）。
- 返回完整记录，字段（schema `llm-call/v1`）：
  - `call_id`（`sha256(run_id|step|seq|timestamp)[:16]`）、`timestamp`、`run_id`、`step_key`、`activity_id`
  - `provider {requested, actual}`、`model {requested, actual}`
  - `params {temperature, top_p, max_tokens, seed, seed_supported}`
  - `determinism`: `seeded` | `greedy` | `best-effort`
  - `prompt {system_sha256, user_sha256, effective_system_sha256, prompt_version, chars}`
  - `response {sha256, chars, stored_path}`
  - `usage {prompt, completion, total}`、`duration_s`、`attempts`、`fallbacks[]`、`policy {strict, policy_sha256}`
- `prompt_version` = `hashlib.sha256(prompts.py + 相关 handler 源文件).hexdigest()[:16]`，用于识别"prompt 改版"。
- `store_response=True` 时把原始响应写入 `<session_dir>/llm-responses/<call_id>.md`（上限 2 MB，超出只存指纹并标 `truncated`），使审计方可直接复核并重算指纹。

**C. 产物绑定**
```python
def bind_artifact(session, step_key, artifact_path) -> Path   # 写 <artifact>.provenance.json
```
侧车 schema `llm-provenance/v1`：`artifact {path, sha256, size}`、`step_key`、`calls[]`（该步骤/activity 的 call_id）、`policy`、`written_at`。无调用记录时写 `calls: []` 并标 `unverified: true`（严格档据此判红，默认档仅告警）。

**D. 对账**
```python
def audit(session_dir: str | Path, strict: bool = False) -> dict
```
逐项检查（每条都带 `rule` 与 `detail`，便于 CLI 与测试断言）：
- `R1 sidecar_present`：每个 LLM 产物有侧车；
- `R2 artifact_digest`：产物当前 sha == 侧车 sha；
- `R3 calls_present`：`calls` 非空且都能在 `llm-calls.jsonl` 找到、`step_key` 匹配；
- `R4 params_within_policy`：严格档 `temperature==policy.temperature`、`max_tokens<=policy.max_tokens`、`seed` 记录齐全；
- `R5 determinism`：严格档 `determinism != "best-effort"`；
- `R6 provider_actual_recorded`：provider/model 均记录实际值；降级事件显式入 `fallbacks`；
- `R7 response_evidence`：`store_response=true` 时原文存在且 sha 匹配（否则 `evidence_level=digest-only`，默认档 WARN、严格档 FAIL）。

返回 `{status: passed|failed|warned, checks: [...], calls: N, steps: {...}, policy: {...}}`。

### 3.2 接线：调用即留证、产物即绑定

| 文件 | 改动 |
|---|---|
| `pipeline/stages/llm.py` | `_call_llm` 在拿到 content 后调用 `record_call`（gateway 与 fallback 两条路径共用一处，避免重复记录）；严格档用 policy 覆盖 temperature/max_tokens 并传 seed；把 `attempts`/`fallbacks` 从 gateway 结果透传。**默认档不改温度**。 |
| `pipeline/llm_gateway.py` | `call_step_llm` 返回 `(content, meta)` 的兼容扩展：新增可选 `return_meta=True`，meta 含 `provider_actual/model_actual/usage/attempts/fallbacks`；旧调用签名与返回值不变。 |
| `pipeline/session.py` | 新增 `self.llm_calls: list[dict]`、`add_llm_call()`、`llm_policy` 字段并写入 `to_dict()`；`set_artifact()` 末尾调用 `bind_artifact()`（延迟 import，异常非致命但记录 warning）。 |
| `pipeline/internal_verification.py` | 在 `run_internal_verification` 末尾（写 verification 记录前）对 LLM 步骤追加 `llm_provenance` 检查：`audit(strict=policy.strict)` 的失败项并入 `result["checks"]`；失败即该步 failed。 |
| `pipeline/orchestrator.py` | LLM 步骤结束后统一执行 `llm_provenance.enforce_step(session, step_key, artifact_path)`；严格档有 violation → `PipelineStepError`（fail-closed，默认档只写 `session.errors` 之外的告警事件，不影响结论）。启动时把 policy 写入 session。 |
| `pipeline/replay.py` | bundle 增加 `run.llm_provenance = {policy, calls, steps_with_provenance, steps_missing, llm_calls_sha256}`；把 `llm-calls.jsonl` 与 `*.provenance.json` 复制进 bundle，校验时重算 `llm_calls_sha256`。 |
| `evidence/chain.py` | evidence pack 纳入 `llm-calls.jsonl` 与侧车（沿用现有 manifest 机制），在 `chain.json` 增加 `llm_provenance` 摘要。 |
| `ci/config.py` | `CiConfig` 新增 `llm: LlmPolicyConfig`（temperature/top_p/seed/max_tokens/strict_audit/store_response）；`load_ci_config` 解析并做范围校验（temperature 0–2、top_p 0–1、seed int、类型错 → `ValueError`，fail-closed）。 |
| `cli/main.py` + `cli/commands/misc.py`（或新 `cli/commands/provenance.py`） | 新增 `yuleosh pipeline provenance <session_dir 或 run_id> [--strict] [--json]`；`yuleosh pipeline run` 增加 `--strict-audit`（等价于 env/config 开关，写入 `session.pipeline_llm_policy`）。退出码：严格档有 FAIL → 1。 |

### 3.3 严格档判定表（决策完备）

| 场景 | 默认档 | 严格档 |
|---|---|---|
| 产物无侧车 | WARN（写 `llm_calls` 摘要缺失事件） | FAIL → 步骤 failed |
| 产物 sha 与侧车不符 | WARN | FAIL |
| 调用记录缺失 / step 不匹配 | WARN | FAIL |
| `temperature != policy.temperature` | 不适用（策略未应用） | FAIL |
| provider 不支持 seed 且 temperature>0 | 记 `best-effort` | FAIL |
| provider 不支持 seed 但 temperature==0 & top_p==1 | 记 `greedy` | PASS（`determinism=greedy`） |
| 发生 provider 降级但已记录 | PASS | PASS（`fallbacks[]` 非空需在报告中可见） |
| 未保存响应原文 | 记 `digest-only` WARN | FAIL（除非 `store_response=false` 显式关闭） |

Volcengine/Anthropic：`seed_supported=false`；DeepSeek/OpenAI/mock：`true`。查表常量放在 `llm_provenance.py`，可由 env 覆盖（`YULEOSH_LLM_SEED_SUPPORTED`）。

## 4. Assumptions & Decisions

1. **默认档零行为变化**：不调整任何现有温度/seed，不改运行结论，避免影响现有测试与用户预期（用户已选"双档"）。
2. 严格档的目标参数默认 `temperature=0 / top_p=1 / seed=20260101`，可由 `ci-config.yaml llm:` 覆盖；覆盖值必须写入证据。
3. 响应原文默认保存（2 MB 上限，超出截断并标记），因为"可审计"要求能复核内容；可用 `store_response=false` 关闭但严格档会判 FAIL。
4. 证据写入全部相对会话目录（`<session_dir>/llm-calls.jsonl`、`llm-responses/`、产物同目录侧车），不引入数据库 schema 变更。
5. 不修改任何 prompt 文本，只记录 prompt 版本指纹。
6. 不做在线重生成比对（用户已明确选静态对账 + replay/evidence 接入）。
7. 严格档失败**只**使该步骤失败，不改变既有 gate 定义；由现有 fail-closed 链路把 run 结论带红。

## 5. Verification

**新增测试**
- `tests/test_llm_provenance.py`：record_call 字段完整性；sidecar 绑定；R1–R7 正/反向；响应超过上限截断；`store_response=false` 的 digest-only 分支；policy 解析优先级（session > env > ci-config > 默认）。
- `tests/test_pipeline_llm_provenance.py`：注入 mock `session.llm_client`，跑单个 LLM 步骤 —— 默认档：产物有侧车、`llm-calls.jsonl` 有记录、运行结论不变；严格档：参数被 policy 覆盖且步骤通过；篡改产物后 `run_internal_verification` 失败。
- `tests/test_replay_llm_provenance.py`：bundle 含 `llm_provenance` 摘要；篡改 `llm-calls.jsonl` → `verify_bundle` 失败。
- `tests/test_ci_config_llm_policy.py`：合法解析；temperature>2 / top_p>1 / seed 非整数 → `ValueError`。

**回归**
```bash
/tmp/yosh-venv/bin/python -m pytest tests/test_llm_provenance.py tests/test_pipeline_llm_provenance.py \
  tests/test_replay_llm_provenance.py tests/test_ci_config_llm_policy.py -q --no-cov -p no:cacheprovider
/tmp/yosh-venv/bin/python -m pytest tests/test_pipeline_stages*.py tests/test_internal_verification*.py \
  tests/test_replay*.py tests/test_evidence*.py tests/test_ci_config*.py tests/test_pipeline_session*.py \
  -q --no-cov -p no:cacheprovider
```

**端到端（mock，无需密钥）**
```bash
cd /root/bcm-verify && OSH_HOME=$PWD python -m yuleosh pipeline run spec.md --mock --only super-analysis,prd
python -m yuleosh pipeline provenance .osh/sessions/<id>            # 期望 exit 0
python -m yuleosh pipeline provenance .osh/sessions/<id> --strict   # mock seed 支持 → exit 0
```

**端到端（真实模型，可选）**
```bash
cd /root/bcm-verify && OSH_HOME=$PWD YULEOSH_LLM_PROVIDER=volcengine LLM_MODEL=doubao-seed-2-2-turbo-261215 \
  ARK_API_KEY=<key> python -m yuleosh pipeline run spec.md --profile safety --only super-analysis,prd --strict-audit
# 期望：llm-calls.jsonl 中 determinism=greedy（volcengine 不支持 seed）、侧车齐全、provenance exit 0
echo 'tampered' >> prd.md && python -m yuleosh pipeline provenance <session> --strict   # 期望 exit 1（R2 sha 不符）
```

## 6. Out of Scope

- 不实现"同参数重生成并比对"的一致性试验（成本高、非确定性不可外推）。
- 不改 prompt 内容、不引入新 LLM provider、不改 gate 定义与阈值。
- 不改桌面端/云端存储；证据仍落在会话目录与 `.osh/` 下。
