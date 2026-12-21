# yuleOSH 可审核证据工作台 — 软件需求规格（PRD）

> **版本**: v1.0.0
> **状态**: 正式规约（重建版，替代已丢失的 v0.x 草案）
> **日期**: 2026-12-21
> **规范文体**: RFC 2119（SHALL / SHALL NOT / SHOULD / MAY）
> **输入源**: 产品方立项陈述 / ASPICE SWE.1–SWE.6、SUP.8–SUP.10 / ASPICE SUP.9 问题解决流程 / 现有 `desktop/issues.py`、`rbac/model.py`、`llm/client.py`

---

## 0. 本文档的地位

本文档是「可审核证据工作台」的唯一需求基线。任何实现、测试、验收结论**SHALL** 能指回本文档的具体需求编号（`REQ-WP-xxx`）。

本文档**SHALL NOT** 被实现反向改写。若实现与本文档冲突，以本文档为准，或显式提交需求变更。

§20 记录已知的实现偏差与开放问题，偏差项在关闭前**SHALL NOT** 被表述为"已按 PRD 完成"。

---

## 1. 核心定位与边界

### 1.1 立项陈述（产品方原话，作为最高约束）

> 我并不想把 yuleOSH 的 agents 变成法官，我更希望让它们产生能被审核的合法材料，让"需求→开发→测试"的整个过程产生的证据物能符合 ASPICE 要求，变成可追溯、可管理，方便审核人员或者生产方更快速地去做评审。

### 1.2 由此导出的三条不可协商原则

| 编号 | 原则 | 含义 |
|:--|:--|:--|
| **P1** | **agents 是证据生产者，不是裁决者** | agent 的产出是"待审核材料"，不是"审核结论"。系统内**不存在**任何由 agent 自动生成的 APPROVED / BASELINED / 合规判定 |
| **P2** | **结论权归人** | 批准、退回、基线冻结、缺陷关闭、合规判断**SHALL** 由可归责的自然人作出，并留痕 |
| **P3** | **可审核优先于自动化** | 当"更自动"与"更可审核"冲突时，选择可审核。不得为了流畅体验而隐藏不确定性、跳过证据复核或美化失败结果 |

### 1.3 agents 允许与禁止的行为

| agents 可以（SHALL/MOY） | agents 禁止（SHALL NOT） |
|:--|:--|
| 起草需求、设计、代码变更说明、测试用例等**详实文档候选** | 生成或填写 APPROVED / REJECTED 评审结论 |
| 按章节骨架产出细颗粒度内容，供人逐条核对 | 声称已获批准、已合规、已认证、已放行 |
| 汇总机器校验发现，指出缺口与不确定点 | 把"机器校验通过"表述为"评审通过"或"可以放行" |
| 辅助定位追溯断裂、影响范围、异常优先级 | 凭空生成执行日志、退出码、PASS 记录、签名、审批人 |
| 起草评审所需的**材料**（范围、依据、待确认项清单） | 替代人作出评审判断，或作为审批链中的签署方 |

### 1.4 与现有模块的关系

| 依赖 | 用途 | 契约级别 |
|:--|:--|:--|
| `desktop/workspace.py` | 项目目录、元数据、产物目录 | 强制 |
| `desktop/issues.py` | 缺陷（SUP.9）状态机复用，禁止另造一套 | 强制 |
| `rbac/model.py` | 角色与动作权限唯一事实来源 | 强制 |
| `llm/client.py` | AI 候选生成的唯一调用入口 | 强制 |
| `evidence/` 既有收集器 | 审核包与报告的一致性口径 | 建议 |

### 1.5 术语

| 术语 | 定义 |
|:--|:--|
| 工作产品（Work Product） | 受治理的版本化工程对象，共 8 类 |
| 修订（Revision） | 不可变的内容快照，只增不改 |
| 机器校验（Machine Check） | 结构化规则扫描，只产出"发现"，不产出结论 |
| 真实执行（Real TestRun） | 以子进程实际运行命令并保留原始字节的证据 |
| 基线（Baseline） | 对已人工批准的精确修订集合的冻结引用 |
| 审核包（Audit Pack） | 单点快照 ZIP，含逐文件 SHA-256，可独立复算 |

---

## 2. 角色与权限

