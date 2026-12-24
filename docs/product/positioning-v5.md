# yuleOSH 产品定位 v5（收口版）

> **版本**: v5.0 · 2026-12-24
> **状态**: 生效（取代 v4「双引擎」对外叙事）
> **决策**: 单锚点 + 一钩子 —— 主叙事收敛到「ASPICE 取证与追溯自动化」；AI 开发降为拉新钩子
> **前序文档**: `positioning-unified.md`（v1–v3 定位变更记录）、`yuleOSH-product-blueprint.md`（v4 双引擎）

---

## 0. 为什么收口（相对 v4 的反向决策）

v4 的双引擎假设是「AI 开发当钩子拉新，合规证据当锚留存」。实际站到竞争面上看：

- 论 AI 写代码，打不过通用大模型；论合规深度，打不过 Vector / Polarion。
- 两个卖点并列，客户记不住你到底是哪一个；销售在两条战线上都处于劣势。
- 我们**唯一结构上领先**的能力，是「证据从真实构建过程里长出来，而不是事后补的」——这正是反假绿哲学。

结论：把「取证与追溯」立为主锚，AI 开发只做 demo 钩子，其余能力全部按「是否强化主锚」重新排序。

---

## 1. 定位收口（一句话）

> **yuleOSH —— 让 ASPICE 审计证据，成为固件研发流水线的自动副产物。**
> 英文：*Audit-Ready Evidence, Emitted by the Pipeline That Builds Your Firmware.*

定位锚点：**汽车电子软件团队的 ASPICE 取证与追溯自动化平台**（Evidence & Traceability Automation）。
不是「AI 开发平台」，不是「一站式合规平台」，不是「26262 合规工具」。

### 定位演进

| 版本 | 定位 | 问题 |
|---|---|---|
| v1 | AI-Powered Embedded Development Pipeline | 太泛，无合规锚点 |
| v2 | 一站式 ASPICE 合规开发平台 | 「一站式」承诺过高 |
| v3 | 嵌入式软件合规开发自动化平台（SWE 辅助） | 只卖合规，浪费 AI 能力 |
| v4 | AI 原生嵌入式开发平台，合规内置（双引擎） | 双卖点互相稀释，两条战线都不占优 |
| **v5（本文）** | **ASPICE 取证与追溯自动化平台（单锚点 + 一钩子）** | —— |

---

## 2. 产品叙事（五段骨架）

| 段落 | 要讲的话 | 钩子 |
|---|---|---|
| **冲突** | 智能车 OTA 把节奏压到周级，ASPICE/26262 的举证要求却一点没降。审计前两周，SQA 靠 Excel+DOORS 手工「考古」追溯矩阵 | 迭代在加速，举证没减负 |
| **洞察** | 证据不是写出来的，是从过程里长出来的。事后补的追溯矩阵，审计现场一戳就穿——这叫**假绿** | 补出来的证据，经不起追问 |
| **解法** | 左边 spec 进，右边证据包出，中间是团队已熟悉的 C/CI 流程。每跑一次流水线，顺手产出一条可追溯、可签名、可自证的证据链 | 用建固件的同一条流水线，顺手把证据做出来 |
| **证明** | 确定性门禁 + 反假绿（空项目只过 3 个 BP，如实判红）+ SHA-256 链式审计（工具链自身可自证）+ ReqIF/Polarion 直连（证据能进客户 ALM） | 连我们自己的审计轨迹都验得了 |
| **差异** | 对手要么只做覆盖率（VectorCAST）、要么只做 ALM（Polarion）、要么用 LLM「写报告」（必假绿）。把取证焊进流水线的，只有你 | 别人做工具，你做证据的来源 |

**收口句**：卖的是**确定性**，不是效率。效率是钩子，确定性才是锚和续费理由。

---

## 3. 客群与边界

- **主客群**：Tier1 / Tier2 里**正被主机厂 ASPICE L2 审计追着要证据**的质量经理 + 项目经理。
- **次客群**：要从 0 搭 ASPICE 流程的创业型 Tier1（用 ECU 模板做 PoC 冷启动）。
- **明确不做**（写进红线，避免半吊子伤信任）：
  - ASIL C/D 安全件
  - Simulink / MBD 团队
  - AUTOSAR 配置密集型 BSW 团队

> 对以上三类，统一话术是「**暂不覆盖**」，而不是「支持」。

---

## 4. 核心功能清单（按护城河分层）

### Tier 1 · 护城河（对外主打，资源优先）

| 功能 | 代码落点 | 证明什么 |
|---|---|---|
| ASPICE 过程评估 + Gap 分析（47 过程域 / 46 BP，多 profile 合并，SYS/SWE 语义区分） | `src/yuleosh/compliance/compliance_checker.py`、`compliance/profiles/` | 覆盖面 + 不误判 |
| **反假绿证据校验**（文档须有实质内容、测试须有执行记录、集成/合格性不得由单测顶替、覆盖率阈值） | `src/yuleosh/evidence/aspice_check.py`、`src/yuleosh/ci/honesty_gate.py` | 审计站得住 |
| **双向追溯矩阵自动生成**（需求↔设计↔代码↔测试；代码反查需求；漂移检测；抽检） | `src/yuleosh/evidence/ast_trace.py`、`drift.py`、`spotcheck.py` | 消灭孤儿需求 / 幽灵用例 |
| **一键证据包 + 防篡改**（ZIP + manifest + SHA-256 链 + 签名 + `audit verify`） | `src/yuleosh/evidence/pack.py`、`manifest.py`、`signer.py`、`chain.py`、`src/yuleosh/audit/` | 证据可自证 |
| **ALM 直连**（ReqIF 导入导出 + Polarion/Jira 双向同步） | `src/yuleosh/evidence/reqif.py`、`src/yuleosh/alm/polarion.py`、`alm/jira.py` | 嵌进客户现有 ALM，不换工具 |

