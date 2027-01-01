<div align="center">
  <h1>yuleOSH</h1>
  <p><strong>嵌入式软件合规开发自动化平台<br>
  Embedded Software Compliance Automation Platform<br>
  AI 辅助 · SWE 全流程 · 证据包一键生成</strong></p>

  <!-- Badges -->
  <p>
    <a href="https://github.com/frisky1985/yuleOSH/actions">
      <img src="https://img.shields.io/badge/CI-Passing-brightgreen?style=flat-square" alt="CI">
    </a>
    <img src="https://img.shields.io/badge/version-4.2.1-blue?style=flat-square" alt="Version">
    <img src="https://img.shields.io/badge/license-see%20LICENSE-lightgrey?style=flat-square" alt="License">
    <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-ff69b4?style=flat-square" alt="Python">
    <img src="https://img.shields.io/badge/tests-16472%20collected-brightgreen?style=flat-square" alt="Tests">
    <img src="https://img.shields.io/badge/coverage%20gate-60%25-success?style=flat-square" alt="Coverage gate">
    <img src="https://img.shields.io/badge/ASPICE-47%20Process%20Areas-success?style=flat-square" alt="ASPICE">
  </p>

  <p>
    Install from source: <code>git clone … &amp;&amp; pip install -e .</code>
    (<code>pip install yuleosh</code> 尚未发布到 PyPI).<br>
    No NDA. No Sales Call. No License Negotiation.
  </p>

  <p>
    <a href="#quick-start">Quick Start</a> ·
    <a href="#features">Features</a> ·
    <a href="#architecture">Architecture</a> ·
    <a href="#supported-platforms">Platforms</a> ·
    <a href="#pricing">Pricing</a> ·
    <a href="#roadmap">Roadmap</a>
  </p>
</div>

---