- **REQ-WP-001** 系统**SHALL** 从请求身份解析操作者，**SHALL NOT** 信任请求体中的任何身份字段（`actor_id`、`reporter`、`role` 等）。
- **REQ-WP-002** 未认证请求**SHALL** 返回 401；身份存在但无权限**SHALL** 返回 403。
- **REQ-WP-003** 权限矩阵**SHALL** 直接复用 `rbac/model.py`，**SHALL NOT** 在工作台内自定义第二套角色表。

| 动作 | 允许角色 | RBAC 键 |
|:--|:--|:--|
| 查看对象/队列/追溯/ASPICE 视图 | 全部已认证角色 | — |
| 创建、编辑、AI 生成、建立链接 | admin / developer | `code.edit` |
| 执行 TestRun | admin / developer | `test.run` |
| 批准 / 退回 | admin / reviewer / quality_manager | `review.approve` / `review.reject` |
| 冻结基线 | admin / quality_manager | 基线专用门禁 |
| 生成 / 复算审核包 | admin / reviewer / auditor / quality_manager | `evidence.export` |

- **REQ-WP-004** `viewer` 与 `auditor` **SHALL** 为只读：任何写操作返回 403。
- **REQ-WP-005** 批准与退回**SHALL** 记录操作者标识、角色、时间、所依据的修订号与内容摘要。

---

## 3. 对象模型

- **REQ-WP-010** 系统**SHALL** 提供且仅提供以下 8 类工作产品：
  `Requirement`、`DesignItem`、`CodeChange`、`TestCase`、`TestRun`、`Review`、`Defect`、`Baseline`。

- **REQ-WP-011** 每个对象**SHALL** 至少包含：
  `id`、`object_type`、`title`、`content`、`revision`、`status`、`metadata`、`links`、`machine_check`、`reviews`、`artifacts`、`created_at/by`、`updated_at/by`、`content_sha256`、`definition_sha256`、`record_sha256`。

- **REQ-WP-012** `definition_sha256` **SHALL** 覆盖 `title`、`metadata`、`content`、`steps`，用于判定"工程定义是否变化"；链接、状态、评审记录的变化**SHALL NOT** 改变 `definition_sha256`。

- **REQ-WP-013** `Baseline` 与 `TestRun` **SHALL** 不可编辑：任何直接修改请求返回 400/409。

- **REQ-WP-014** `TestRun` **SHALL NOT** 由普通创建接口产生，只能由真实执行路径创建，防止伪造执行证据。

- **REQ-WP-015** `TestCase` **SHALL** 支持两种等价形态，且二者**SHALL** 都被机器校验接受：
  - (a) 结构化 `steps` 数组，每项含非空 `action` 与 `expected`，至少 3 项；
  - (b) Markdown 正文中的编号步骤，每步含独立「动作：」与「预期：」行，至少 3 步。

  > **当前实现偏差 D-1**：仅接受 (a)，且 `DOCUMENT_SECTIONS` 未登记 `TestCase`，导致 (b) 无法通过校验。详见 §20。

---

## 4. 状态机与人工决策

### 4.1 状态

`DRAFT` → `MACHINE_CHECKED` → `READY_FOR_REVIEW` → `APPROVED` | `REJECTED`；`APPROVED` → `BASELINED`；`APPROVED` / `BASELINED` → `STALE`。

- **REQ-WP-020** 非法状态迁移**SHALL** 被拒绝并返回 409，且**SHALL NOT** 产生部分写入。
- **REQ-WP-021** `APPROVED` 对象**SHALL NOT** 直接回到 `MACHINE_CHECKED`；必须先经修订或失效。
- **REQ-WP-022** 每次状态变更**SHALL** 要求调用方提供 `expected_revision`；不匹配返回 409（乐观并发控制）。

### 4.2 已批准对象的失效语义

- **REQ-WP-030** 对处于 `APPROVED` 或 `BASELINED` 的对象执行内容或定义修改时，该对象**SHALL** 迁移到 `STALE`，并**SHALL** 记录失效原因。
- **REQ-WP-031** 失效**SHALL NOT** 回落为 `DRAFT` —— `DRAFT` 会丢失"曾经获批、现已失效"的审计语义。

  > **当前实现偏差 D-2**：编辑已批准对象后返回 `DRAFT` 而非 `STALE`。详见 §20。

- **REQ-WP-032** 失效传播**SHALL** 事务化覆盖所有下游已批准对象，任一步失败**SHALL** 整体回滚。

