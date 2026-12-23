# yuleOSH 可审核证据工作台 — 软件需求规格（PRD）

> **版本**: v1.1.0
> **状态**: 正式规约（v1.0 的向上扩展；v1.0 全部需求编号与语义保持不变）
> **日期**: 2026-12-21
> **规范文体**: RFC 2119（SHALL / SHALL NOT / SHOULD / MAY）
> **输入源**: 产品方立项陈述 / ASPICE SWE.1–SWE.6、SUP.8–SUP.10、MAN.3 / 现有 `desktop/issues.py`、`rbac/model.py`、`llm/client.py`、`desktop/signature.py`、`evidence/compliance.py`、`aspice/tools/trace_check.py`

### v1.1 变更摘要

v1.1 不推翻 v1.0，而是在其上补齐**平台级视野**与**机器验证深度**。v1.0 的全部需求编号、状态机语义、验收标准继续有效。

| 变更域 | 新增/修改 | 说明 |
|:--|:--|:--|
| 定位与范围 | 新增 §1.6、§1.7 | 区分"平台蓝图"与"本期实现范围"；确立唯一真相源 |
| 职责分离 | 新增 REQ-WP-006~009 | 作者≠审核人、决策签名、豁免留痕 |
| 对象模型 | 新增 REQ-WP-016~019 | `Architecture`/`Component`/`Release` 三类与 `AI_DRAFT` 独立状态 |
| 决策签名 | 新增 §4.4（REQ-WP-044~049） | 复用 `desktop/signature.py`，决策内容可离线验签 |
| 机器锚点 | 新增 REQ-WP-092~099 | 绑定 commit、工具版本、外部报告原始文件、环境快照 |
| 过程域映射 | 修改 REQ-WP-130；新增 REQ-WP-134~139 | 下钻到 BP 级；纳入 MAN.3 |
| 异常队列 | 修改 REQ-WP-120；新增 REQ-WP-125~129 | 由 8 类扩为 10 类 |
| 能力边界 | 新增 §23（REQ-WP-190~195） | 模拟/桩/未执行必须显式标注 |
| 分期交付 | 新增 §24（REQ-WP-200~205） | 以一条真实需求端到端为首期验收 |
| 运行期行为补回 | 新增 REQ-WP-210~215、Q-9~Q-11 | 从 12-19 HTML v0 补回缺口分级、失败重试、撤回留痕、通知、影响排除与完成契约 |

> v1.1 及后续补回需求的实现状态逐项见 §20.3；未明确标为已实现的项，**SHALL NOT** 被计入"已按 PRD 完成"。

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

## 1.6 平台定位与本期范围

### 1.6.1 产品定位

yuleOSH 在本模块内**SHALL** 被定位为：

> **ASPICE 工作产品的生产、追溯、变更影响分析与评审协作平台**，
> 而**SHALL NOT** 被定位为"ASPICE 自动认证工具"或"自动放行器"。

平台承担三件事，且仅承担这三件事：

| 层次 | 职责 | 不承担 |
|:--|:--|:--|
| 证据生产 | 生成详实的**候选材料**，组织成 ASPICE 工作产品形态 | 判定材料是否达标 |
| 追溯管理 | 维护双向、版本化、可遍历的关系与变更影响 | 代替人决定影响是否可接受 |
| 评审协作 | 提供异常优先入口、原始证据跳转、基线与差异 | 作出批准、放行、合规结论 |

### 1.6.2 本期范围与暂缓范围

- **REQ-WP-185** 本期实现范围**SHALL** 限定为：工作产品对象存储、生命周期、追溯、真实执行、基线、缺陷、异常队列、ASPICE 证据视图、审核包、AI 候选生成、Desktop API 与前端工作台。
- **REQ-WP-186** 以下内容**SHALL** 明确列为暂缓范围，**SHALL NOT** 在验收中被计入"已完成"：

| 暂缓项 | 原因 | 归属 |
|:--|:--|:--|
| 流水线各步骤（spec-check / prd / architecture / codegen 等）的改写 | 属既有流水线，不在本模块边界 | 后续独立变更 |
| 知识图谱（KG）重构 | 需先完成 §1.7 的真相源迁移 | 后续独立变更 |
| 176 个 BP 全覆盖 | 首期只做一条端到端链路，见 §24 | 分期交付 |
| 硬件/系统层过程域（SYS.*、HWE.*） | 证据模型不同，需独立设计 | 后续版本 |
| 多项目/多团队并发治理 | 本期单项目作用域 | 后续版本 |

- **REQ-WP-187** 平台**SHALL NOT** 提供任何形式的"一键合规"或"自动放行"入口，包括但不限于：批量批准、自动关闭缺陷、自动冻结基线、自动判定 BP 达成。

---

## 1.7 唯一真相源与既有资产关系（架构决策 ADR-001）

### 1.7.1 决策

- **REQ-WP-067** 工作产品结构化对象存储（`.osh/workproducts`）**SHALL** 为追溯与状态的**唯一真相源**。
- **REQ-WP-068** 所有文档、表格、图谱、报告与打包产物**SHALL** 被视为该真相源的**只读投影**，**SHALL NOT** 反向作为状态或关系的权威来源。
- **REQ-WP-069** 当投影与对象存储不一致时，**SHALL** 以对象存储为准并标记投影为过期；**SHALL NOT** 以文档内容回写或"修正"对象存储。

### 1.7.2 既有资产的角色划分

