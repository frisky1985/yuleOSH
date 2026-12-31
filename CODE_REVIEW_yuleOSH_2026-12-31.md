# yuleOSH 代码审查报告

- 审查对象：`/workspace/yuleOSH-70lm9rti`（git HEAD `2dd7b0e`）
- 审查方式：只读静态分析（未修改任何源码）
- 审查范围：`src/yuleosh`（594 个 Python 文件 / 约 20.9 万行）、`.github/workflows`、`scripts`、`docs/guides`、`frontend`、`desktop`、`vscode-extension`

## 0. 方法与局限（先声明，避免把推断当事实）

已实际执行：目录与规模盘点、25 门 × 104 步骤契约的程序化校验（解析 `GATES` 并核对 `PIPELINE_STEPS`）、47 过程域 profile 统计、前后端路由字面量比对、关键文件的逐行阅读。

**未执行**：pytest / 构建 / 真实流水线运行。沙箱缺少 `cryptography` 等依赖（`import yuleosh.pipeline.step_handlers` 直接报 `ModuleNotFoundError: cryptography`），因此所有涉及运行期行为的结论均为代码推理，已在条目中标注「推断」。文中行号均来自本次实际读取。

---

## 1. 整体风险判断

**结论：工程质量在「门禁聚合算法」这一层明显高于同类项目，但「门禁结论能否真正拦住交付」和「多租户权限边界」两处存在结构性缺陷；以合规为卖点的核心证据链在 CI 中实际上没有生效。当前版本不适合按 README 宣称的「ASPICE 审计可用」对外承诺。**

分维度判断：

| 维度 | 判断 |
| --- | --- |
| 25 道门的聚合语义（worst-wins / stale / not-run） | 良好，fail-closed 设计成熟，有测试守护 |
| 门禁结论对交付的约束力 | **失效**：结论只打印不落地为退出码 |
| 多租户隔离（密钥、审计） | **存在可利用越权** |
| ASPICE 证据链在 CI 中的执行 | **空转**（RTM 门禁恒绿） |
| CI 静态质量门 | 全部 non-blocking，等于无门 |
| 密钥保管与审计链设计 | 设计合理，但实现细节削弱了可验证性 |
| 前端/桌面端契约 | 资源级一致，无明显断裂 |

---

## 2. 最需要先处理的 3 个问题

### ① 门禁结论不参与退出码，UNVERIFIED 会被下游当成成功（阻断）

- `orchestrator.py:1188-1196` 计算 `session.gate_verdict`，`1227-1251` 只把它打印成 🟢/🟡/🔴。
- 但 CLI 退出码只看 `session.status`：`cli/commands/misc.py:925` → `sys.exit(0 if session.status == "completed" else 1)`。
- 后果：G7 全 `skipped`、产物为两天前旧 run、`worst_gate_status=not-run` 时，控制台会打 `⚠️ UNVERIFIED`，而 `echo $?` 仍是 0。任何用 `yuleosh pipeline run` 的脚本/CI 都会放行。这正是 `gates.py:20-23` 注释里记录的 run `57fa80e754ed` 事故的同类复现路径。
- 修复：`gate_verdict.outcome ∈ {unverified, red}` 时返回非 0（或新增 `--require-verified` 并把默认值写进 CI 模板）；`awaiting-signoff` 单独用退出码 3 区分。

### ② 密钥接口跨租户越权：列表泄露 + 按 id 删除（阻断）

- 列表：`api/secrets.py:86` 调用 `list_provider_secrets()` 不传 org；`secret_vault.py:289-293` 原样透传 `None`；`store.py:1528-1533` / `store_pg.py:653-659` 在 `org_id is None` 时返回**全部租户**的 `id/provider/key_name/时间戳`。
- 删除：`api/secrets.py:92-99` → `secret_vault.py:296-300` → `store.py:1543-1548` / `store_pg.py:669-674` 是 `DELETE ... WHERE id=?`，无 `org_id` 条件，且路由未做角色校验。
- 可利用性：任一已登录用户（含最低权限 `member`）可枚举所有租户的密钥元数据，并按自增整数 id 删除其它租户的 LLM Key（造成对方流水线全线 LLM 认证失败）。多租户 SaaS 场景下这是横向越权。
- 测试盲区：`tests/test_secrets.py` 只覆盖同组织路径，无跨租户断言（全文检索 `delete_provider_secret` 仅见同 org 用例）。
- 修复：列表强制 `_eff_org_id()`；删除改为 `DELETE ... WHERE id=? AND org_id=?` 并检查 `rowcount`；接口加 `secrets:write` 权限；补跨租户回归测试。