### 4.3 人工决策

- **REQ-WP-040** 批准与退回**SHALL** 要求非空评审意见；缺意见返回 400。
- **REQ-WP-041** 决策**SHALL** 绑定当时的 `revision` 与 `record_sha256`；内容事后变化则该决策**SHALL** 自动标记为失效（`valid: false`）。
- **REQ-WP-042** 同一修订上的第二次决策**SHALL** 因修订已推进而返回 409，禁止"旧批准落到新修订"。
- **REQ-WP-043** 决策人标识**SHALL** 非空且**SHALL NOT** 为 `ai` / `system` / `local` 等非归责占位符。

---

## 5. 证据链与双向追溯

- **REQ-WP-050** 链接**SHALL** 双向存储，两端各自记录对方的 `id`、`revision`、`sha256`。
- **REQ-WP-051** 链接类型**SHALL** 受类型矩阵约束；非法组合、自链接、重复链接**SHALL** 被拒绝。
- **REQ-WP-052** 可能形成环的链接**SHALL** 被拒绝。
- **REQ-WP-053** 查询追溯时**SHALL** 判定链接是否仍指向当前修订；漂移**SHALL** 标记 `is_current: false` / `valid: false`，**SHALL NOT** 静默修正。
- **REQ-WP-054** 删除链接**SHALL** 同样使受影响的已批准对象失效。
- **REQ-WP-055** 影响分析**SHALL** 返回下游对象及其层级深度，供评审人员判断波及范围。

### 5.1 执行证据必须自动挂链

- **REQ-WP-056** `TestRun` 真实执行成功后，系统**SHALL** 自动建立 `TestCase` ↔ `TestRun` 的双向版本化链接，无需人工补链。

  > **当前实现偏差 D-3**：执行后未自动建链，用例与执行证据脱钩。详见 §20。

---

## 6. 持久化与事务完整性

- **REQ-WP-060** 每笔变更**SHALL** 生成不可变修订文件；已存在的修订**SHALL NOT** 被覆盖或删除。
- **REQ-WP-061** 多对象变更**SHALL** 通过写前日志（WAL）+ 原子替换提交；中断**SHALL** 在下次打开时回滚到一致状态。
- **REQ-WP-062** 回滚失败**SHALL** 显式标记 `recovery-required` 并阻断后续写入，**SHALL NOT** 静默继续。
- **REQ-WP-063** 事件日志**SHALL** 形成连续哈希链（`sequence` 严格递增、`previous_event_sha256` 衔接），截断或重排**SHALL** 被检测。
- **REQ-WP-064** 每个 `record_sha256`、`current_sha256`、`event_sha256` **SHALL** 可被独立复算并校验。
- **REQ-WP-065** 读取**SHALL** 与写入共用同一项目锁，**SHALL NOT** 暴露半提交状态。
- **REQ-WP-066** 对象 ID 与文件路径**SHALL** 做身份校验；越界路径、符号链接**SHALL** 被拒绝。

---

## 7. 机器校验：只报发现，不作裁决

- **REQ-WP-070** 机器校验**SHALL** 对 `Requirement`、`DesignItem`、`CodeChange`、`TestCase` 检查：
  1. 正文非空白字符数 **≥ 1200**；
  2. 类型必需章节齐备；
  3. 无 `TODO` / `TBD` / `待补充` 等占位标记。
- **REQ-WP-071** 校验结果**SHALL** 为逐条"发现"（code / severity / message），**SHALL NOT** 输出"通过/批准"结论字段。
- **REQ-WP-072** 校验**SHALL** 绑定当时的修订与 `definition_sha256`；内容变化后旧校验**SHALL** 失效。
- **REQ-WP-073** 送审与批准前**SHALL** 重新执行校验，**SHALL NOT** 仅信任已存的历史校验标记。
- **REQ-WP-074** 校验通过**SHALL NOT** 等价于可送审：送审前**SHALL** 额外复核追溯与执行证据。
- **REQ-WP-075** 校验输出**SHALL** 明确声明"机器结果不构成合规结论，最终由人判断"。

### 7.1 详实度阈值说明

1200 非空白字符是**下限兜底**，用于拦截草稿与摘要。该阈值**SHALL NOT** 被表述为"质量达标线"；内容是否足够由评审人判断。