| 既有资产 | v1.1 后的角色 | 明确不再承担 |
|:--|:--|:--|
| `aspice/tools/trace_check.py` | **一致性校验器**：对投影做机械检查，报告断链 | 追溯关系的权威定义 |
| `docs/compliance/requirement-traceability-matrix.md` | **派生视图**：由对象存储导出，可随时重建 | 对外合规证据、人工维护的真相 |
| `evidence/compliance.py` | **采集与打包器**：按审核包要求收集既有证据 | 生成新事实、判定完整性以外的事情 |
| 知识图谱（KG）模块 | **检索与可视化索引**：加速定位与影响浏览 | 关系与状态的事实来源 |
| MISRA / cppcheck 等外部工具报告 | **客观原始证据**：以原始文件 + SHA 形式归档 | 被解析后的摘要替代原件 |
| 流水线 session steps / audit ledger | **过程日志**：佐证"何时由谁做了什么" | 工作产品的状态权威 |

- **REQ-WP-076** 上述资产**SHALL** 在界面上标明其角色（权威 / 投影 / 校验器 / 采集器），**SHALL NOT** 让审核人员误以为多个来源具有同等权威。
- **REQ-WP-077** 同一事实**SHALL NOT** 同时存在两个可写来源；若历史原因已存在，**SHALL** 尽快降级其中一个为只读投影。

> 本条为架构决策，优先于任何实现便利。违反本条（例如以 Markdown 表格为准回写追溯关系）**SHALL** 被视为缺陷而非特性。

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

### 2.1 职责分离（SoD）

- **REQ-WP-006** 对象的**作者**（含 AI 生成的发起人）**SHALL NOT** 同时作为该对象修订的批准人。
- **REQ-WP-007** 违反 SoD 的批准请求**SHALL** 返回 403，并记录拒绝原因；**SHALL NOT** 静默放行。
- **REQ-WP-008** 若组织确需由同一人兼任，**SHALL** 由 `admin` 显式登记豁免，豁免记录**SHALL** 含理由、范围、有效期与批准人，并**SHALL** 在审核包中单独列出。
- **REQ-WP-009** 基线的**冻结人** **SHOULD NOT** 是集合内全部成员的作者；出现该情形时**SHALL** 在基线详情中提示。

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

### 3.1 v1.1 对象扩展

- **REQ-WP-016** 对象集合**SHALL** 由 v1.0 的 8 类扩展为 11 类，新增：

| 对象 | 对应过程域 | 用途 | 关键字段 |
|:--|:--|:--|:--|
| `Architecture` | SWE.2 | 软件架构元素、接口、资源与分配关系 | `components`、`interfaces`、`allocated_requirements` |
| `Component` | SWE.3 | 详细设计单元与实现边界 | `parent_architecture`、`code_paths`、`unit_constraints` |
| `Release` | SUP.8 | 交付物版本，引用一个或多个基线 | `baseline_ids`、`target_env`、`release_notes` |

- **REQ-WP-017** v1.0 的 `DesignItem` **SHALL** 视为 `Architecture` 与 `Component` 的合并前身；迁移期内**SHALL** 通过 `metadata.design_layer`（`architecture` / `detailed_design`）区分，**SHALL NOT** 在未迁移时同时存在两套并行表达。
- **REQ-WP-018** `Release` **SHALL NOT** 直接包含可编辑对象，只**SHALL** 引用已冻结基线的精确成员。
- **REQ-WP-019** 每个对象**SHALL** 可携带 `process_area`（如 `SWE.4`）与 `bp`（如 `SWE.4.BP1`）映射字段；缺失映射**SHALL** 进入异常队列（见 REQ-WP-125）。

### 3.2 AI 草稿的独立状态

- **REQ-WP-024** AI 生成的对象**SHALL** 以独立状态 `AI_DRAFT` 入库，**SHALL NOT** 与人工草稿共用 `DRAFT`。
- **REQ-WP-025** `AI_DRAFT` **SHALL** 在列表、队列与审核包中可被单独筛选，使审核人员能识别"尚未人工复核的机器生成内容"。
- **REQ-WP-026** `AI_DRAFT` **SHALL NOT** 直接进入 `READY_FOR_REVIEW`；**SHALL** 先经人工确认转为 `DRAFT`（视为人工接管）或直接编辑（编辑即视为接管）。

---

## 4. 状态机与人工决策

### 4.1 状态

`AI_DRAFT` → `DRAFT` → `MACHINE_CHECKED` → `READY_FOR_REVIEW` → `APPROVED` | `REJECTED`；`APPROVED` → `BASELINED`；`APPROVED` / `BASELINED` → `STALE`；`BASELINED` → `SUPERSEDED`。另允许 `DRAFT` → `WITHDRAWN`（仅未提交草稿，保留全部历史，见 REQ-WP-212）。

- **REQ-WP-023** `SUPERSEDED` **SHALL** 表示"该修订曾被基线化，但已被同对象的新基线修订取代"；它**SHALL NOT** 与 `STALE` 混用——`STALE` 是"失效待重审"，`SUPERSEDED` 是"已被新版本正式替代"。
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

### 4.4 决策签名与可验证性