### ③ CI 里的 ASPICE SWE.4 RTM 门禁恒绿（阻断）

- `ci.yml:367-369` 在 `evidence` job 执行 `bash docs/guides/ci-rtm-check.sh 80 project-docs/spec.md tests/`。
- 但仓库**没有** `project-docs/` 目录；脚本在找不到 spec 且找不到 acceptance matrix 时直接 `exit 0`（`docs/guides/ci-rtm-check.sh:50-61`，输出「RTM CHECK SKIPPED」）。
- 即使补上文件，`python3 -c "from yuleosh.rtm import verify_coverage"` 也会失败——`src/yuleosh/rtm` 模块不存在（已确认目录不存在），落入 fallback：统计 markdown 表格里带 🟢/✅ 的行数（`ci-rtm-check.sh:100-130`），这是**自证式**判定。
- 后果：main 分支每次都报证据链成功，实际未校验任何需求→测试关联。这是「合规平台」最不能出现的情形。
- 修复：缺失输入一律 `exit 1`；用真实 RTM 生成器（需求 ID ↔ 测试 ID 双向解析）替换 emoji 统计；CI 中固定传入存在的路径或直接失败。

---

## 3. 阻断级问题

| 编号 | 问题 | 位置 | 说明 |
| --- | --- | --- | --- |
| B-1 | 门禁结论不影响退出码 | `pipeline/orchestrator.py:1188-1196, 1227-1251`；`cli/commands/misc.py:925` | 见 §2① |
| B-2 | 密钥列表/删除跨租户越权 | `api/secrets.py:86, 92-99`；`secret_vault.py:289-300`；`store.py:1528-1548`；`store_pg.py:653-674` | 见 §2② |
| B-3 | RTM 门禁空转且恒绿 | `.github/workflows/ci.yml:367-369`；`docs/guides/ci-rtm-check.sh:50-61` | 见 §2③ |

---

## 4. 重要级问题

### M-1 约 30 个 `*-review` 步骤的「证据」就是上游生产文件，评审是否独立执行无法证明

- `gates.py:486-487`（`val-review` → `validation-report.md`）、`488-489`（`measurement-review` → `measurement-report.md`）、`516`（`sup1-review` → `qa-plan.md`）、`490-491`、`524-531`、`532-543` 等整张 `_ARTIFACT_CANDIDATES` 表。
- `gates.py:750-763` 的 P0-C 兜底逻辑是「自报成功但找不到任何产物 → 降级 not-run」。由于 review 步骤的候选名与生产步骤同名，**这个兜底对上述步骤失效**：只要 `session.steps` 自报 `completed`，门禁就拿到「有产物」从而判 passed，无法区分「评审真的跑过」和「只有上游文档在」。
- 影响：G11/G12/G14/G15/G16/G17~G24 的「评审」子步骤证据强度低于其宣称的「独立复核」语义。
- 修复（最小改动）：review 步骤产出独立命名的证据（如 `*-review.json`，字段含 `reviewer/verdict/at`），或要求 review 证据与生产证据分目录；`_apply_artifact_overlay` 增加「同一路径已被生产步骤消费则不得作为评审证据」的约束。
- 性质：别名表为**已核实事实**；「可绕过」为**推断**（需构造 `session.json` 或 handler 提前 return 的用例验证）。

### M-2 证据签名校验层在几乎所有非理想路径上都返回「通过」

`evidence/check.py:315-357`：无 manifest → 通过（321）；manifest 不可解析 → 通过（325）；无 `signature` → 通过（329）；有签名但无公钥 → **通过**（335-338）；`cryptography` 未装 → 通过（352-355）；任意异常 → 通过（356-357）。攻击者删除签名或删掉 `signing/public.pem` 即可把「签名无效」降级为「通过」且报告无区分。修复：把「未配置」与「校验通过」拆成两种状态（`skipped` vs `passed`），并在合规报告里显式呈现未签名。

### M-3 审计全局镜像日志的哈希链必然断裂，导致 `verify()` 在 SaaS 场景不可用