---

## 8. 真实执行证据（TestRun）

- **REQ-WP-080** 执行**SHALL** 以 `argv` 数组 + `shell=False` 调用，**SHALL NOT** 经过 shell 解释；含元字符的参数**SHALL** 保持字面量。
- **REQ-WP-081** stdout / stderr **SHALL** 以原始字节保存，**SHALL NOT** 做有损解码或换行归一化。
- **REQ-WP-082** 每条执行**SHALL** 记录：`argv`、`shell`、`cwd`、起止时间、`duration_s`、`timeout_s`、`timed_out`、`exit_code`、`status`、`error`。
- **REQ-WP-083** `execution.json` **SHALL** 与其他原始产物一同计算 SHA-256 与字节大小，并**SHALL** 记录自身原始字节的摘要。
- **REQ-WP-084** 超时**SHALL** 终止整个进程组（`SIGKILL`），**SHALL NOT** 遗留子进程。
- **REQ-WP-085** 结果映射**SHALL** 严格如下：

| 实际情形 | `status` | 说明 |
|:--|:--|:--|
| 退出码 0 | `PASS` | 唯一可视为通过的情形 |
| 退出码非 0 | `FAIL` | 保留真实退出码 |
| 超时被终止 | `TIMEOUT` | **SHALL NOT** 记为 PASS |
| 无法启动（命令不存在等） | `ERROR` | 记录错误原文 |
| 未执行 / 跳过 | `NOT_RUN` / `SKIPPED` | **SHALL NOT** 记为 PASS |

- **REQ-WP-086** 执行记录**SHALL** 绑定 `TestCase` 的 `id`、`revision`、`content_sha256`、`definition_sha256`。
- **REQ-WP-087** 跨 `TestCase` 复用执行结果**SHALL** 被拒绝。
- **REQ-WP-088** 用例定义变更后，既有执行**SHALL** 失效，**SHALL NOT** 继续用于送审或批准。
- **REQ-WP-089** 送审与批准前**SHALL** 重算原始文件摘要与 `execution.json`，篡改**SHALL** 阻断流程并报告具体文件。
- **REQ-WP-090** 文档正文中出现的 "PASS / 测试通过" 叙述**SHALL NOT** 被当作执行证据；但「预期结果：PASS」作为用例定义**SHALL** 被保留，不得误删。
- **REQ-WP-091** 证据复核**SHALL** 在持有存储锁的提交阶段再执行一次，防止校验与提交之间的竞态。

---

## 9. 基线（SUP.8）

- **REQ-WP-100** 基线**SHALL** 只接纳当前状态为 `APPROVED` 且存在有效人工批准记录的对象。
- **REQ-WP-101** 基线**SHALL** 冻结成员的精确 `revision`、`record_sha256`、`content_sha256`。
- **REQ-WP-102** 基线与成员**SHALL** 在同一事务中生效；任一步失败整体回滚。
- **REQ-WP-103** 已冻结基线**SHALL NOT** 被修改；基线成员后续的 `STALE` 变化**SHALL NOT** 改写基线内容。
- **REQ-WP-104** 基线比对**SHALL** 区分新增、移除、修订变化（含内容是否变化）。
- **REQ-WP-105** 基线详情**SHALL** 提供成员摘要复算结果，供审核人员确认未被篡改。

---

## 10. 缺陷闭环（SUP.9）

- **REQ-WP-110** 缺陷**SHALL** 复用 `desktop/issues.py` 的状态机：`open → analyzed → resolved → verified → closed`，另支持 `rejected`。
- **REQ-WP-111** 跳级迁移（如 `open → closed`）**SHALL** 被拒绝。
- **REQ-WP-112** `verified` 与 `closed` **SHALL** 由具备评审权限的人作出，**SHALL NOT** 由创建者自动完成。
- **REQ-WP-113** 缺陷**SHALL** 记录来源对象，并**SHOULD** 与来源建立版本化追溯链接。
- **REQ-WP-114** 缺陷对象状态**SHALL** 与 issue 状态保持一致，**SHALL NOT** 出现双轨不一致。

---

## 11. 异常队列（评审人员的第一入口）

- **REQ-WP-120** 队列**SHALL** 覆盖且仅覆盖以下 8 类：
  `EVIDENCE_INTEGRITY`、`STALE`、`TEST_FAILED`、`CHECK_FAILED`、`REJECTED`、`TRACE_DRIFT`、`MISSING_TRACE`、`REVIEW_PENDING`。