- **REQ-WP-044** 批准与退回**SHALL** 生成决策签名，**SHALL** 复用 `desktop/signature.py` 的既有签名机制，**SHALL NOT** 另造一套。
- **REQ-WP-045** 签名内容**SHALL** 至少覆盖：`decision`、`object_id`、`revision`、`record_sha256`、`comment`、`actor_id`、`role`、`decided_at`。
- **REQ-WP-046** 签名**SHALL** 可离线独立验证；审核包**SHALL** 附带验证方法与必要字段。
- **REQ-WP-047** 对象内容或决策内容事后变化时，签名**SHALL** 被判定为无效，并在追溯视图与异常队列中显式报告。
- **REQ-WP-048** 签名密钥不可用时**SHALL** 明确标记 `unsigned` 并给出原因，**SHALL NOT** 静默按"已签名"处理。
- **REQ-WP-049** 缺少有效签名的批准**SHALL NOT** 被纳入基线；如需临时放行，**SHALL** 走 §2.1 的豁免登记。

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

### 8.1 溯源锚点（v1.1 新增）

> 仅有"命令 + 原始日志"不足以回答"这次结果对应哪一版代码、哪一个工具"。以下锚点是机器验证的落地条件。

- **REQ-WP-092** 每条 `TestRun` **SHALL** 记录 `commit_sha`；确实无法确定时**SHALL** 显式记为 `unknown`，**SHALL NOT** 猜测或留空。
- **REQ-WP-093** 每条 `TestRun` **SHALL** 记录 `tool_versions`，至少含：测试框架版本、被测工具版本（如 cppcheck）、编译器/解释器版本。
- **REQ-WP-094** 外部工具产生的报告（如 cppcheck XML/JSON、pytest junit、覆盖率 XML）**SHALL** 以**原始文件**归档并记录 SHA-256 与大小；解析结果**SHALL** 能回指原始文件中的位置（行号或节点路径）。
- **REQ-WP-095** 每条 `TestRun` **SHALL** 记录环境快照 `env`（操作系统、架构、关键依赖版本），供复现判断。
- **REQ-WP-096** 未绑定 `commit_sha` 或工具版本缺失的执行**SHALL** 标记 `provenance_incomplete: true`，并**SHALL NOT** 作为基线成员。
- **REQ-WP-097** 解析器**SHALL NOT** 修改原始报告；解析失败时**SHALL** 保留原件并标记 `parse_error`，**SHALL NOT** 用摘要替代原件。
- **REQ-WP-098** 覆盖率、静态分析计数等派生指标**SHALL** 标注其来源文件与工具版本，**SHALL NOT** 作为无出处的独立数字呈现。
- **REQ-WP-099** 同一 `commit_sha` 上的多次执行**SHALL** 全部保留为独立记录，**SHALL NOT** 以"最新一次"覆盖历史。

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

- **REQ-WP-120** 队列**SHALL** 覆盖且仅覆盖以下 10 类（v1.1 由 8 类扩展）：
  `EVIDENCE_INTEGRITY`、`STALE`、`TEST_FAILED`、`CHECK_FAILED`、`REJECTED`、`TRACE_DRIFT`、`MISSING_TRACE`、`REVIEW_PENDING`、`AI_UNREVIEWED`、`BP_UNMAPPED`。
- **REQ-WP-121** 条目**SHALL** 含对象标识、类别、可读说明与建议动作。
- **REQ-WP-122** 排序**SHALL** 体现风险优先级（证据完整性/失效优先于待评审）。
- **REQ-WP-123** 存储完整性受损时，队列**SHALL** 显式报告完整性异常，**SHALL NOT** 降级为"空队列"。
- **REQ-WP-124** 队列**SHALL NOT** 被当作"质量评分"或"合规结论"。
- **REQ-WP-125** `BP_UNMAPPED` **SHALL** 表示对象缺少 `process_area` / `bp` 映射；该情形**SHALL NOT** 被静默忽略，因为无映射的证据无法进入 ASPICE 过程域视图。
- **REQ-WP-126** `AI_UNREVIEWED` **SHALL** 表示存在处于 `AI_DRAFT`、尚未被人工接管的材料；该类**SHALL** 在列表中显示生成来源与生成时间。
- **REQ-WP-127** `provenance_incomplete`（缺 `commit_sha` 或工具版本）的执行**SHALL** 归入 `EVIDENCE_INTEGRITY`，**SHALL NOT** 新增第 11 类。
- **REQ-WP-128** 每条队列项**SHALL** 支持一键跳转到对应对象的原始证据，**SHALL NOT** 只给出结论性描述。
- **REQ-WP-129** 队列**SHALL NOT** 提供"一键全部忽略/全部关闭"入口；关闭异常**SHALL** 逐项留下理由与操作人。

### 11.1 缺口等级与处置影响（从 v0 补回）

- **REQ-WP-210** 每条队列项**SHALL** 标注且仅标注 `BLOCKING` / `PENDING` / `INFO` 一级，并给出建议动作与对提交/基线的影响。`EVIDENCE_INTEGRITY`、`STALE`、`TEST_FAILED`、`CHECK_FAILED`、`REJECTED`、`TRACE_DRIFT` 为 `BLOCKING`；`MISSING_TRACE`、`REVIEW_PENDING`、`AI_UNREVIEWED`、`BP_UNMAPPED` 为 `PENDING`；`INFO` 只表示不影响状态流转的建议。等级**SHALL NOT** 新增第 11 类异常，也**SHALL NOT** 被解释为质量评分或合规结论。范围内存在 `BLOCKING` 时**SHALL** 阻止相关提交或基线冻结；`PENDING` 是否阻断由对应生命周期规则决定；`INFO` **SHALL NOT** 阻断。