`audit/model.py:270-277` 在同一事件写入租户文件与全局文件时，全局副本携带的是**租户链**的 `hash/prev_hash`（`_append_locked_raw`，`313-328`），而 `verify()`（`470-544`）按单个文件顺序重放。只要存在过一个带 tenant 的事件，全局文件的第 2 条事件起 `prev_hash` 就与上一条不一致 → `valid=False`。
`pipeline/internal_verification.py:1206-1214` 又把 `AuditLog(...).verify()`（默认 `tenant=""`，即全局日志）当硬门禁（`audit_hash_chain`），于是 SaaS 部署下这条检查会持续判红，或被使用者学会忽略。代码注释已自认「out of scope」，但下游仍在当硬门禁用，属实现与消费方不一致。修复：全局日志单独维护链锚，或 `verify()` 默认只校验租户文件、把全局镜像标记为不可校验。

### M-4 请求审计表没有租户维度

`api/audit.py:37-45` 的 `audit_log` 表只有 `timestamp/method/path/status_code/ip/duration_ms`，无 `org_id`；查询 `89-97` 无任何租户过滤。任一组织的 admin/auditor 可读取所有租户的请求路径（含项目 id 等标识）。另外，该表是普通 SQLite 表，不进入 `audit/model.py` 的哈希链，与「每个状态变更都产生可验证审计事件」的宣称不一致。修复：加 `org_id` 并在查询中强制过滤；把请求审计并入哈希链日志。

### M-5 C 覆盖率门禁在默认 ASIL=QM 下允许 0% 覆盖率通过

`pipeline/step_handlers/c_coverage_gate.py:255-264`：

```
if _line > 0 or _branch > 0:      # 有数据 → 按阈值判
    ...
elif _asil != "QM":               # 仅非 QM 才因「无覆盖证据」判失败
    all_ok = False
```

而 `_ASIL_POLICY`（`775-781`）中 `QM=(80.0, 70.0)`，且 `_asil_level()` 在无配置时**默认返回 QM**（`784-808`）。所以默认项目里「构建成功 + gcovr 成功 + 覆盖率为 0」时既不进 `if` 也不进 `elif`，`all_ok` 仅由各 phase 的 `success` 决定 → `gate_passed=True`。与 QM 声明的 80/70 阈值自相矛盾（真实场景：测试没跑出 gcda）。修复：`_line==0 and _branch==0` 一律判失败（除非显式 `c_coverage: n/a` 声明）。

### M-6 全部静态/质量门都是 non-blocking，「合规平台」的自动化校验不拦人

| 位置 | 失效方式 |
| --- | --- |
| `ci.yml:207-211` | `python -m yuleosh.ci.run 1 \|\| echo "CI L1 requires LLM API key, skipped"` —— 真实失败被描述成「缺 Key」，永远绿 |
| `ci.yml:239-248` | bandit / mypy `continue-on-error: true` |
| `ci.yml:228-232` | actionlint / yamllint `continue-on-error: true` |
| `ci.yml:322-331` | desktop / frontend `npm audit ... \|\| echo` |
| `ci.yml:149-163` | deploy drift `continue-on-error: true` |
| `codeql.yml:93-104` | semgrep 带 `--error` 但同时 `continue-on-error: true` |
| `honesty-gate.yml:48` | 仓库自检 `\|\| echo "... (non-blocking)"` |

其中 `ci.yml:209` 的 `|| echo "CI L1 requires LLM API key, skipped"` 最危险：它把任何 L1 失败都归因为「没有 LLM Key」，是典型的假绿话术，与平台「诚实性门禁」的定位直接冲突。

### M-7 覆盖率阈值三处不一致，且 e2e 测试永久不执行

- `pyproject.toml:99` `fail_under = 60`；`pytest.ini:10` `--cov-fail-under=5`；`pytest.ini:14` 注释写「fail_under=30」。三处口径不同，注释已过期（实际为 60），审阅者据此判断会出错。
- `ci.yml:175` 与 `177-183` 两次全量跑测试，均永久 `--ignore` 掉 `tests/test_e2e.py`、`test_e2e_pipeline.py`、`test_alpha01_full_flow.py`、`test_alpha02_onboarding.py`、`test_onboarding_e2e.py`、`tests/ci/test_e2e_report_pipeline.py`，其它 workflow 也未运行它们（已检索 `nightly-compose / honesty-gate / release / desktop-packages`）——这 6 个端到端用例在任何 CI 中都不执行。
- `ci.yml:67` matrix 只有 `3.12`，而 `Dockerfile:10,19` 用 `python:3.13-slim`：实际运行的解释器版本没有被 CI 覆盖（`requires-python = ">=3.12,<3.14"`）。
- 同一 job 内跑两遍全量测试（`--no-cov` 一遍 + 覆盖率门禁一遍）也放大了 45 分钟超时的风险。