- **REQ-WP-121** 条目**SHALL** 含对象标识、类别、可读说明与建议动作。
- **REQ-WP-122** 排序**SHALL** 体现风险优先级（证据完整性/失效优先于待评审）。
- **REQ-WP-123** 存储完整性受损时，队列**SHALL** 显式报告完整性异常，**SHALL NOT** 降级为"空队列"。
- **REQ-WP-124** 队列**SHALL NOT** 被当作"质量评分"或"合规结论"。

---

## 12. ASPICE 证据视图（非认证）

- **REQ-WP-130** 视图**SHALL** 覆盖 `SWE.1`–`SWE.6`、`SUP.8`–`SUP.10`。
- **REQ-WP-131** 每个过程域**SHALL** 展示：已映射证据、覆盖计数、缺口说明。
- **REQ-WP-132** 视图**SHALL** 显式标注 `certification: false`、`compliant: null`，并声明最终合规由人判断。
- **REQ-WP-133** 视图**SHALL NOT** 出现"合规""通过认证""达标"等判定性表述。

---

## 13. 审核包（便于外部评审）

- **REQ-WP-140** 审核包**SHALL** 在单一快照点采集：当前对象、全部修订、事件日志、执行原始产物；**SHALL NOT** 混合不同时点的状态。
- **REQ-WP-141** 指定基线时，包内**SHALL** 同时包含冻结成员修订与当前状态，便于对比"批准时"与"之后的变化"。
- **REQ-WP-142** `manifest.json` **SHALL** 对除自身外每个条目记录 SHA-256 与字节大小。
- **REQ-WP-143** 独立复算**SHALL** 校验：条目集合完全一致（无缺失、无多余、无重复）、路径安全、逐项摘要与大小匹配。
- **REQ-WP-144** 复算失败**SHALL** 报告具体条目与原因，**SHALL NOT** 仅返回笼统失败。
- **REQ-WP-145** 审核包**SHALL** 标注"完整性不等于人工批准"。

---

## 14. AI 候选材料生成

- **REQ-WP-150** AI 生成**SHALL** 用于 `Requirement`、`DesignItem`、`CodeChange`、`TestCase` 四类材料的**候选稿**。
- **REQ-WP-151** AI **SHALL NOT** 生成 `Review` 类对象或其结论性内容 —— 评审结论属于人类职责。

  > **当前实现偏差 D-4**：AI 支持 `Review`、不支持 `TestCase`，与 P1/P2 相反。详见 §20。

- **REQ-WP-152** 生成结果**SHALL** 先通过机器校验；未通过**SHALL** 拒绝入库，**SHALL NOT** 用模板文本兜底。
- **REQ-WP-153** 模型不可用、返回空内容或缺 `provider`/`model` 标识时**SHALL** 明确失败，**SHALL NOT** 产生占位文档。
- **REQ-WP-154** 输出含"已批准 / 已基线化 / 已执行测试 / 退出码 0"等伪造治理声明时**SHALL** 拒绝。
- **REQ-WP-155** 「预期结果：PASS」作为用例定义**SHALL** 被保留。
- **REQ-WP-156** 每次生成**SHALL** 记录溯源：`provider`、`model`、`prompt`/`system_prompt`/`context` 及其摘要、原始输出及摘要、候选内容摘要、`token_usage`、`cost`、`duration`、生成人、生成时间。
- **REQ-WP-157** 生成溯源**SHALL** 标注 `human_approval_required: true`。
- **REQ-WP-158** 对既有对象生成新候选**SHALL** 以 CAS 方式写入（`expected_revision`），模型返回后若对象已被他人修改**SHALL** 返回 409，**SHALL NOT** 覆盖他人编辑。
- **REQ-WP-159** AI 候选**SHALL NOT** 自动送审或自动批准。

---

## 15. Desktop API 契约

基址：`/api/v1/desktop/projects/{project_id}/workproducts`