> **🇬🇧 English** · [🇨🇳 中文](#yuleosh-嵌入式软件合规开发自动化平台)

---

## 📋 Table of Contents

- [What is yuleOSH?](#what-is-yuleosh)
- [Quick Start](#quick-start)
- [Features](#features)
- [Architecture](#architecture)
- [Supported Platforms](#supported-platforms)
- [Directory Layout](#directory-layout)
- [Production Deployment](#production-deployment)
- [Pricing & Editions](#pricing--editions)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [Security](#security)
- [License](#license)

---

## What is yuleOSH?

**yuleOSH** is an ASPICE assistance platform for embedded development. It turns the engineering work your team already does into audit-ready evidence — bidirectional traceability across all 47 process areas (SWE, SYS, HWE, MLE, SUP, MAN, ACQ, SPL, PIM, REU, VAL), deterministic gate verdicts, and a one-click evidence pack. AI assists the generation; what you can defend in an audit is the evidence.

**In one sentence:** yuleOSH cuts audit preparation from weeks to minutes — the traceability matrix, deterministic gate verdicts and the evidence pack are generated from the same pipeline that builds your firmware, instead of being reconstructed by hand the week before the audit.

> 📖 **完整使用说明**: [docs/guides/USER-GUIDE.md](docs/guides/USER-GUIDE.md) — 从安装、初始化、
> 写 spec、配置 LLM、跑全流程 pipeline 到出合规证据包的完整操作指南。

---

## ⚡ Quick Start — 4 Commands

> `yuleosh` 尚未发布到 PyPI，第 1 步用源码安装（Python 3.12 或 3.13）。

```bash
# Step 1: Install from source (~1 minute)
git clone https://github.com/frisky1985/yuleOSH.git
cd yuleOSH && python3.12 -m venv .venv && source .venv/bin/activate && pip install -e .

# Step 2: Initialize a project (15 seconds)
yuleosh init my-project

# Step 3: Provide an LLM API key — AI steps fail without one
export LLM_API_KEY=sk-...   # 也支持 DEEPSEEK_API_KEY / OPENAI_API_KEY / ARK_API_KEY

# Step 4: Run the full pipeline
cd my-project && yuleosh pipeline run docs/spec.md
```

**4 commands. From spec to an evidenced firmware project.**  
AI 步骤需要上面任一 LLM Key；只想先看流程可用 `yuleosh pipeline run --mock docs/spec.md`（mock 产物不可用于审计）。
交叉编译 / MISRA / QEMU 相关步骤还需要 `arm-none-eabi-gcc`、`cppcheck`、`qemu` 等工具链，缺失时会显式 skip 或标红。

---

## 🎬 Demo — Try the UART Demo

> ⚠️ **已知问题**：本仓库当前缺少 UART demo 的模板源（`src/demos/` 未随仓库提供），
> `yuleosh demo uart` 会创建 `demos/uart` 目录但**不落任何源码文件**，随后的 `pipeline run --mock` 会因缺少
> `docs/spec.md` 而失败。修复前请改用 `yuleosh template list` + `yuleosh project init <name>` 起一个真实工程。

```bash
yuleosh demo uart            # 产物目录：./demos/uart（不是 uart-demo）
cd demos/uart && yuleosh pipeline run --mock docs/spec.md
```

---

## Features

### 🧠 OpenSpec Engine
Structured requirements using RFC 2119 keywords (`SHALL`/`SHOULD`/`MAY`) with `GIVEN`/`WHEN`/`THEN` scenarios. Auto-validates, diffs, and traces every requirement through design → code → test.

### 🔍 AI Code Review
Sequential 4-reviewer matrix (architecture → domain correctness → coding style → test coverage; findings also carry a `security` category), used as a blocking review. Includes 8 embedded-C static analysis checks plus resource usage prediction (stack, heap, flash, RAM).

### 🔧 Hardware-in-the-Loop
Built-in adapters for **OpenOCD** (STM32), **JLink** (ARM Cortex-M), and **esptool** (ESP32) plus serial-monitor and GDB wrappers, exposed as a Python API (`yuleosh.hardware`). 当前版本尚未提供独立 CLI 子命令，刷写/监视需由代码或插件调用。

### ☁️ SaaS Dashboard
Next.js web dashboard with PostgreSQL multi-tenant storage, JWT authentication, org/project isolation, and real-time pipeline monitoring.

### 📋 Compliance
One-click generation of traceability matrices, acceptance matrices, and compliance evidence ZIP archives — assists in preparing audit evidence across all 47 ASPICE process areas.

### 🛡️ Security & Auditability (安全可审计, v3.13+)
Every state-changing operation is recorded in an **append-only, tamper-evident audit log**. Each event carries a SHA-256 hash chained to the previous event — any edit, deletion, or reordering is detected by `yuleosh audit verify`. Built for teams whose compliance story depends on being able to say: *"our toolchain's own audit trail is intact."*

### ⚙️ D3 Code Generation Loop (v3.4+)
Generate code directly from spec/architecture in `generate-code` mode. Every generated file is automatically compile-verified (Python/C), with an auto-repair loop (up to 3 rounds) that feeds compiler errors back into the LLM until it passes.

### 🧩 Skills Library (v3.4+)
Built-in skills (`autosar-coding`, `misra-fix`, `python-testing`) that are injected into LLM prompts for domain-consistent code generation. Extensible registry + CLI (`yuleosh skills list/show`).

### 🧭 Methodology Platform (v3.10+)
Three-layer enforcement gates blending engineering methodology into agent behavior: L1 behavior constraints → L2 methodology contract gates (executable) → L3-B standalone gate engine (zero-dependency, one-click mount to any project with a standalone gate CLI). Piloted on yuleASR.

### 🌐 Mixed-Language CI (v3.12+)
Embedded C MISRA gates extended to **Go/Python projects** (`project_language: mixed`), Go monorepo multi-module build/vet/test; cppcheck relative-path/exclude/scan_dirs fixes. yuleDKCS measured **690 → 0 MISRA violations** (57 files, cppcheck C:2012 scan + C:2023 rule-set mapping).

### 🔄 Loop Engineering (v3.0+)
Four closed-loop feedback systems: defect→spec traceability, field defect→FMEA safety analysis, KPI→RCA→improvement tickets, and self-evolving knowledge graph with confidence scoring.

### 🧠 Knowledge Graph
Knowledge graph store (SQLite BFS / PostgreSQL recursive CTE) for traceability, impact analysis, and incremental CI hooks.

### Full Automation Pipeline
```
User Story → OpenSpec → SDD → DDD → Code Gen → Internal Review →
Test Planning → Code Review → CI Run → Evidence Pack → Deployment
```

---

## Architecture

### 4-Layer Architecture

```
[User Story / Spec] ──▶ [OpenSpec Engine] ──▶ [Agent Pipeline] ──▶ [Code Gen]
                              │                       │                    │
                              ▼                       ▼                    ▼
                      SHALL/SHOULD/MAY         25-Gate                C + Python
                      + GIVEN/WHEN/THEN        (G0-G24) over          Firmware
                                                104 execution steps
                                                                         │
                              ┌──────────────────────────────────────────┘
                              ▼
                    ┌─────────────────┐
                    │    Review        │
                    │  (Multi-Role     │
                    │   Review Matrix) │
                    └────────┬────────┘
                             ▼
                    ┌─────────────────┐     ┌──────────────────┐     ┌──────────────────┐
                    │   CI Layer 1    │▶──▶ │   CI Layer 2     │▶──▶ │   CI Layer 3     │
                    │  Unit + Coverage │     │  Cross-Compile    │     │  System Verify    │
                    │  + Plan-Lint     │     │  + Static Analysis│     │  + Evidence       │
                    │  + docsync/meth  │     └──────────────────┘     └──────────────────┘
                    └─────────────────┘                                          │
                                                                                  ▼
                                                                         ┌──────────────────┐
                                                                         │  Deploy / Verify  │
                                                                         │  QEMU 仿真(默认)  │
                                                                         │  OpenOCD / JLink  │
                                                                         │  / esptool 适配器 │
                                                                         │  (库 API，暂未接 │
                                                                         │   CLI 子命令)     │
                                                                         └──────────────────┘
```

### Layer Details

<details>
<summary><strong>1. OpenSpec Engine</strong> — Spec parsing, validation, version diff, state machine</summary>

- **Parser**: SHALL/SHOULD/MAY + GIVEN/WHEN/THEN
- **Validator**: Hierarchical requirement IDs (SYS/SW/FEATURE)
- **Differ**: Version-to-version delta with impact analysis
- **State machine**: PROPOSED → APPROVED → IMPLEMENTED → VERIFIED
- **Location**: `src/yuleosh/spec/`
</details>

<details>
<summary><strong>2. Agent Pipeline</strong> — 25-gate orchestration (G0-G24) over 104 execution steps (ASPICE V-model)</summary>

- 25-gate orchestration (G0-G24) over 104 deterministic execution steps (`PIPELINE_STEPS` registry length): spec → SDD → DDD → code → test → review → release
- Full ASPICE process coverage — 47 process areas: SWE.1~6, SYS.1~5, HWE.1~4, MLE.1~4, SUP.1~10, MAN.1~6, ACQ.1~4, SPL.1~2, PIM.1~3, REU.1~2, VAL.1
- Every process area has a deterministic generation step plus a deterministic review gate (no auto-green without evidence)
- LLM-agnostic client (OpenAI-compatible API)
- Blocking review gates before each stage transition
- S.U.P.E.R. startup analysis for new requirements
- Context guard: reference injection >50% watermark, no silent truncation
- **Location**: `src/yuleosh/pipeline/`, `src/yuleosh/llm/`
</details>

<details>
<summary><strong>3. CI/CD Engine</strong> — 3-layer automated verification</summary>

- **Layer 1 — Dev Verify**: Unit tests + coverage gate + plan-lint + docsync-gate/methodology 门禁 on every commit
- **Layer 2 — Integration**: Cross-compilation + MISRA static analysis on MR
- **Layer 2.5 — AI Review**: multi-role review matrix (sequential) + external agent dual-track (claude/codex CLI)
- **Layer 3 — System Verify**: System tests + evidence pack on release tag
- **Location**: `src/yuleosh/ci/`
</details>

<details>
<summary><strong>4. Hardware & Cross-Compilation</strong> — MCU flashing, monitoring, debugging</summary>

- Target configuration for MCU families
- Flash, monitor, and debug orchestration
- SIL (Software-in-the-Loop) runner with assertion checking
- Extensible adapter architecture
- **Location**: `src/yuleosh/cross/`, `src/yuleosh/hardware/`
</details>

### Supporting Modules

| Module | Path | Purpose |
|:-------|:-----|:--------|
| Evidence Engine | `src/yuleosh/evidence/` | Traceability matrix + acceptance matrix + compliance ZIP |
| Review Engine | `src/yuleosh/review/` | multi-role review matrix + external agent dual-track + resource predictor |
| CodeGen Engine | `src/yuleosh/codegen/` | D3 code generation + compile verification + auto-repair loop |
| Skills Library | `src/yuleosh/skills/` | Skill registry (`autosar-coding`/`misra-fix`/`python-testing`) + prompt injection |
| Loop Engine | `src/yuleosh/loop_engine/` | 4 closed-loop feedback (defect/FMEA/KPI/KG) |
| Knowledge Graph | `src/yuleosh/knowledge_graph/` | KG store (SQLite BFS / PostgreSQL CTE) + incremental CI |
| Knowledge Base | `src/yuleosh/kb/` | Persistent KB store (env-isolatable via `YULEOSH_KB_DB`) |
| Memory | `src/yuleosh/memory/` | Cross-session fact store + FTS5 session search (`yuleosh memory` / `yuleosh session`) |
| Test Generation | `src/yuleosh/testgen/` | Auto-generate test harness from spec scenarios |
| Plugins | `src/yuleosh/plugins/` | Plugin registry + sandboxed execution |
| Usage/Billing | `src/yuleosh/usage/` `src/yuleosh/billing/` | Metering + Stripe gateway (for SaaS) |
| Auth/RBAC/Audit | `src/yuleosh/api/` `src/yuleosh/rbac/` `src/yuleosh/audit/` | JWT auth + role-based access + audit log |
| ALM | `src/yuleosh/alm/` | ALM tool integration (Jira/linear etc.) |
| CLI | `src/yuleosh/cli/` | 42 top-level subcommands (`pipeline`/`skills`/`kg`/`kpi`/`coverage`/`methodology`/`audit`/…) |
| API | `src/yuleosh/api/` | Modular REST API v1 (14+ resource handlers, HMAC webhooks) |
| Dashboard UI | `frontend/` | Next.js web dashboard |
| Preview | `src/yuleosh/preview/` | Pre-pipeline analysis & scoring |

---

## Supported Platforms

| Platform | Flash Tool | Debugger |
|:---------|:-----------|:---------|
| ESP32 / ESP32-S3 | esptool | idf-monitor + GDB |
| STM32 (F4/H7/G0) | OpenOCD | OpenOCD + GDB |
| Any ARM Cortex-M | JLinkExe | JLinkGDBServer |
| Custom | Plugin API | Plugin API |

> 刷写 / 串口监视 / 调试适配器当前以 Python API（`yuleosh.hardware`）形式提供，**尚无独立 CLI 子命令**，
> 需要由代码或插件调用；流水线内的验证默认走 QEMU 仿真。

---

## Directory Layout

```
yuleOSH/
├── src/yuleosh/
│   ├── spec/          OpenSpec parser, validator, differ
│   ├── pipeline/      Agent pipeline orchestrator (104 steps, 25 gates)
│   ├── ci/            3-layer CI/CD with dependency chaining
│   ├── review/        multi-role review matrix + external agent dual-track + resource predictor
│   ├── codegen/       D3 code generation + compile verify + auto-repair
│   ├── skills/        Skills registry + prompt injection
│   ├── evidence/      Traceability + acceptance + compliance ZIP
│   ├── hardware/      Flash, monitor, debug orchestration
│   ├── cross/         Cross-compilation + HIL/SIL runners
│   ├── testgen/       Auto test harness generation
│   ├── llm/           LLM-agnostic agent client
│   ├── plugins/       Plugin registry + sandbox
│   ├── api/           Modular REST API v1 (JWT + HMAC webhooks)
│   ├── ui/            Dashboard server (auth, routes)
│   ├── cli/           CLI subcommands (42)
│   ├── loop_engine/   Loop Engineering 4 closed loops
│   ├── knowledge_graph/  KG store (SQLite/PostgreSQL)
│   ├── kb/            Knowledge base store
│   ├── alm/           ALM tool integration
│   ├── audit/ rbac/ billing/ tenant/   Enterprise features
│   ├── usage/         Metering + billing integration
│   ├── preview/       Pre-pipeline analysis & scoring
│   └── store.py       Multi-tenant SQLite/PostgreSQL backend
├── frontend/          Next.js SaaS dashboard
├── desktop/           Electron desktop app
├── vscode-extension/  VS Code extension
├── projects/          Demo/sandbox projects (demo-project, my-project, test-proj, test-dogfood)
├── tests/             16472 tests (703 files)
├── docs/              Documentation by domain
│   ├── architecture/  System architecture, specs
│   ├── compliance/    MISRA/ISO26262/cybersecurity evidence
│   ├── guides/        User guides, strategy docs
│   ├── planning/      Sprint plans, progress reports, checkpoints
│   └── product/       MVP/positioning/pricing, business reports
├── deploy/            Production deployment configs
├── Dockerfile         Multi-stage production Dockerfile
├── docker-compose.yml Production Docker Compose
├── install.sh         One-line production install
└── pyproject.toml     Python packaging
```

### Specs Directory Structure

```
specs/
├── modules/          # Large module specifications (40-105KB, RFC 2119 style)
│   ├── spec-fta.md
│   ├── spec-fault-injection.md
│   ├── spec-knowledge-management.md
│   ├── tech-fta.md
│   ├── tech-fault-injection.md
│   └── tech-knowledge-management.md
│
└── submodules/       # Lightweight submodule requirements (1-2KB, REQ-xxx format)
    ├── compliance-engine.md
    ├── evidence-module.md
    └── pipeline-module.md
```

**Design rationale**: Unified `spec/` and `specs/` into a single `specs/` directory with subdirectories to eliminate naming confusion. Files are organized by scale:
- `specs/modules/` — Full module specifications with complex data structures, multiple functional areas, and industry constraints
- `specs/submodules/` — Simple requirement lists for core pipeline components and utility modules

See [docs/specs-directory-structure.md](docs/specs-directory-structure.md) for migration guide and best practices.

---

## Production Deployment

### Docker Compose (Recommended)

```bash
git clone https://github.com/frisky1985/yuleOSH.git
cd yuleOSH
cp deploy/.env.production.example deploy/.env
# Edit deploy/.env with your secrets (compose reads deploy/.env via env_file)
docker compose -f deploy/docker-compose.yml up -d
```

> compose 固定读取 **`deploy/.env`**（见 `deploy/docker-compose.yml` 的 `env_file`），并强制要求
> `YULEOSH_DB_PASSWORD`；未提供时 `up -d` 会在变量插值阶段直接报错退出。

### Install from Source (standalone CLI)

```bash
# `pip install yuleosh` 尚未发布到 PyPI；当前唯一可用安装方式是源码安装
git clone https://github.com/frisky1985/yuleOSH.git
cd yuleOSH && pip install -e .
yuleosh init my-project
export LLM_API_KEY=sk-...     # pipeline 的 AI 步骤必需
cd my-project && yuleosh pipeline run docs/spec.md
```

### One-Line Install (Full Suite)

```bash
curl -fsSL https://raw.githubusercontent.com/frisky1985/yuleOSH/main/install.sh | bash
```

### From Source (development setup)

```bash
git clone https://github.com/frisky1985/yuleOSH.git
cd yuleOSH
# Python 3.12 首选；未装 3.12 时 3.13 亦可（两者均验证通过）
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e .
yuleosh --help
```

> **`.[dev]` 的问题**：`pip install -e ".[dev]"` 在 Linux + Python 3.13 上会因 `pgserver>=0.1.4`
> 无可安装分发而失败；且 `dev` extra 不含 SaaS 依赖（`pyjwt`/`bcrypt`），缺失时 6 个测试文件无法收集。
> 测试环境请用下面 `Run Tests` 的安装命令。

### Run Tests

```bash
# 1) 安装测试依赖（避开 .[dev] 的 pgserver 依赖）
pip install pytest pytest-cov pytest-mock pytest-asyncio pytest-randomly numpy sqlite-vec \
            pyjwt bcrypt psycopg2-binary

# 2) macOS 默认 fd 限制 256，全量测试 + coverage 会耗尽文件描述符导致
#    coverage 收尾报 "unable to open database file"。先提高限制再跑：
ulimit -n 4096
pytest tests/ --cov=src/yuleosh
```

> 当前测试规模：703 个测试文件 / 16472 个用例。未声明依赖 `requests` 时，`tests/test_alm_jira.py`
> 与 `tests/test_alm_polarion.py` 会有 6 个用例失败（ALM 集成依赖 `requests`，见 `pyproject.toml`）。

---

## Pricing & Editions

yuleOSH offers multiple editions tailored to different needs. The free edition is source-available under the license shipped in [LICENSE](LICENSE); commercial editions are priced by team size and deployment model — [contact sales](mailto:sales@yuleosh.com) for a quote.

> ⚠️ **许可标识待统一**：`LICENSE` 文件标题为 "Elastic License 2.0"，但正文是标准的 MIT 风格条款
> （"Permission is hereby granted, free of charge … THE SOFTWARE IS PROVIDED 'AS IS'"），全文无 Elastic 2.0 的限制性条款。
> 在法务确认并统一之前，请以 `LICENSE` **正文**为准，本文档与包元数据中的 "Elastic License 2.0" 标识不代表最终授权方式；
> Elastic License 2.0 亦非 OSI 认证的开源许可。

| Edition | Price | Best For |
|:--------|:------|:---------|
| **Free / source-available**（许可正文见 `LICENSE`） | Free | Individual developers, open-source projects |
| **Team / Pro** | Contact sales | Embedded teams needing ASPICE compliance + full pipeline |
| **Enterprise** | Contact sales | Large organizations needing private deployment + RMB contract support |

---

## Roadmap

| Version | Focus | Status |
|:--------|:------|:-------|
| v0.1.0 | Foundation — OpenSpec, agent pipeline, CI/CD, evidence | ✅ |
| v0.2.0 | ASPICE compliance — strict mode, bidirectional tracing | ✅ |
| v0.3.0 | Ground reinforcement — test planning, hierarchy, cross-compile | ✅ |
| v1.0.0 | Production — HIL adapter, plugin marketplace, scaling | ✅ |
| v2.x | SaaS multi-tenant, knowledge graph, enterprise modules | ✅ |
| v3.0.0 | Loop Engineering — 4 closed-loop feedback (defect/FMEA/KPI/KG) | ✅ |
| v3.3.0 | Production sprint — quality gates, ASPICE evidence | ✅ |
| v3.4.x | D3 codegen loop + Skills library + ultra-review P0 security | ✅ |
| v3.5.x – v3.9.x | Coverage hardening + yuleDKCS pilot + toolchain/cross-compile hardening | ✅ |
| v3.10.x – v3.12.x | L1 行为约束 + L2 方法论契约门禁 + L3-B 门禁引擎；混合语言 CI（Go/Python/C MISRA） | ✅ |
| v3.13.0 – v3.15.0 | 多 Agent 隔离 + 统一 LLM 入口 + Claude/Codex 双外部 Agent 协作 | ✅ |
| v4.0.0 | 云端沙箱隔离 + RAG 知识库 + Memory 反思闭环（2026-08-21） | ✅ |
| v4.1.0 | 见 `CHANGELOG.md`（2026-08-31） | ✅ |
| v4.2.x | 当前版本（4.2.1，2026-09-02 起） | ✅ |

> 下一版本计划见 `CHANGELOG.md` 的 `[Unreleased]` 段与仓库 issue。

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, code conventions, and PR workflow.

## Security

See [SECURITY.md](SECURITY.md) for our vulnerability disclosure process.

### Auditability (安全可审计)

yuleOSH is built to be **secure and auditable** — the toolchain's own audit trail is tamper-evident:

- **Append-only audit log**: every state-changing operation (project/pipeline/review/auth/billing/evidence) is recorded to `data/audit/YYYY-MM-DD.jsonl` — no edits, no deletes.
- **SHA-256 hash chain**: each event's hash covers its payload plus the previous event's hash. Editing, deleting, or reordering any recorded event breaks the chain.
- **`yuleosh audit verify`**: replay the chain to prove integrity. Exit code 0 = intact, 1 = tampering detected (with the exact broken position).
- **Evidence packs embed the proof**: `yuleosh audit evidence` automatically runs the verification and ships `audit-log-verification.json` inside the bundle — your ASPICE evidence pack carries its own audit-trail integrity statement.
- **Legacy compatible**: logs written before the hash-chain feature remain readable and are seamlessly anchored into the chain.

```bash
# Prove your audit trail is intact — any tampering fails the check
yuleosh audit verify
# ✅ 审计日志哈希链完整（安全可审计）

# Machine-readable output for CI / evidence packs
yuleosh audit verify --json
```

## License

许可条款以 [LICENSE](LICENSE) 正文为准。Copyright (c) 2025 frisky1985.

> ⚠️ 该文件标题为 "Elastic License 2.0"，正文却是标准 MIT 风格条款；两者不一致，
> 待法务确认后统一（详见上文 "Pricing & Editions" 的说明）。请勿仅凭标题判断授权方式。

---

<p align="center">
  <sub>Built for embedded teams who ship quality firmware, fast.</sub>
</p>

---

# yuleOSH — 嵌入式软件合规开发自动化平台

## 📋 目录

- [项目简介](#项目简介)
- [快速开始](#快速开始)
- [核心特性](#核心特性)
- [架构](#架构)
- [支持平台](#支持平台)
- [目录结构](#目录结构)
- [生产部署](#生产部署)
- [定价与版本](#定价与版本)
- [路线图](#路线图)
- [参与贡献](#参与贡献)
- [安全](#安全)
- [许可证](#许可证)

---

## 项目简介

**yuleOSH** 是嵌入式软件合规开发自动化平台（ASPICE 辅助工具），由 AI 驱动，将自然语言需求自动转化为完整、CI/CD就绪的固件工程，辅助 Automotive SPICE 全部 **47 个过程域**（SWE/SYS/HWE/MLE/SUP/MAN/ACQ/SPL/PIM/REU/VAL）的合规证据准备。它用 AI 辅助流水线替代了需求工程、代码生成、审查、测试规划和合规证据收集中繁琐的人工环节。

**一句话：** yuleOSH 接收需求描述，输出经过审查、测试、CI集成的固件，并附带 ASPICE 合规辅助证据——AI 辅助完成。

---

## 快速开始

> `yuleosh` 尚未发布到 PyPI，第一步用源码安装（Python 3.12 或 3.13）。

```bash
# 第一步：源码安装（约 1 分钟）
git clone https://github.com/frisky1985/yuleOSH.git
cd yuleOSH && python3.12 -m venv .venv && source .venv/bin/activate && pip install -e .

# 第二步：初始化项目（15秒）
yuleosh init my-project

# 第三步：配置 LLM API Key（缺少时 AI 步骤会直接失败）
export LLM_API_KEY=sk-...   # 也支持 DEEPSEEK_API_KEY / OPENAI_API_KEY / ARK_API_KEY

# 第四步：运行完整流水线
cd my-project && yuleosh pipeline run docs/spec.md
```

**四步，从需求到带证据的固件工程。** 只想先看流程可用 `yuleosh pipeline run --mock docs/spec.md`（mock 产物不可用于审计）；交叉编译 / MISRA / QEMU 步骤另需 `arm-none-eabi-gcc`、`cppcheck`、`qemu` 等工具链。

---

## 核心特性

### 🧠 OpenSpec 规范引擎
结构化需求，使用 RFC 2119 关键字（`SHALL`/`SHOULD`/`MAY`）配合 `GIVEN`/`WHEN`/`THEN` 场景。自动验证、差异对比、全链路追溯。

### 🔍 AI 代码审查
四代理**串行**审查矩阵（架构 → 领域正确性 → 代码风格 → 测试覆盖率；finding 另含 `security` 分类），作为阻塞式评审。8 项嵌入式 C 静态分析 + 资源使用预测。

### 🔧 硬件在环
内置 **OpenOCD**（STM32）、**JLink**（ARM Cortex-M）、**esptool**（ESP32）适配器以及串口监视、GDB 封装，以 Python API（`yuleosh.hardware`）形式提供；当前版本尚未提供独立 CLI 子命令，刷写/监视需由代码或插件调用。

### ☁️ SaaS 管理面板
Next.js 管理面板 + PostgreSQL 多租户存储 + JWT 认证 + 组织/项目隔离 + 流水线实时监控。

### 📋 合规审计
一键生成追溯矩阵、验收矩阵和合规证据 ZIP 包——辅助 ASPICE 全部 47 个过程域（SWE/SYS/HWE/MLE/SUP/MAN/ACQ/SPL/PIM/REU/VAL）的证据准备。每个过程域均含「确定性生成步骤 + 确定性评审门禁」，无证据不判绿（反假绿）。

### ⚙️ D3 编码生成闭环（v3.4+）
`generate-code` 模式直接从 spec/架构生成代码，自动编译验证（Python/C），失败自动修复循环（最多 3 轮，编译错误回喂 LLM）。

### 🧩 技能库（v3.4+）
内置技能（`autosar-coding`/`misra-fix`/`python-testing`）注入 LLM prompt，保证生成代码的领域一致性。可扩展注册表 + CLI（`yuleosh skills list/show`）。

### 🧭 方法论平台化（v3.10+）
融合工程方法论的**三层门禁体系**：L1 行为约束层 → L2 方法论契约门禁（可执行化）→ L3-B 独立门禁引擎（standalone 零依赖，一键挂载到任意项目，含独立门禁 CLI）。已在 yuleASR 试点成功。

### 🌐 混合语言 CI（v3.12+）
嵌入式 C MISRA 门禁扩展支持 **Go/Python 项目**（`project_language: mixed`），Go monorepo 多模块 build/vet/test；cppcheck 相对路径/exclude/scan_dirs 修复。yuleDKCS 实测 MISRA **690 → 0 违规**（57 文件；cppcheck C:2012 扫描 + C:2023 规则集映射）。

### 🔄 Loop Engineering（v3.0+）
四大闭环：缺陷→需求回溯、现场→FMEA 安全分析、KPI→RCA→改进工单、知识图谱自进化（置信度评分）。

### 🧠 知识图谱
知识图谱存储（SQLite BFS / PostgreSQL 递归 CTE），支撑追溯、影响分析、增量 CI 钩子。

### AI 辅助流水线
```
用户需求 → OpenSpec → 系统设计 → 详细设计 → 代码生成 → 内审 →
测试规划 → 代码审查 → CI运行 → 证据打包 → 部署
```

---

## 架构

```
[用户需求] ──▶ [OpenSpec 引擎] ──▶ [代理流水线] ──▶ [代码生成]
                                                    │
                                                    ▼
                                          验证 → CI → 硬件部署
```

四层架构细节参见英文版上方说明。

---

## 支持平台

| 平台 | 刷写工具 | 调试器 |
|:-----|:---------|:-------|
| ESP32 / ESP32-S3 | esptool | idf-monitor + GDB |
| STM32 (F4/H7/G0) | OpenOCD | OpenOCD + GDB |
| ARM Cortex-M 系列 | JLinkExe | JLinkGDBServer |
| 自定义平台 | 插件 API | 插件 API |

> 刷写 / 串口监视 / 调试适配器当前以 Python API（`yuleosh.hardware`）形式提供，**尚无独立 CLI 子命令**，
> 需由代码或插件调用；流水线内的验证默认走 QEMU 仿真。

---

## 目录结构

```
yuleOSH/
├── src/yuleosh/    核心源码模块（spec/pipeline/ci/codegen/skills/kg/loop_engine/api/cli…）
├── frontend/       Next.js SaaS 管理面板
├── desktop/        Electron 桌面端
├── vscode-extension/  VS Code 扩展
├── projects/       演示/沙盒项目（demo-project、my-project、test-proj、test-dogfood）
├── tests/          16472 个测试（703 文件）
├── docs/           按领域分类文档
│   ├── architecture/  系统架构、规格
│   ├── compliance/    MISRA/ISO26262/网络安全证据
│   ├── guides/        用户指南、策略
│   ├── planning/      Sprint 计划、进度报告、检查点
│   └── product/       MVP/定位/定价、业务报告
├── deploy/         生产部署配置
├── Dockerfile      多阶段 Docker 构建
├── docker-compose.yml  生产 Docker Compose
├── install.sh      一键安装脚本
└── pyproject.toml  Python 包配置
```

### 需求规格目录结构

```
specs/
├── modules/          # 大型模块规格说明（40-105KB，RFC 2119 文体）
│   ├── spec-fta.md
│   ├── spec-fault-injection.md
│   ├── spec-knowledge-management.md
│   ├── tech-fta.md
│   ├── tech-fault-injection.md
│   └── tech-knowledge-management.md
│
└── submodules/       # 轻量级子模块需求列表（1-2KB，REQ-xxx 格式）
    ├── compliance-engine.md
    ├── evidence-module.md
    └── pipeline-module.md
```

**设计 rationale**：将 `spec/` 和 `specs/` 统一为单个 `specs/` 目录，通过子目录消除命名歧义。文件按规模分类：
- `specs/modules/` — 完整模块规格，包含复杂数据结构、多个功能区域和行业约束
- `specs/submodules/` — 核心流水线组件和工具模块的简单需求列表

详见 [docs/specs-directory-structure.md](docs/specs-directory-structure.md) 了解迁移指南和最佳实践。

---

## 生产部署

### Docker Compose（推荐）

```bash
git clone https://github.com/frisky1985/yuleOSH.git
cd yuleOSH
cp deploy/.env.production.example deploy/.env
# 编辑 deploy/.env 填入密钥（compose 通过 env_file 固定读取 deploy/.env）
docker compose -f deploy/docker-compose.yml up -d
```

> `deploy/docker-compose.yml` 强制要求 `YULEOSH_DB_PASSWORD`；未在 `deploy/.env` 提供时，
> `up -d` 会在变量插值阶段直接报错退出。

### 源码安装（CLI 模式）

```bash
# `pip install yuleosh` 尚未发布到 PyPI，当前唯一的安装方式是源码安装
git clone https://github.com/frisky1985/yuleOSH.git
cd yuleOSH && pip install -e .
yuleosh init my-project
export LLM_API_KEY=sk-...     # pipeline 的 AI 步骤必需
cd my-project && yuleosh pipeline run docs/spec.md
```

### 一键安装（完整套件）

```bash
curl -fsSL https://raw.githubusercontent.com/frisky1985/yuleOSH/main/install.sh | bash
```

### 源码安装（开发模式）

```bash
git clone https://github.com/frisky1985/yuleOSH.git
cd yuleOSH
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e .
yuleosh init .
yuleosh --help
```

**跑测试**（注意：`pip install -e ".[dev]"` 在 Linux + Python 3.13 上会因 `pgserver>=0.1.4`
无可安装分发而失败，且 `dev` extra 不含 `pyjwt`/`bcrypt`，缺失时 6 个测试文件无法收集）：

```bash
pip install pytest pytest-cov pytest-mock pytest-asyncio pytest-randomly numpy sqlite-vec \
            pyjwt bcrypt psycopg2-binary
ulimit -n 4096          # macOS 默认 fd 限制 256，全量测试 + coverage 会耗尽
pytest tests/ --cov=src/yuleosh
```

当前测试规模：703 个测试文件 / 16472 个用例。

---

## 定价与版本

yuleOSH 提供多个版本。免费版以 [LICENSE](LICENSE) 所列条款提供（源码可得），商业版按团队规模与部署方式定价，请 [联系销售](mailto:sales@yuleosh.com) 获取报价。

> ⚠️ **许可标识待统一**：`LICENSE` 文件标题为 "Elastic License 2.0"，正文却是标准 MIT 风格条款，
> 全文无 Elastic 2.0 的限制性条款。法务确认并统一前，请以 `LICENSE` **正文**为准；
> 另需注意 Elastic License 2.0 并非 OSI 认证的开源许可。

| 版本 | 定价 | 适用场景 |
|:-----|:-----|:---------|
| **免费版 / source-available**（条款见 `LICENSE` 正文） | 免费 | 个人开发者、开源项目 |
| **团队版 / Pro** | 联系销售 | 嵌入式合规团队，全功能流水线 |
| **企业版** | 联系销售 | 大型企业，私有化部署 + 人民币合同支持 |

---

## 路线图

| 版本 | 重点 | 状态 |
|:-----|:-----|:-----|
| v0.1.0 | 基础—OpenSpec、代理流水线、CI/CD、证据 | ✅ |
| v0.2.0 | ASPICE合规—严格模式、双向追溯 | ✅ |
| v0.3.0 | 地基加固—测试规划、层级、交叉编译 | ✅ |
| v1.0.0 | 生产就绪—HIL适配器、插件市场、扩展 | ✅ |
| v2.x | SaaS 多租户、知识图谱、企业模块 | ✅ |
| v3.0.0 | Loop Engineering—四大闭环（缺陷/FMEA/KPI/KG） | ✅ |
| v3.3.0 | 量产冲刺—质量门禁、ASPICE 证据、覆盖率 76% | ✅ |
| v3.4.x | D3 编码生成闭环 + 技能库 + 覆盖率 83% + ultra-review P0 安全 | ✅ |
| v3.5.x | 覆盖率 84% + ultra-review P1/P2 backlog + SaaS 加固 | ✅ |
| v3.6.x | 架构/质量冲刺 + yuleDKCS 试点 | ✅ |
| v3.7.x | 工具链 + 交叉编译加固 | ✅ |
| v3.8.x | 量产冲刺 + 门禁体系 | ✅ |
| v3.9.x | 全量测试与持续集成加固 | ✅ |
| v3.10.x | 方法论约束层（L1）+ 真实 LLM 集成 + CI 门禁复活 | ✅ |
| v3.11.0 | 方法论契约门禁（L2）可执行化 | ✅ |
| v3.12.x | 方法论平台化（L3-B 门禁引擎）+ 混合语言 CI（Go/Python/C MISRA） | ✅ |
| v3.13.0 – v3.15.0 | 多 Agent 隔离 + 统一 LLM 入口 + Claude/Codex 双外部 Agent 协作 | ✅ |
| v4.0.0 | 云端沙箱隔离 + RAG 知识库 + Memory 反思闭环（2026-08-21） | ✅ |
| v4.1.0 | 见 `CHANGELOG.md`（2026-08-31） | ✅ |
| v4.2.x | 当前版本（4.2.1，2026-09-02 起） | ✅ |

> 下一版本计划见 `CHANGELOG.md` 的 `[Unreleased]` 段与仓库 issue。

---

## 参与贡献

参见 [CONTRIBUTING.md](CONTRIBUTING.md) 了解开发环境配置、代码规范和 PR 流程。

## 安全

参见 [SECURITY.md](SECURITY.md) 了解漏洞披露流程。

---

## MISRA 基准测试（Benchmark）已知限制

> **诚实声明（2026-08-07 修订）：** `tests/test_misra_benchmark.py` 中的 MISRA
> 误报/漏报基准当前有 **11 个场景**（5 个 known-positive 漏检 + 6 个 clean-code
> 已知误报）受 cppcheck misra addon 工具链限制影响，无法通过验证。这些场景在测试中
> 以**显式 skip + 注释**标记，**不冒充全绿**；实测快照见
> `benchmark/results/misra-benchmark-report.json`（cppcheck 2.17.1 记录）。

已知限制明细：

- **漏检（FN，5 个）**：`case001`/`case009`/`case010`/`case011`/`case012` 的预期规则
  （10.1 / 18.2 / 8.2 / 10.1 / 14.3）未被 cppcheck misra addon 检出。记录快照的
  `actual_count` 已显示同一现象（检出了其他规则但非预期规则），属工具链固有行为而非回归。
- **已知误报（FP，6 个）**：`case002`~`case007` 为记录在案的误报场景（基准报告
  `validation: false_positive`），工具在"干净代码"上仍报告违规。

因此：**本基准的通过数不代表 MISRA 合规全绿**。工具链升级（cppcheck / misra addon
版本变化）后，应重新生成基准快照并复核这些场景，再移除对应的 skip。

---

## 合规评级说明（话术修正）

审计报告（`python -m yuleosh.report.audit_report`，尚未注册为 `yuleosh` 子命令）中的
**E1–E3 等级是"证据覆盖度"分级**：由通过状态证据占该过程维度证据总数的比例计算得出
（E3 ≥90% 且零失败 / E2 ≥70% 且失败 <20% / E1 ≥30% / NI 无证据或 <30%）。

**E1–E3 不是 Automotive SPICE 能力等级（Capability Level），也不代表任何正式评估
结论**（如 CL1 等），仅用于内部量化"证据链是否完整"。如需正式 ASPICE 评估，请咨询
经认可的评估机构。详见下方法律免责声明。

---

## 法律免责声明

yuleOSH 是一款 ASPICE 合规辅助工具，不替代正式的 ASPICE 认证评估。合规状态取决于组织级项目管理流程，工具生成的结果仅供参考。

---

## 许可证

许可条款以 [LICENSE](LICENSE) 正文为准。Copyright (c) 2025 frisky1985。

> ⚠️ 该文件标题为 "Elastic License 2.0"，正文却是标准 MIT 风格条款，两者不一致，
> 待法务确认后统一（详见上文"定价与版本"的说明）。

---

<p align="center">
  <sub>为认真交付优质固件的嵌入式团队而构建。</sub>
</p>