### M-8 spec 状态机定义但未强制执行；spec 门禁本身是 info 级

- `spec/validate.py:163-175` 定义了 `PROPOSED → APPROVED → IMPLEMENTED → VERIFIED` 迁移规则，但全仓检索 `validate_status_transition` 只有 `tests/` 引用，生产代码**无任何调用**。因此「VERIFIED」只是文本字段，可被直接写成终态，需求审批链在数据上没有约束。
- `ci/gate_policy.py:70` 把 `spec-check` 定为 `GATE_INFO`：spec 校验失败不进入 `session.errors`，也不影响任何门禁状态。对一个以「spec 驱动 + 可追溯」为卖点的平台，这使 SHALL/GIVEN-WHEN-THEN 校验退化为提示。

### M-9 `na_gates` 是「一行环境变量放行硬门禁」的总开关，且不进入审计链

`gates.py:898-937` 的 `declared_na_gates()` 读取 `session.config["na_gates"]` 或环境变量 `OSH_NA_GATES`（逗号分隔）；`classify_run_outcome`（`1021-1127`，判定在 `1067`）对声明为 n/a 的 `skipped/not-run` 门禁直接放行，最终可得出 `green`。记录只写进 `gate-summary.json` 的 `declared_na` 字段。

现实风险：CI 里出现 `OSH_NA_GATES=G7` 即可让集成/MISRA 门禁消失且仍判 GREEN；该豁免既不进 `audit/model.py` 哈希链，也不要求签署。建议：`na_gates` 必须来自受控配置（而非环境变量）并写入审计链；对 `G6/G7/G9` 这类验证类门禁禁止豁免。

### M-10 证据目录约定分裂（`.osh/ci` vs `.yuleosh/reports`）

- ASPICE 检查器硬编码读 `.osh/ci`：`compliance/compliance_checker.py:352, 479, 505, 558, 614, 654, 788, 998`（`_test_suite_passes` 只看 `ci_dir = .osh/ci`，`345-387`）。
- 全仓检索显示 `.osh/ci` **没有任何生产写入方**（只有读取方：`report/exporter.py:35`、`cli/stats.py:276`、`ui/routes/api_routes.py:119`），而 CI/覆盖率/报告产物实际落在 `.yuleosh/reports`（`ci/gcov_coverage.py:298`、`ci/dashboard_writer.py:44,204,231,253`）。
- 同一仓库里 `alm/traceability.py:981-986` 已经用 `_evidence_subdirs()` 做三路径兼容，说明该分裂是已知的。
- 后果（推断，需真实运行确认）：SWE.4/SWE.5/SUP.1/SUP.9 等 BP 的正常产物可能永远匹配不到 → 合规评估长期红；反之，人工在 `.osh/ci/` 放一个 `{"status":"passed"}` 就能满足 `_test_suite_passes`（`363-366`），这是自证缺口。

### M-11 没有跨进程的项目级锁，并发运行会互相覆盖证据

`pipeline/session.py:149,153,209` 只有 `threading.RLock`（同进程）；`_save_lock` 保护的是同一 session 内的写。而多份共享产物路径是固定的：`.yuleosh/reports/c-coverage.json`、`misra-report.json`、`traceability-report.json`（`ci/gcov_coverage.py:298`、`ci/dashboard_writer.py:204,231,253`）。两个并行 run（或 CLI 与桌面端同时跑）会最后写入者覆盖前者证据，而 `gate-summary.json` 的 `artifact_index` 事后只能证明「文件变过」，无法证明属于哪次运行。证据生成侧只有启发式的 `_check_pipeline_not_running`（`evidence/compliance.py:167-`，基于 mtime 推测），不是锁。建议：项目级 `flock` + 运行级产物目录（`reports/<run_id>/`）。

---

## 5. 建议级问题