| 方法 | 路径 | 说明 | 权限 |
|:--|:--|:--|:--|
| GET | `/` | 列表，支持 `?type=` 过滤 | 读 |
| POST | `/` | 创建对象 | `code.edit` |
| GET | `/{id}` | 详情 | 读 |
| PATCH | `/{id}` | 编辑，需 `expected_revision` | `code.edit` |
| GET | `/{id}/events` | 事件流 | 读 |
| GET | `/{id}/trace` | 双向追溯与漂移判定 | 读 |
| GET | `/{id}/impact` | 影响分析 | 读 |
| POST | `/{id}/machine-check` | 机器校验 | `code.edit` |
| POST | `/{id}/submit` | 送审 | `code.edit` |
| POST | `/{id}/review` | 批准/退回，需意见 | `review.*` |
| POST/DELETE | `/{source}/trace` | 建链/解链 | `code.edit` |
| POST | `/test-runs/execute` | 真实执行 | `test.run` |
| GET | `/test-runs/{id}/raw?stream=` | 原始产物（base64 + sha + size） | 读 |
| GET/POST | `/baselines` | 列表/冻结 | 冻结需 admin/QM |
| GET | `/baselines/{id}` | 成员与校验 | 读 |
| GET | `/baselines/diff?from=&to=` | 比对 | 读 |
| GET/POST | `/defects` | 列表/登记 | `code.edit` |
| POST | `/defects/{id}/transition` | 流转 | 视目标状态 |
| GET | `/queue` | 八类异常队列 | 读 |
| GET | `/aspice` | 证据视图 | 读 |
| POST | `/audit-pack` | 生成审核包 | `evidence.export` |
| POST | `/audit-pack/verify` | 独立复算 | `evidence.export` |

- **REQ-WP-160** 错误码**SHALL** 语义稳定：400 参数/业务非法、401 未认证、403 无权限、404 不存在、405 方法不允许、409 修订冲突或非法状态迁移。
- **REQ-WP-161** 响应**SHALL** 为 JSON，**SHALL NOT** 泄露服务端堆栈或绝对路径以外的内部细节。
- **REQ-WP-162** 原始产物响应**SHALL** 包含 `encoding: base64`、`data`、`sha256`、`size`；前端**SHOULD** 支持 `data_base64` 作为兼容别名。

---

## 16. 前端工作台

- **REQ-WP-170** 默认视图**SHALL** 以异常队列为先，便于评审人员从风险入口进入。
- **REQ-WP-171** 正文编辑**SHALL** 使用可滚动完整编辑区，**SHALL NOT** 截断为摘要或只读预览。
- **REQ-WP-172** 保存**SHALL** 携带当前 `revision`；冲突时**SHALL** 保留用户草稿并提示刷新。
- **REQ-WP-173** 批准/退回**SHALL** 要求填写意见并二次确认，按钮与提示**SHALL** 明确"人工决定"。
- **REQ-WP-174** 机器校验发现**SHALL** 逐条展示。
- **REQ-WP-175** 执行结果**SHALL** 展示真实 `status`、`exit_code` 与原始日志；`SKIPPED`/`NOT_RUN` **SHALL NOT** 呈现为 PASS。
- **REQ-WP-176** 追溯视图**SHALL** 标出版本漂移并展示影响范围。
- **REQ-WP-177** ASPICE 与审核包视图**SHALL** 展示非认证声明与复算明细。
- **REQ-WP-178** 界面**SHALL** 常驻声明：AI 仅候选、机器校验不是批准、最终合规由人判断。
- **REQ-WP-179** 入口**SHALL** 从桌面治理菜单进入，并复用现有对话框与设计体系。

---

## 17. 非功能需求

- **REQ-WP-180** 所有新增 Python 模块**SHALL** 仅依赖标准库与项目既有依赖。
- **REQ-WP-181** 执行超时默认 **SHOULD** 为 60s，上限**SHALL** 不超过 3600s。
- **REQ-WP-182** 列表与队列接口在 500 对象规模下**SHOULD** 在 1s 内返回（本地环境）。
- **REQ-WP-183** 新增前端文件**SHALL** 通过 `tsc --noEmit` 与生产构建。
- **REQ-WP-184** 新增代码**SHALL** 有对应自动化测试；测试副作用**SHALL NOT** 写入仓库目录。

---

## 18. 验收标准（逐条可测）