---

## 12. ASPICE 证据视图（非认证）

- **REQ-WP-130** 视图**SHALL** 覆盖 `SWE.1`–`SWE.6`、`SUP.8`–`SUP.10` 与 `MAN.3`（v1.1 纳入项目管理过程域）。
- **REQ-WP-131** 每个过程域**SHALL** 展示：已映射证据、覆盖计数、缺口说明。
- **REQ-WP-132** 视图**SHALL** 显式标注 `certification: false`、`compliant: null`，并声明最终合规由人判断。
- **REQ-WP-133** 视图**SHALL NOT** 出现"合规""通过认证""达标"等判定性表述。

### 12.1 BP 级下钻（v1.1 新增）

> 只到过程域的覆盖视图无法支撑审核——审核人员问的是"SWE.4 的哪个 BP 有证据"。

- **REQ-WP-134** 视图**SHALL** 支持三层下钻：过程域 → BP（Base Practice）→ 具体证据对象。
- **REQ-WP-135** 每个 BP **SHALL** 展示：已映射对象数量、这些对象的最新评审状态、缺口说明。
- **REQ-WP-136** `MAN.3` **SHALL** 映射到既有的项目计划、风险、里程碑与问题记录，**SHALL NOT** 为满足视图而另造一套项目管理对象。
- **REQ-WP-137** BP 清单**SHALL** 来自版本化的过程域定义文件（如现有 `compliance/profiles/*.yaml`），**SHALL NOT** 硬编码在前端或服务端逻辑中。
- **REQ-WP-138** 无证据的 BP **SHALL** 显示为"无证据"，**SHALL NOT** 从视图中隐藏或折叠为通过。
- **REQ-WP-139** BP 级覆盖结果**SHALL** 可被打包进审核包，供外部评审离线查看。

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
| POST | `/test-runs/execute` | 执行并记录 `execution_mode` 与可选外部报告；非 REAL 不得作为真实验证证据 | `test.run` |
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

### 17.1 运行期恢复与治理（从 v0 补回）

- **REQ-WP-211** 工具超时、不可用或非零退出**SHALL** 保留当次 TestRun 与原始字节；重试**SHALL** 通过 `retry_of` 指向同一 TestCase 的既有执行，生成新的 TestRun 与递增 `attempt`，**SHALL NOT** 覆盖失败历史。评审提交冲突**SHALL** 返回 409，不得把旧评审落到新修订；基线与导出失败**SHALL NOT** 留下半成品或成功标识；AI 服务失败**SHALL NOT** 改写已有材料，操作者可转人工编辑。
- **REQ-WP-212** 删除入口**SHALL** 实现为保留审计的撤回：仅未提交的 `DRAFT` 可撤回，撤回后状态为 `WITHDRAWN`，并记录理由、操作者与时间；全部不可变修订与事件**SHALL** 保留。`AI_DRAFT` **SHALL** 先由人接管为 `DRAFT`；已提交、已批准、已基线对象及 TestRun **SHALL NOT** 被删除或撤回，只能通过新修订、`STALE` 或 `SUPERSEDED` 表达后续关系。保留期限与归档位置见 Q-11，未定前**SHALL NOT** 承诺固定年限。
- **REQ-WP-213** 提交评审、人工退回、证据失效、缺陷重开与基线完成**SHALL** 在项目内生成任务通知，通知**SHALL** 只提供对象入口，**SHALL NOT** 携带批准/放行动作。通知**SHALL** 按项目隔离，并按责任人或授权角色过滤；只读审核方仍受既有项目权限约束。本期通知仅指平台内收件箱，不声称已接入邮件或 IM。
- **REQ-WP-214** 可归责的评审角色**MAY** 将当前影响分析中的某一项标记为"经评审不受影响"，但**SHALL** 记录非空理由、操作者、来源对象的精确 revision 与 `record_sha256`。排除只影响当前影响清单的呈现，**SHALL NOT** 删除追溯链接或改写对象；来源对象产生新修订后旧排除**SHALL** 自动失效，历史排除**SHALL** 仍可在事件审计中查询。
- **REQ-WP-215** 平台**SHALL** 将 v0 产品契约落成可检查的完成条件：创建/导入材料或已批准对象变更时进入评审旅程；对给定范围分别报告"材料已人工批准""无范围内 BLOCKING""原始证据可读取""存在覆盖精确修订的基线"。只有范围全部存在、证据可读且存在精确覆盖基线时才可标记 `complete=true`；该字段只表示产品旅程完成，**SHALL NOT** 表示 ASPICE 合规或放行。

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

### 18.1 v1.1 新增验收标准（覆盖情况见 §20.3）