- **S-1 供应链锁定不足**：`.github/workflows/*.yml` 与 `.github/actions/*/action.yml` 中所有第三方 action 均用可变大版本 tag（`actions/checkout@v7`、`download-artifact@v8`、`upload-artifact@v7`、`github/codeql-action/*@v4`、`actions/setup-python@v6`），未固定 commit SHA；`install.sh:377` 用 `curl -fsSL "$url" | tar xz` 安装且无校验和/签名；`Dockerfile:10,19` 基础镜像未固定 digest，且运行镜像里 `pip install pytest coverage`（`Dockerfile:27`）把测试依赖带进生产镜像。
- **S-2 VSCode 插件命令注入面**：`vscode-extension/src/extension.ts:453`、`488` 用 `execAsync(\`yuleosh misra "${workspaceFolder}"\`)` 拼接 shell 字符串。工作区目录名含 `"`、`$()` 时可执行任意命令（需受害者打开恶意仓库，风险中等）。改为 `execFile('yuleosh', ['misra', workspaceFolder])`。
- **S-3 前端/桌面端测试不进 CI**：全仓 workflow 与 composite action 中没有任何 `jest` / `playwright` / `npm test` 调用（`frontend-build/action.yml` 只做 `npm ci → lint:ratchet → build`），而 `frontend` 下有 `__tests__` 与 Playwright 配置。测试写了但不跑，等于稀缺资产浪费。
- **S-4 主密钥派生方式削弱密钥保管**：`secret_vault.py:201-206` 用 `sha256(YULEOSH_MASTER_KEY or YULEOSH_JWT_SECRET)` 直接当 Fernet 密钥，无 KDF/盐；`server.py` 层面的 JWT secret 复用意味着轮换 JWT 密钥会同时毁掉全部已存 LLM Key（文档 `secret_vault.py:20-21` 承认此行为）。建议强制独立 `YULEOSH_MASTER_KEY` 并用 PBKDF2/Argon2 派生，同时保留旧密钥的 dek 版本号以支持轮换。
- **S-5 Markdown 产物的跳过判定过宽**：`gates.py:662-668` 只要产物前 400 字出现子串 `skipped` 就判 `skipped`。评审报告正文里出现该英文词会被误判（偏严，但会造成门禁状态抖动）。建议用显式 banner 前缀匹配。
- **S-6 证据里自述的阈值与实际判定阈值不一致**：`c_coverage_gate.py:158, 192, 209` 固定写 `"c_fail_under": 70`，而实际判定用 `_asil_policy` 的 `(80,70)/(100,90)...`（`249-252, 775-781`）。审计方读 JSON 会得到错误阈值。
- **S-7 覆盖率子门禁覆盖面窄**：`scripts/coverage_subgate.sh` 只守护 `plugins/sandbox.py`(85%) 与 `llm/client.py`(70%)，而 `sil/*` 被 `pyproject.toml:83-86` 整体 omit（注释自认「历史遗留，恢复前需实测」）。核心的 `pipeline/gates.py`、`evidence/*`、`secret_vault.py` 没有单独下限。
- **S-8 死代码/重复路径**：`c_coverage_gate.py:619-620` 两个候选路径完全相同（复制粘贴）；`spec/validate.py:771` 的 `first.requirements.append(r) if d is not first else None` 用表达式语句做副作用，可读性差且易改错。

---

## 6. 已核实的正向项（避免只报问题）

1. **门禁聚合算法质量高**：`gates.py:323-353` 的 fail-closed（空状态 → `not-run`）、`stale` 优先于 `not-run`、`skipped` 不得被 `passed` 掩盖；`390-426` 的 `artifact_index` 对整目录做 SHA256 防篡改；`712-763` 的「自报成功但无产物 → not-run」。这些是对 `57fa80e754ed` 假绿事故的正确修复，且有对应测试。
2. **25 门 × 104 步骤契约完整**：本次实际解析 `GATES` 得 25 个门、104 个 step_key、无重复、无悬挂，与 `PIPELINE_STEPS` 一一对应；`tests/test_step_handlers_init_deep.py:179-195` 有 `validate_gates_contract` 契约测试守护。
3. **47 过程域声明属实**：`src/yuleosh/compliance/profiles/*.yaml` 中 `id:` 去重后恰好 47 个（SYS.1-5 / SWE.1-6 / SUP.1-10 / MAN.1-6 / ACQ.1-4 / SPL.1-2 / REU.1-2 / PIM.1-3 / VAL.1 / HWE.1-4 / MLE.1-4）。
4. **审计模型实现扎实**：`audit/model.py:289-328` 用 `flock` + `fsync` 在锁内完成「读链锚 → 追加」事务，避免并发断链；`104-113` 的规范化 JSON 哈希覆盖全字段；AI 生成物先作为草稿入链、再由 `sign_ai_generation`（`383-420`）人工签署的设计符合合规语义。
5. **密钥保管的接口设计正确**：只存密文、`GET` 仅返回元数据（`api/secrets.py:83-90`）、`key_name` 白名单（`secret_vault.py:56-66, 247-248`）、per-agent / per-org 的 `ContextVar` 隔离并在每个请求重新绑定（`api/middleware.py:33-45`）。问题只在 B-2 的 org 过滤缺失。
6. **Electron 安全基线正确**：`desktop/main.js:385-387` `contextIsolation:true` / `nodeIntegration:false`；`414-430` 外链只放行 `http(s)` 并 `event.preventDefault()`，窗口内禁止任意跳转。
7. **认证默认 fail-closed**：`ui/auth.py:35-44` 从 `bool(API_KEY)` 改为默认开启认证，仅 `YULEOSH_AUTH_DISABLED=1` 或 `YULEOSH_DESKTOP_MODE=1` 才关闭；`api/middleware.py:151-161` 在缺少 `handler` 上下文时不再伪造已认证用户。
8. **前端↔后端资源级契约一致**：前端/桌面/插件引用的 13 个 `/api/v1/<resource>` 全部在 `api/router.py` 的 `ROUTES`（`89-106`）或 `_LAZY_HANDLERS`（`44-66, 114-123`）中注册，未发现调用不存在资源的情况（`engineer-sidebar.tsx:122` 的 `/api/v1/devices` 只是过时注释，实际调用为 `device-ui`）。
9. **依赖已知 CVE 已在声明中标注**：`pyproject.toml:15-24` 对 msgpack / starlette / click / pillow / tree-sitter 的修复版本都有注释说明来源。