| 编号 | 验收断言 | 覆盖需求 | 自动化覆盖 |
|:--|:--|:--|:--|
| AC-01 | 无身份写操作返回 401；viewer 写操作返回 403；请求体伪造 `actor_id` 不生效 | 001–005 | `test_api_rbac_actor_and_vertical_slice`、`test_api_execute_raw_405_404_and_queue_aspice` |
| AC-02 | 同一修订并发批准，第二次返回 409，且旧批准不落到新修订 | 041, 042 | `test_lifecycle_review_binding_comment_role_and_revision_conflict` |
| AC-03 | 编辑已批准对象后状态为 `STALE`，且下游已批准对象同事务失效 | 030–032 | `test_editing_approved_or_baselined_item_is_stale_and_can_be_rechecked`、`test_edit_and_unlink_invalidate_approvals_and_propagate_stale` |
| AC-04 | Markdown 形态 TestCase（含 6 章节 + 3 编号步骤）通过机器校验 | 015 | `test_markdown_test_case_is_a_detailed_document_with_steps` |
| AC-05 | 结构化 `steps` 与 Markdown 编号步骤两种 TestCase 均可送审 | 015 | `test_test_case_requires_three_action_expected_steps`、`test_markdown_test_case_is_a_detailed_document_with_steps` |
| AC-06 | 非 0 退出码 → `FAIL`；超时 → `TIMEOUT`；命令不存在 → `ERROR`；三者均非 PASS | 085 | `test_nonzero_timeout_error_and_shell_injection_are_real_results` |
| AC-07 | 原始 stdout 含非 UTF-8 字节可原样取回，摘要一致 | 081, 083 | `test_real_test_run_preserves_bytes_execution_sha_and_passes` |
| AC-08 | 篡改 `stdout.bin` 或 `execution.json` 后送审/批准被阻断并报出具体文件 | 089, 091 | `test_raw_tamper_definition_change_and_cross_case_reuse_block_submit`、`test_audit_pack_verifies_real_execution_and_execution_json_tamper` |
| AC-09 | 执行成功后 `TestCase` 与 `TestRun` 双向链接自动存在且 `valid: true` | 056 | `test_real_run_and_defect_have_versioned_bidirectional_source_links` |
| AC-10 | 用例定义变更后旧执行不可用于送审 | 086–088 | `test_raw_tamper_definition_change_and_cross_case_reuse_block_submit` |
| AC-11 | 基线只接受 `APPROVED` 成员；基线不可修改；成员后续 STALE 不改写基线 | 100–105 | `test_baseline_freezes_exact_members_is_immutable_and_diffs` |
| AC-12 | 缺陷 `open → closed` 被拒绝；`verified/closed` 需评审权限 | 110–112 | `test_defects_reuse_strict_issue_state_machine`、`test_api_defect_rbac_and_strict_transitions` |
| AC-13 | 队列恒含 8 类键；存储损坏时报告完整性异常而非空队列 | 120–123 | `test_queue_has_eight_categories_and_aspice_makes_no_certification_claim` |
| AC-14 | ASPICE 视图恒有 `certification: false`、`compliant: null`，无判定性表述 | 130–133 | `test_queue_has_eight_categories_and_aspice_makes_no_certification_claim` |
| AC-15 | 审核包条目与 manifest 完全一致；篡改任一条目复算失败并指出文件名 | 140–144 | `test_audit_pack_snapshot_manifest_and_independent_verification`、`test_audit_pack_rejects_extra_missing_unsafe_and_tampered_entries` |
| AC-16 | AI 支持 4 类文档；对 `Review` 的生成请求被拒绝 | 150, 151 | `test_ai_supports_test_case_but_never_auto_approves_or_replaces_human_review`、`evidence-workbench-dialog.test.tsx` |
| AC-17 | AI 返回短文本/占位/伪造批准时拒绝入库且不留模板 | 152–155 | `test_ai_rejects_missing_short_or_fabricated_governance_without_fallback` |
| AC-18 | AI 溯源字段完整，含 `human_approval_required: true` | 156, 157 | `test_ai_generates_real_content_with_complete_provenance` |
| AC-19 | AI 生成期间对象被他人修改，写入返回 409 且不覆盖 | 158 | `test_ai_candidate_revision_uses_cas_after_model_returns` |
| AC-20 | 前端批准需意见且二次确认；`NOT_RUN` 不显示为 PASS；常驻非裁决声明 | 173–178 | `evidence-workbench-dialog.test.tsx`、`evidence-workbench.test.ts` |
| AC-21 | 后端全量回归通过；前端 Jest 全量通过；`tsc` 与生产构建通过 | 183, 184 | CI 全量执行 |