| 编号 | 验收断言 | 覆盖需求 |
|:--|:--|:--|
| AC-22 | 作者尝试批准自己的对象返回 403；admin 豁免需记录理由、范围与有效期并出现在审核包 | 006–009 |
| AC-23 | 决策可离线验签；`comment` 或 `record_sha256` 被篡改后签名判定无效并在队列中报告 | 044–049 |
| AC-24 | AI 生成对象状态为 `AI_DRAFT`，可被单独筛选；未经人工接管不能被送审 | 024–026 |
| AC-25 | 投影（Markdown/Excel/KG）与对象存储不一致时以存储为准，且投影被标记过期、不回写 | 067–077 |
| AC-26 | `TestRun` 记录 `commit_sha`、`tool_versions`、`env`；缺失者标 `provenance_incomplete` 且不能进入基线 | 092–096 |
| AC-27 | 外部工具报告以原件 + SHA 归档；解析结果可回指原件位置；解析失败保留原件并标 `parse_error` | 094, 097, 098 |
| AC-28 | ASPICE 视图可下钻到 BP；无证据 BP 显示"无证据"而非隐藏或折叠为通过 | 134, 135, 138 |
| AC-29 | `MAN.3` 有证据映射，且复用既有项目计划/风险/里程碑对象而非另建 | 130, 136 |
| AC-30 | 模拟/桩/未执行产物标 `SIMULATED`/`STUBBED`/`NOT_EXECUTED`，且不能作为验证证据进入基线 | 190–195 |
| AC-31 | 异常队列恒含 10 类，含 `AI_UNREVIEWED` 与 `BP_UNMAPPED`，且无"一键全部忽略" | 120, 125–129 |
| AC-32 | 首期端到端切片：一条真实需求贯通 SWE.1→SWE.2→SWE.3→SWE.4，每个结论可跳到原始证据 | 200–205 |

---

## 19. 非目标

- **不**提供 ASPICE 合规自动判定或认证结论。
- **不**用 AI 替代评审、批准、放行。
- **不**把机器校验通过表述为质量达标。
- **不**自动修复被篡改的证据或静默回滚历史。
- **不**在本模块内重建第二套 RBAC 或第二套缺陷状态机。
- **不**追求脱离证据链的"一键合规"。
- **不**建立第二套追溯真相源，也**不**以文档内容回写对象状态（v1.1）。
- **不**在首期声称覆盖 176 个 BP（v1.1，见 §24）。
- **不**把模拟、桩或未执行的产物当作验证证据（v1.1，见 §23）。
- **不**提供"一键全部忽略""批量盲签"等削弱审核判断力的入口（v1.1）。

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

### 20.3 v1.1 新增需求的实现状态

以下需求为 v1.1 新增，未完成项**SHALL NOT** 计入完成度。在全部实现并通过 AC-22 ~ AC-32 之前：

- 本模块**SHALL NOT** 被表述为"已按 PRD v1.1 完成"；
- 审核包**SHALL** 标注适用的 PRD 版本与未实现项。