### Tier 2 · 支撑（让 Tier 1 成立，投但不主推）

| 功能 | 代码落点 |
|---|---|
| OpenSpec 需求引擎（SHALL/SHOULD/MAY + GIVEN/WHEN/THEN + 状态机 + diff 影响分析） | `src/yuleosh/spec/` |
| CI 分层门禁（L1 测试/lint → L2 覆盖率 → L3 交叉编译/静态分析） | `src/yuleosh/ci/` |
| MISRA / GSCR 静态合规 + 偏差管理 | `misra-rules.yaml`、`gscr-c-rules.yaml`、`gscr-cpp-rules.yaml`、`swc-c-rules.yaml` |
| 三层测试证据采集（unit / integration / qualification + SIL/HIL 执行记录） | `src/yuleosh/ci/stages/`、`src/yuleosh/sil/`、`src/yuleosh/hardware/` |
| 合规可视化（趋势看板 + 证据链视图） | `src/yuleosh/ui/`、`src/yuleosh/api/` |

### Tier 3 · 收缩（保留但降权，不作为卖点）

| 功能 | 处置 |
|---|---|
| AI 代码生成 + 编译自愈（D3 loop） | 保留为 **demo 钩子**，话术只做「顺手快」，不做核心承诺 |
| 多 agent 评审矩阵 | 保留，非差异化，不占首页 |
| 硬件烧录（OpenOCD / JLink / esptool） | 演示价值 > 商业价值，降权 |
| ECU 模板库（bms / eps / dcu / vcu） | 专用于 PoC 冷启动 |
| SaaS 多租户 / RBAC / 计费 | Enterprise 才用，早期不投入 |

### Tier 4 · 合作或明确不做（守住「不做半吊子」）

| 事项 | 决策 |
|---|---|
| ISO 26262 深度（ASIL 分级 / MC-DC / TCL 工具资质） | 短期只做到「能对话」：建 **ASIL → 测试严格度映射**文档；MC/DC 集成 VectorCAST / RapiCover，**不自研**；对外禁提「26262 合规」 |
| AUTOSAR 配置纠错（ARXML 语义校验） | **明确不做**；现有 RTE/stub 生成保留为模板能力，不宣称「ARXML 纠错」 |
| Simulink / MBD 单元测试 | **明确不做**（不同引擎，另起产品线才谈） |
| 「全自动无人审计」 | **永远不做**；定位是辅助，不是合规认证 |

---

## 5. 话术红线（叙事一致性）

1. 说「**证据自动化 / 合规辅助**」，不说「合规认证 / 一站式」。
2. 说「**接入 Polarion / Jira**」，不说「替代 DOORS / Polarion」。
3. 说「**覆盖 ASPICE SWE/SYS/SUP/MAN 的证据准备**」，不说「26262 合规」。

> 附：任何对外卖点，必须能指到一个 CLI 命令 + 一个可验收的证据产物；指不到的，不进对外叙事。

---

## 6. 落地清单

| 载体 | 动作 | 状态 |
|---|---|---|
| `README.md` 首屏 hero + tagline | 改为 v5 锚点叙事 | ✅ 2026-12-24 完成 |
| `README.md` 中文「项目简介」段 | 改为 v5 取证锚点（英文段本就贴近 v5，未改） | ✅ 2026-12-24 完成 |
| `README.md` 中文 H1（L456） | 改为「yuleOSH ASPICE 取证与追溯自动化平台」，顶部中文锚点同步为 `#yuleosh-aspice-取证与追溯自动化平台`（去掉破折号，避免锚点生成歧义） | ✅ 2026-12-24 完成 |
| `docs/product/yuleOSH-product-blueprint.md` | 标注 v4 双引擎已收口 | ✅ 2026-12-24 完成 |
| `frontend/src/app/page.tsx` Hero | H1 / 副标题 / badge 改为 v5（badge 的 “ASPICE Compliant” 已改为「ASPICE 合规辅助」） | ✅ 2026-12-24 完成 |
| `index.html` / `pricing.html` / `docs/pricing.md` | **仓库中不存在**（旧定位文档引用的营销静态页不在本 checkout），无需处理 | ➖ 不适用 |
| 销售 deck / PoC 脚本 | 按五段叙事重写 | ✅ 2026-12-24 完成（`sales-deck-v5.md`、`poc-script-v5.md`；旧 `mvp-demo-script.md` 已标注被取代） |

---

*本记录由产品收敛讨论产出，供所有对外载体统一引用。冲突时以本文为准，v1–v4 文档保留为历史决策记录。*