---

## 7. 分级问题速查表

| 级别 | 编号 | 一句话 |
| --- | --- | --- |
| 阻断 | B-1 | 门禁结论不改变退出码，UNVERIFIED 退出 0 |
| 阻断 | B-2 | `/api/v1/secrets` 跨租户列表泄露 + 按 id 越权删除 |
| 阻断 | B-3 | CI 的 RTM 门禁因缺输入恒 `exit 0`，SWE.4 未校验 |
| 重要 | M-1 | 约 30 个 review 步骤用生产步骤产物当证据 |
| 重要 | M-2 | 签名校验无公钥/无签名/异常 → 一律通过 |
| 重要 | M-3 | 审计全局镜像链必然断裂，被 `internal_verification` 当硬门禁 |
| 重要 | M-4 | 请求审计表无租户维度，跨租户可读且不入哈希链 |
| 重要 | M-5 | C 覆盖率门禁在默认 ASIL=QM 下允许 0% 通过 |
| 重要 | M-6 | 所有静态/质量门 non-blocking，`CI L1` 失败被说成「缺 Key」 |
| 重要 | M-7 | 覆盖率阈值 60/5/30 三处不一致；6 个 e2e 永不执行；CI 只测 3.12 而镜像跑 3.13 |
| 重要 | M-8 | spec 状态机未强制执行；`spec-check` 仅为 info 级 |
| 重要 | M-9 | `OSH_NA_GATES` 一行环境变量可放行硬门禁且不入审计链 |
| 重要 | M-10 | `.osh/ci` 与 `.yuleosh/reports` 两套证据约定，前者无写入方 |
| 重要 | M-11 | 无跨进程项目锁，并发 run 共享报告路径互相覆盖 |
| 建议 | S-1~S-8 | 供应链未锁 SHA、插件 `exec` 拼接、前端测试不进 CI、主密钥无 KDF、md 跳过判定过宽、阈值自述不一致、子门禁覆盖窄、死代码 |

---

## 8. 需进一步确认（推断，未实跑验证）

1. **M-10**：`.osh/ci` 无写入方是基于全仓 grep（`src`/`scripts`/`bin`/`Makefile`/`docs`）的结论；若部署时由外部脚本或旧版 CLI 写入，则「永远匹配不到」需修正为「取决于部署方式」。
2. **M-3**：全局镜像链「必然断裂」由 `_append_locked_raw` 写入租户链 hash 推断得出，未用真实多租户数据跑 `verify()` 验证。
3. **M-1**：候选名别名表是事实；「评审未执行也能过门禁」需构造 `session.json` 或让 handler 提前 `return` 的用例确认。
4. **B-2**：跨租户可利用性依赖 `require_auth` 注入的 `current_user.org_id` 是否为空——若某些部署路径 `org_id` 恒为 0，则「漏全部租户」的具体表现会不同，但「删除无 org 条件」的代码事实不变。
5. 全部结论均未经过动态验证：本沙箱缺 `cryptography` 等运行依赖，未执行 pytest 与真实 pipeline。