| 需求组 | 编号 | 状态 | 阻塞的验收 |
|:--|:--|:--|:--|
| 职责分离 SoD（作者不得自批） | 006, 007 | **已实现**（批准时校验 `created_by`，违反返回 403 并写入 `sod-review-denied` 事件；未登记有效豁免的自批仍一律拒绝） | AC-22 已覆盖 |
| SoD 豁免登记与冻结人提示 | 008, 009 | **已实现**（仅可归责且非占位身份的 admin 可通过 `POST /{id}/sod-exemption` 登记；理由、对象/当前修订/作者范围、未来有效期与批准人写入事件链，批准记录引用豁免 ID；过期、跨对象或跨修订不得使用，并在批准事务锁内再次校验同一豁免；审核包以 `sod-exemptions.json` 和索引单独列出；冻结人是全部成员作者时，Baseline 保存 `sod_warnings` 并在详情提示，不自动阻断或放行） | AC-22 已覆盖；后端/API/前端专项测试 |
| 对象扩展（Architecture/Component/Release） | 016–019 | **已实现**（新增三类对象；Architecture/Component 受详实文档机器校验；Release 仅引用已冻结基线并固定成员修订快照；DesignItem 迁移期以 `metadata.design_layer` 区分，且同一需求禁止 DesignItem 与 Architecture 并行表达；新类型纳入 BP_UNMAPPED 与 BP 视图） | AC-28 相关 |
| AI 草稿独立状态与人工接管 | 024–026 | **已实现**（`AI_DRAFT` 独立入库、不可直接送审、机器校验不改变状态、接管或编辑即转 `DRAFT` 并留痕） | AC-24 已覆盖 |
| 决策签名（生成/离线验签/失效检测/基线门禁） | 044–047, 049 | **已实现**（复用 `desktop/signature.py`，篡改即失效，无有效签名不得入基线） | AC-23 已覆盖 |
| 签名器不可用时的 `unsigned` 显式标注 | 048 | **已实现**（签名异常或空结果写入 `status=unsigned`、`unsigned=true` 与具体原因；验签状态、API、对象评审界面和审核包索引均显式展示，无有效签名的批准仍被基线拒绝） | AC-23 已覆盖；后端/API/前端专项测试 |
| 真相源与投影降级 | 067–069, 076–077 | **已实现**（`evidence/workproduct_projections.py`：从对象存储生成 Markdown/Excel/KG 只读投影；记录源摘要与文件 SHA，源变化或投影被改动均标过期；无投影回写路径；界面明确标注权威/投影/校验器/采集器角色） | AC-25 已覆盖 |
| BP 级映射与 MAN.3 | 130, 134–139 | **已实现**（`evidence/aspice_view.py`：过程域→BP→证据三层下钻；BP 清单来自 `compliance/profiles/*.yaml`；无证据 BP 显示「无证据」；MAN.3 复用项目计划/里程碑/风险/问题记录；审核包携带 BP 级覆盖。v1.1 补充：执行证据按 `test_level`（UNIT/INTEGRATION/QUALIFICATION）分别归属 SWE.4.BP1/SWE.5.BP3/SWE.6.BP2，未声明层级不占位；非 MAN.3 过程域统一纳入 BP 声明产出文件（仅登记存在与 SHA）；每个 BP 显式 `checks_evaluated=false`，界面注明"有证据≠BP 通过"） | AC-28、AC-29 已覆盖 |
| 全量过程域呈现（47 域 / 176 BP） | 134, 137, 186, 201 | **已实现（仅呈现与缺口，不含覆盖声明）**：视图范围由 profile 决定，不再硬编码 10 个过程域；逐过程域标注证据模型（`workproduct` / `risk_reuse` / `file_only` / `deferred`）。SYS/HWE/MLE 共 13 个过程域标为 `deferred` 并提示"证据模型尚未设计（§1.6.2 暂缓）"，只登记声明文件是否存在；MAN.5 复用既有风险登记（无 mitigation 不计为响应证据）。默认项目 0 覆盖、无任何默认证书或合规值；**SHALL NOT** 据此声称 176 BP 已全覆盖 | AC-28 相关（覆盖声明仍受 REQ-WP-201 限制） |
| 机器溯源锚点（采集与基线门禁） | 092, 093, 095, 096 | **已实现**（commit/工具版本/环境采集、`provenance_incomplete`、基线拒绝不完整证据） | AC-26 已覆盖 |
| 外部报告原件归档与解析回指 | 094, 097, 098 | **已实现**（原件+SHA 归档、cppcheck/junit/cobertura 解析并可回指文件与行、解析失败保留原件、审核包可复算原件篡改） | AC-27 已覆盖 |
| 重复执行历史保留 | 099 | **已实现**（同一 `commit_sha` 的多次执行各自成为独立 `TestRun`：原始字节按执行归档、对象列表与 TestCase 双向链接均保留全部执行、审核包逐条收录；无"最新一次"覆盖路径） | `test_every_execution_on_same_commit_is_retained_not_overwritten` |
| 审核包标注 PRD 版本与未实现项 | §20.3 前置义务 | **已实现**（`prd-status.json` 与 `index.html` 标注适用 PRD `v1.1.0`、未实现项（REQ-WP-205/186）与未决开放问题（Q-1~Q-6）；`manifest.json` 同步携带 `prd` 摘要，二者随快照纳入 SHA-256，可独立复算） | `test_audit_pack_annotates_prd_version_and_unimplemented_items` |
| 能力边界标注（执行性质/工具缺失/非真实清单） | 190, 191, 193, 195 | **已实现**（`execution_mode` 白名单、非 REAL 与 `TOOL_UNAVAILABLE` 禁入基线、审核包单列非真实执行项） | AC-30 已覆盖（执行层） |
| SIL 模拟声明与覆盖率/静态分析"未测量" | 192, 194 | **已实现**（`SilResult`、CI SIL JSON、采集结果及 yuleASR 看板统一携带/展示 `SIMULATED` 与非完成声明；TestRun API 透传执行模式和外部报告；Cobertura 按实际比率字段生成 `MEASURED/UNMEASURED`，空报告不算已测量；ASPICE、审核包、代码覆盖率报告及 yuleASR 看板的缺失指标显示「未测量」，缺少 cppcheck 报告时静态分析亦为「未测量」，真实 0 值保持为 0） | AC-30 已覆盖；REQ-WP-194 后端/API/前端专项测试 |
| 分期交付与端到端切片 | 200–205 | **部分实现**（AC-32 自动验收贯通一条真实需求链路：Q-8 已定为 RS-005「追溯与证据链」，Requirement→SWE.2→SWE.3→CodeChange→TestCase，并覆盖 SUP.8/9/10；每个对象给出精确修订/SHA 证据引用，TestRun 可读取原始字节；链路可导出并独立复算审核包。**视图内 34 个 BP 在示范项目上均可追到真实文件或受治理对象**，空白项目为 0 覆盖；该覆盖仅表示"证据存在"，不表示 BP 的 check 已通过，也不涉及 SYS/HWE/MLE/ACQ/SPL/VAL 等本期暂缓过程域。REQ-WP-204 已补交**真实项目数据**样例 `docs/acceptance/audit-pack-RS-004.zip`：需求取自 `docs/spec.md:109-137`，链路 Requirement→Architecture→Component→CodeChange→TestCase→TestRun，真实 pytest 执行绑定提交 `8f2332a`，包可独立复算；该样例当前为待评审材料（对象为 `READY_FOR_REVIEW`，无人工批准、无基线），因此不表示期次完成。REQ-WP-205 的独立模拟评审尚未由人执行） | AC-32 已覆盖；REQ-WP-204 已交付真实数据样例、REQ-WP-205 待独立人工验收 |
| 独立模拟评审记录归档 | 205 | **机制已实现，评审未执行**（`evidence/acceptance_review.py`：校验评审人可归责、未参与实现声明、起止时间与耗时、评审动作、受阻点、未通过项与依据、被评审材料 SHA；`PASS` 无依据一律拒绝；归档为 `.osh/acceptance/independent-review-*.json` 不可变文件并可由 `GET/POST /workproducts/acceptance-reviews` 查询与提交。评审请求材料 `docs/acceptance/independent-review-request-RS-004.json` 已按指定评审人张三（QA Lead）准备，独立性声明与结论留待其本人填写。**尚未由真实且未参与实现的人完成评审**，因此本项不计入完成） | 待独立人工验收 |
| 异常队列扩展至 10 类 | 120, 125–129 | **已实现**（新增 `AI_UNREVIEWED`、`BP_UNMAPPED`；溯源缺失归入 `EVIDENCE_INTEGRITY`；每项可定位对象） | AC-31 已覆盖 |
| 缺口三级分类 | 210 | **已实现**（队列保留 10 类并附 `BLOCKING/PENDING/INFO`、建议动作、处置影响和证据入口；基线冻结在锁内重算阻断证据；前端显示等级） | `test_queue_has_three_levels_actions_and_blocking_order`、前端专项测试 |
| 失败恢复与重试 | 211 | **已实现**（`retry_of` 限同一 TestCase，生成新不可变 TestRun 与递增 `attempt`；既有 409、WAL 回滚、导出失败与 AI 失败语义保留） | `test_failed_execution_retry_creates_new_immutable_run`、API 重试测试 |
| 审计保留与草稿撤回 | 212 | **已实现（保留期限按 Q-11 已决：不承诺固定年限，修订与事件永久保留、不物理删除）**（仅未提交 DRAFT 可 `WITHDRAWN`；理由/操作者/时间入事件链） | `test_only_unsubmitted_draft_can_be_withdrawn_with_retained_history`、API 权限测试 |
| 项目内任务通知 | 213 | **已实现（仅 IN_APP）**（从同一事件链派生提交/退回/失效/缺陷重开/基线通知，按责任人和角色过滤；只有对象入口；`external_delivery=NOT_CONFIGURED`） | `test_notifications_are_scoped_and_completion_requires_exact_baseline`、前端通知测试 |
| 影响排除留痕 | 214 | **已实现**（评审角色填写理由并绑定来源 revision/record SHA；只过滤当前影响清单，不删链接；新修订自动失效，历史事件可查；前端显示失效状态） | `test_impact_exclusion_is_reasoned_audited_and_expires_on_new_revision`、前端交互测试 |
| 产品完成契约 | 215 | **已实现**（`completion` 按范围报告人工决定、阻断项、原始证据可读性与精确基线；`complete` 不代表合规或放行） | 同上及 API completion 测试 |