---

## 19. 非目标

- **不**提供 ASPICE 合规自动判定或认证结论。
- **不**用 AI 替代评审、批准、放行。
- **不**把机器校验通过表述为质量达标。
- **不**自动修复被篡改的证据或静默回滚历史。
- **不**在本模块内重建第二套 RBAC 或第二套缺陷状态机。
- **不**追求脱离证据链的"一键合规"。

---

## 20. 实现偏差状态

### 20.1 已关闭偏差

| 编号 | 原偏差 | 违反需求 | 关闭方式 | 关闭证据（测试） |
|:--|:--|:--|:--|:--|
| **D-1** | Markdown 形态 TestCase 无法通过机器校验；`DOCUMENT_SECTIONS` 未登记 `TestCase` | REQ-WP-015 | 登记 `TestCase` 章节；新增 `_markdown_steps` / `_test_case_findings`，结构化与 Markdown 双形态均受检 | `test_markdown_test_case_is_a_detailed_document_with_steps`、`test_test_case_requires_three_action_expected_steps` |
| **D-2** | 编辑已批准对象后回落 `DRAFT`，未进入 `STALE` | REQ-WP-030、031 | `_edit_with_stale_plan` 对 `APPROVED`/`BASELINED` 目标状态置 `STALE` 并写入失效原因，同时清空旧校验与旧批准 | `test_editing_approved_or_baselined_item_is_stale_and_can_be_rechecked`、`test_edit_and_unlink_invalidate_approvals_and_propagate_stale` |
| **D-3** | TestRun 执行后未自动建立 TestCase ↔ TestRun 双向链接 | REQ-WP-056 | `execute_test` 成功后调用 `_link_run_to_case` 自动建链；存储层放开 TestRun 的仅链接更新，并修正指针层 `status`/`machine_check` 继承 | `test_real_run_and_defect_have_versioned_bidirectional_source_links`、`test_real_test_run_preserves_bytes_execution_sha_and_passes` |
| **D-4** | AI 支持 `Review`、不支持 `TestCase`，违反 P1/P2 | REQ-WP-150、151 | 后端引入 `AI_DOCUMENT_TYPES` 四类白名单并显式拒绝 `Review`；前端 AI 类型下拉改为 `AI_KINDS`，不再列出 `Review` | `test_ai_supports_test_case_but_never_auto_approves_or_replaces_human_review`、`evidence-workbench-dialog.test.tsx`（AI 类型不含 Review） |

### 20.2 未关闭偏差

当前无已知未关闭偏差。发现新偏差时**SHALL** 先登记于此再修复。

> 本节状态由自动化测试支撑，不依赖人工口头确认。若对应测试回退，偏差**SHALL** 重新打开。

---

## 21. 开放问题

| 编号 | 问题 | 待定方 |
|:--|:--|:--|
| Q-1 | 1200 非空白字符下限是否需要按文档类型分级 | 产品方 |
| Q-2 | 是否需要"审核包 → 外部评审人"的只读分享链接 | 产品方 |
| Q-3 | 缺陷与变更请求（SUP.10）的联动强度 | 产品方 |
| Q-4 | 基线是否允许多级（项目级 / 交付级） | 质量负责人 |

---

## 22. 需求 → 代码 → 测试 追溯

| 需求域 | 主要实现 | 主要测试 |
|:--|:--|:--|
| 持久化/事务 | `evidence/workproduct_store.py` | `tests/test_workproduct_store.py` |
| 状态机/追溯/执行 | `evidence/workproduct_service.py` | `tests/test_workproduct_service.py` |
| AI 候选 | `evidence/workproduct_ai.py` | `tests/test_workproduct_ai_audit_api.py` |
| 审核包 | `evidence/audit_pack.py` | `tests/test_workproduct_ai_audit_api.py` |
| API/RBAC | `api/desktop_domains/workproducts.py` | `tests/test_workproduct_ai_audit_api.py` |
| 验收对照 | — | `tests/test_workproduct_acceptance.py` |
| 前端工作台 | `frontend/src/lib/evidence-workbench.ts`、`components/desktop/evidence-workbench-dialog.tsx` | `frontend/src/__tests__/evidence-workbench*.test.*` |