> v1.0 的 AC-01 ~ AC-21 已由现有测试覆盖；v1.1 各项的覆盖情况以上表状态为准，标为未实现的项不得计入完成度。

---

## 21. 开放问题

| 编号 | 问题 | 待定方 |
|:--|:--|:--|
| Q-1 | 1200 非空白字符下限是否需要按文档类型分级 | 产品方 |
| Q-2 | 是否需要"审核包 → 外部评审人"的只读分享链接 | 产品方 |
| Q-3 | 缺陷与变更请求（SUP.10）的联动强度 | 产品方 |
| Q-4 | 基线是否允许多级（项目级 / 交付级） | 质量负责人 |
| Q-5 | `DesignItem` 迁移到 `Architecture`/`Component` 是原地改名还是双写过渡期 | 架构负责人 |
| Q-6 | 决策签名使用对称 HMAC 还是非对称签名（便于外部独立验签） | 安全负责人 |
| Q-7 | `MAN.3` 的 BP 映射粒度：复用现有风险/里程碑对象，还是补充独立的项目计划对象 | 已决：复用既有项目计划/里程碑/风险/问题记录（REQ-WP-136，见 §12.1 与 `evidence/aspice_view.py`） |
| Q-8 | 首期端到端切片选取哪一条真实需求作为示范链路 | 已决：**RS-005「追溯与证据链」**（`docs/spec.md:139-142`）；AC-32 示范链路与 `docs/acceptance/audit-pack-RS-005.zip` 均以该需求为起点 |
| Q-9 | 哪些对象类型必须独立评审，是否由流程模板按类型配置 | 已决：所有对象类型一律要求非作者评审（`review` 内强制 `created_by != reviewer`）；按类型配置不纳入 v1.1 |
| Q-10 | 是否允许带已登记偏差建立基线；当前实现默认阻断 | 已决：v1.1 保持阻断。基线只接受当前 `APPROVED` 且决策签名有效的成员；已登记偏差必须先整改并重新批准，不得直接入基线 |
| Q-11 | 证据保留期限、归档位置与法律签署要求；未定前不得承诺固定年限 | 已决：不承诺固定年限。不可变修订、事件链与证据原件永久保留且不物理删除；若后续法务提出具体年限要求，另行提交需求变更 |

---

## 22. 需求 → 代码 → 测试 追溯

| 需求域 | 主要实现 | 主要测试 |
|:--|:--|:--|
| 持久化/事务 | `evidence/workproduct_store.py` | `tests/test_workproduct_store.py` |
| 状态机/追溯/执行 | `evidence/workproduct_service.py` | `tests/test_workproduct_service.py` |
| AI 候选 | `evidence/workproduct_ai.py` | `tests/test_workproduct_ai_audit_api.py` |
| 审核包 | `evidence/audit_pack.py` | `tests/test_workproduct_ai_audit_api.py` |
| ASPICE BP 视图 | `evidence/aspice_view.py` | `tests/test_workproduct_acceptance.py`、`tests/test_workproduct_service.py` |
| 真相源与只读投影 | `evidence/workproduct_projections.py` | `tests/test_workproduct_acceptance.py`、`tests/test_workproduct_ai_audit_api.py` |
| 独立评审记录 | `evidence/acceptance_review.py` | `tests/test_workproduct_acceptance.py`、`tests/test_workproduct_ai_audit_api.py` |
| SoD 豁免与冻结人提示 | `evidence/workproduct_service.py`、`evidence/audit_pack.py`、`api/desktop_domains/workproducts.py` | `test_sod_exemption_*`、`test_baseline_warns_when_freezer_authored_every_member`、前端 SoD/基线测试 |
| 决策签名不可用与能力边界（048/192/194） | `desktop/signature.py`、`evidence/workproduct_service.py`、`cross/sil_runner.py`、`ci/stages/test.py`、`evidence/collection.py`、`evidence/audit_pack.py`、`evidence/report_builder.py`、`ui/routes/pipeline_routes.py`、前端工作台与 yuleASR 看板 | `test_unavailable_signer_*`、`test_api_review_exposes_unsigned_*`、`test_sil_result_is_simulated_*`、SIL CI/采集/看板测试、覆盖率与前端专项测试 |
| 运行期治理（210~215） | `evidence/workproduct_service.py`、`api/desktop_domains/workproducts.py` | `tests/test_workproduct_acceptance.py`、`tests/test_workproduct_ai_audit_api.py`、`frontend/src/__tests__/evidence-workbench*.test.*` |
| API/RBAC | `api/desktop_domains/workproducts.py` | `tests/test_workproduct_ai_audit_api.py` |
| 验收对照 | — | `tests/test_workproduct_acceptance.py` |
| 前端工作台 | `frontend/src/lib/evidence-workbench.ts`、`components/desktop/evidence-workbench-dialog.tsx` | `frontend/src/__tests__/evidence-workbench*.test.*` |

> 上表只列已接入实现与测试的需求域；v1.1 中尚未实现的项见 §20.3。

---

## 23. 能力边界标注（v1.1 新增）

> 原则 P3 的延伸：不确定的地方必须显式暴露，而不是用"看起来通过"掩盖。

- **REQ-WP-190** **执行类**证据产物（`TestRun` 及外部工具报告）**SHALL** 携带 `execution_mode`，取值限定为 `REAL` / `SIMULATED` / `STUBBED` / `NOT_EXECUTED`；执行类产物缺失该字段时**SHALL** 视为 `NOT_EXECUTED`。文档类对象（需求、设计、评审等）不适用本字段。
- **REQ-WP-191** `execution_mode` 非 `REAL` 的执行类产物**SHALL NOT** 进入基线，**SHALL NOT** 作为验证证据被引用。
- **REQ-WP-192** 当前 SIL 相关能力为桩实现，其输出**SHALL** 标注 `SIMULATED`，界面与报告**SHALL NOT** 表述为"SIL 验证已完成"。
- **REQ-WP-193** 外部工具未安装或调用失败时**SHALL** 标记 `TOOL_UNAVAILABLE` 并保留错误原文，**SHALL NOT** 记为 `PASS`，也**SHALL NOT** 用 "SKIPPED" 淡化处理。
- **REQ-WP-194** 覆盖率、静态分析等指标缺失时**SHALL** 显示"未测量"，**SHALL NOT** 显示为 0 或空白。
- **REQ-WP-195** 审核包**SHALL** 单列"非真实执行项清单"，供审核人员判断证据可用性。

---

## 24. 分期交付与首期验收（v1.1 新增）

> 目标是让一位不了解项目细节的审核人员能快速完成评审，而不是先铺满 176 个 BP。

- **REQ-WP-200** 首期**SHALL** 以**一条真实需求**端到端贯通 `SWE.1 → SWE.2 → SWE.3 → SWE.4` 并覆盖 `SUP.8`、`SUP.9`、`SUP.10`。
- **REQ-WP-201** 首期**SHALL NOT** 声称覆盖 176 个 BP；任何覆盖率表述**SHALL** 注明"仅示范链路"。
- **REQ-WP-202** 每期**SHALL** 独立验收，**SHALL NOT** 以"后续版本补齐"替代本期验收结论。
- **REQ-WP-203** 分期范围**SHALL** 按下表推进：

| 期次 | 范围 | 完成标志 |
|:--|:--|:--|
| P1 单链路 | 一条真实需求贯通 SWE.1–SWE.4 + SUP.8/9/10；机器锚点与能力边界标注 | AC-26、AC-27、AC-30、AC-32 通过 |
| P2 过程域全景 | BP 级下钻、MAN.3、`Release`、SoD 与决策签名 | AC-22、AC-23、AC-28、AC-29、AC-31 通过 |
| P3 多项目治理 | 多项目作用域、投影降级收尾（KG/Excel/Markdown 全面只读化） | AC-24、AC-25 通过 |

- **REQ-WP-204** 每期完成时**SHALL** 交付一个真实审核包样例（非示例数据），可被外部评审独立复算。
- **REQ-WP-205** 首期验收**SHALL** 由未参与实现的人完成一次模拟评审，并记录耗时、受阻点与未通过项；该记录**SHALL** 作为验收材料归档。

---

## 25. 本次升级的产品立场（供评审参考）

- 产品价值**SHALL** 被表述为"缩短找材料、查断链、评估变更影响与装订审核包的时间"，**SHALL NOT** 被表述为"替代评估师判断"。
- 即使全部异常队列为空、全部 BP 有映射，**SHALL NOT** 据此声称达到 CL2/CL3 或任何过程能力等级。
- 本模块的产出是**可被审核的材料**，不是**审核结论**。
