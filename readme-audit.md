# yuleOSH README 事实性审计报告

> 审计对象：`README.md`（747 行，英文段 L1–452 + 中文段 L456–747）及其引用的文档与命令
> 审计基线：`main` 最新提交 **b823f32ffa271d3c63a63371f719572db10d9004**（2027-01-01 21:41:12 +0800，`ci: 加 SYS 追溯门禁，防文档被流水线降级`）
> 工作分支 `trae/agent-7588f62fd8f17250` 与 `main` 指向同一提交（`git rev-list --left-right --count main...HEAD` = `0 0`），工作区干净，未使用旧快照
> 审计方式：逐条对照 README 描述 → 读代码 → 实跑 CLI/测试；**未修改任何代码或 README**
> 环境：Linux / Python 3.13.5 / 干净 venv（`pip install -e .` + 测试依赖）/ 无 docker、无 cppcheck、无 LLM Key

---

## 0. 结论摘要

| 等级 | 数量 | 一句话 |
|:--|:--|:--|
| 阻断 | 4 | 主安装命令（PyPI 未发布）、快速开始第三步、Demo 流程、生产部署命令四处"照抄即失败" |
| 重要 | 12 | 步数/命令数/测试数/覆盖率四个核心数字过时，两个不存在的命令，许可证名实不符，HIL 与"并行四代理"夸大，源码安装+测试路径不可行，路线图失真 |
| 建议 | 10 | 目录清单缺项（含不存在的 `projects/`）、看板/桌面端/插件无使用说明、版本号漂移、MISRA 基准数字与快照不符、中英双段漂移等 |

已核实**无误**的关键描述：47 个 ASPICE 过程域、25 门 G0–G24、8 项嵌入式 C 静态检查、D3 三轮自动修复、Skills 内置技能、50% 上下文护栏、审计哈希链与 `yuleosh audit verify`、Next 16 / React 19 / Tailwind 4 / Electron 43、`yuleosh ui` 默认 8080、12 个工程模板（明细见第 4 节）。

---

## 1. 阻断级（照文档操作必然失败）

### B-1 `pip install yuleosh` 无法安装：包未发布到 PyPI

- **README 位置**
  - L21：`pip install yuleosh → running in 2 minutes.`
  - L73（Quick Start 第 1 步）、L90（Demo）、L354、L487（中文快速开始）、L631（中文 pip 安装）
- **实际与证据**
  ```
  $ pip download --no-deps yuleosh
  ERROR: Could not find a version that satisfies the requirement yuleosh (from versions: none)
  $ pip download --no-deps --index-url https://pypi.org/simple yuleosh
  ERROR: Could not find a version that satisfies the requirement yuleosh (from versions: none)
  ```
  两条索引（内网镜像 + 官方 PyPI）均无该包。README 中所有"15 秒装好"的路径都以此为起点。
- **影响**：外部用户完全无法按 README 开始；Demo、快速开始、pip 安装三节全部在第一步断掉。
- **建议修正**：在发布到 PyPI 之前，把安装段落改为唯一的可行路径——
  `git clone ... && cd yuleOSH && python3.12 -m venv .venv && source .venv/bin/activate && pip install -e .`，
  并在首屏删除 / 标注 "`pip install yuleosh` 待 PyPI 发布"。

### B-2 快速开始第 3 步 `yuleosh pipeline run docs/spec.md` 立即失败（缺 LLM Key）

- **README 位置**：L69–83 `Quick Start — 3 Commands`，含 L82–83 "**3 commands. 2 minutes.** … No MCU board, no compiler setup, no document reading required."；中文同款 L483–496。
- **实际与证据**（实测，`yuleosh init my-project` 成功建出 `docs/spec.md` 后执行第 3 步）
  ```
  $ yuleosh pipeline run docs/spec.md
  ❌ LLM API key not found
  ...
  💡 For demo/testing without a real LLM, use the --mock flag:
      yuleosh pipeline run --mock docs/spec.md
  EXIT=1
  ```
- **影响**：这是全站核心卖点的第一屏。真实用户在第 3 条命令就撞墙，且 README 全文未在 Quick Start 里提示需要 `LLM_API_KEY`。
- **建议修正**：Quick Start 改为 4 步并在第 3 步前显式加一行
  `export LLM_API_KEY=sk-...   # 或 DEEPSEEK_API_KEY / OPENAI_API_KEY / ARK_API_KEY`；
  同时提供"无 Key 体验"分支 `yuleosh pipeline run --mock docs/spec.md`，并删掉 "No … required" 这类绝对表述。

### B-3 `yuleosh demo uart` 的产物与 README 不符，且 Demo 模板文件大面积缺失

- **README 位置**：L87–101（`yuleosh demo uart` → `cd uart-demo && yuleosh pipeline run --mock docs/spec.md`，并给出"你将看到"的输出）；中文段无对应 Demo 节。
- **实际与证据**
  1. 目录名不是 `uart-demo` 而是 `demos/uart`：
     `src/yuleosh/cli/commands/demo_uart.py:156` `target = Path.cwd() / "demos" / "uart"`；实测输出 `✅ Demo project created at: /tmp/demotest/demos/uart`。→ `cd uart-demo` 直接失败。
  2. 模板源目录不存在：`src/yuleosh/cli/commands/demo_uart.py:29` 指向 `<repo>/src/demos/uart`，仓库内**无 `src/demos/`**（`ls src/demos` → No such file or directory）。
     实测 8 个模板文件全部 "Template file missing"：
     ```
     ⚠  Template file missing: .../src/demos/uart/stm32/usart_driver.h  (以及 usart_driver.c / platform_stm32.c /
        esp32/uart_bridge.h / uart_bridge.c / platform_esp32.c / cmake/toolchain_stm32.cmake / toolchain_esp32.cmake)
     ✅  Demo project created at: /tmp/demotest/demos/uart
     ℹ  Files: 11 template files copied     ← 与上面 8 个 missing 自相矛盾
     ```
     实际落盘只有空目录 `demos/uart/{cmake,esp32,stm32}`（0 个文件）。
  3. 因此紧接着的 `yuleosh pipeline run --mock docs/spec.md` 也失败：
     ```
     ❌ Step failed: Spec validation failed:
     ❌ Parse error: [Errno 2] No such file or directory: '/tmp/demotest/demos/uart/docs/spec.md'
     ```
  4. README 展示的 "Hello from yuleOSH Demo UART …" 输出无法产生（无源码可编译）。
- **影响**：README 里唯一的"零门槛体验"路径完全不可用，且 `Files: 11 template files copied` 的假成功会误导用户。
- **建议修正**：先修 `TEMPLATE_DIR`（应指向 `templates/` 或 `src/yuleosh/templates/` 下的 uart 资源并纳入 package-data），README 同步改为
  `cd demos/uart`，并把"你将看到"的输出来自真实一次运行的粘贴；在模板缺失时让命令以非 0 退出而不是打 `✅`。

### B-4 生产部署命令 `cp deploy/.env.production.example deploy/.env.production` 生成的文件不会被 compose 读取

- **README 位置**：L343–349（英文）与 L620–626（中文）：
  ```
  cp deploy/.env.production.example deploy/.env.production
  docker compose -f deploy/docker-compose.yml up -d
  ```
- **实际与证据**
  - `deploy/docker-compose.yml:56-58`：`env_file: - path: .env / required: false`（即固定读 `deploy/.env`）。
  - `deploy/docker-compose.yml:36` 与 `:60`：`${YULEOSH_DB_PASSWORD:?YULEOSH_DB_PASSWORD is required}` —— 无 `.env` 时 compose 在变量插值阶段直接报错退出。
  - 文件头注释（同文件 L10-12）自己写的就是 `cp deploy/.env.production.example deploy/.env`。
- **影响**：按 README 操作 → `.env.production` 不被加载 → `up -d` 因缺 `YULEOSH_DB_PASSWORD` 立即失败；即使用户手填，口令也不会进容器。
- **建议修正**：两段都改成 `cp deploy/.env.production.example deploy/.env`，并补一句"compose 从 compose 文件同目录的 `.env` 读取，生产/预发可用 `-f deploy/docker-compose.prod.yml` 叠加"。
- 备注：本环境无 docker，`up -d` 本身未实测（**未验证**），但变量缺失属 compose 层面确定性失败。

---

## 2. 重要级（数字/命令/事实与代码不符）

### M-1 "102 execution steps" 过时：实际 104 步

- **README 位置**：L159–161（`25-Gate (G0-G24) over 102 execution steps`）、L200–202（`25-gate orchestration … over 102 deterministic execution steps`）、L273（`pipeline/ Agent pipeline orchestrator (102 steps, 25 gates)`）。
- **实际与证据**
  - `src/yuleosh/pipeline/step_handlers/__init__.py:297` 定义 `PIPELINE_STEPS`；实测 `len(PIPELINE_STEPS) == 104`。
  - `tests/test_demo_replay.py:89`：`assert len(manifest["steps"]) == len(PIPELINE_STEPS) == 104`（直接把 104 写进断言）。
  - `docs/aspice-failure-and-nonconformity-register.md:20`（仓库自有口径说明）："顶层执行步骤以 `PIPELINE_STEPS` 为唯一事实源，**当前为 104 步**；RUN-A 的 102 步仅记录当时版本"。
  - 25 门 G0–G24 正确：`tests/test_process_coverage.py:34`、`tests/test_remaining_domains.py:211`、`tests/test_step_handlers_init_deep.py:189` 均断言 `len(GATES) == 25`。
- **影响**：架构图与"4 层架构"细节的可信度；数字与仓库内唯一事实源冲突，审计读者会先质疑文档。
- **建议修正**：三处 `102` → `104`，并加注"步数口径 = `PIPELINE_STEPS` 注册表长度"。

### M-2 "CLI 25 subcommands" 过时：实际 42 个顶层子命令

- **README 位置**：L249（`CLI | src/yuleosh/cli/ | 25 subcommands (pipeline/skills/kg/kpi/coverage/…)`）、L286（`cli/ CLI subcommands (25)`）。
- **实际与证据**：实测 `yuleosh --help` 顶层命令为
  `init, init-autosar, project, template, spec, pipeline, mcp, autonomy, review, ci, ev, evidence, config, stats, demo, traceability, consistency, baseline, gap, hook, plan, kb, lesson, memory, session, kg, device, reverse, compliance, methodology, coverage, audit, autosar, swe6, skills, agents, knowledge, misra, kpi, onboard, loop, ui` = **42**。
- **影响**：严重低估自身能力（导出的 CLI 反而是最好的功能清单）。
- **建议修正**：改为 "42 subcommands"，或改为不写死数字的 "40+ subcommands"；顺带把 `methodology`/`audit`/`release` 等门禁类命令列入示例。

### M-3 "12589+ tests (392 files, all passing)" 过时，且干净环境并非全绿

- **README 位置**：L15（徽章 `tests-12589%2B passed`）、L299（`tests/ 12589+ tests (392 files, all passing)`）、L576（中文同款）。
- **实际与证据**
  - 测试文件数：`find tests -name "test_*.py" | wc -l` = **703**。
  - 用例数：`pytest tests/ --collect-only -q` = **16472 collected**（先补齐 saas 依赖后；未补时 16247 + 6 个收集错误）。
  - 干净 venv 下并非全绿：`pytest tests/ -q --maxfail=5` →
    ```
    FAILED tests/test_alm_jira.py::TestSession::test_session_has_headers          - assert None is not None
    FAILED tests/test_alm_jira.py::TestSession::test_bearer_auth                  - AttributeError: 'NoneType' object has no attribute 'headers'
    FAILED tests/test_alm_jira.py::TestSession::test_basic_auth_with_email        - ...
    FAILED tests/test_alm_polarion.py::TestSession::test_session_has_auth_headers - ...
    FAILED tests/test_alm_polarion.py::TestSession::test_basic_auth_mode          - ...
    5 failed, 896 passed, 8 skipped in 102.31s
    ```
    根因：`src/yuleosh/alm/jira.py:89`、`src/yuleosh/alm/polarion.py:89` 惰性 `import requests`，而 `pyproject.toml` 依赖与 extras（L13–53）**均未声明 `requests`**。单跑这两个文件稳定 **6 failed / 60 passed**。
- **影响**：徽章、目录说明、以及"all passing"三处同时失真；ALM 集成在默认安装下不可用（用户装完 `pip install -e .` 后 Jira/Linear 集成会 ImportError）。
- **建议修正**：数字改为 `16472 tests / 703 files`（或干脆不写死）；把 `requests` 加入 `[project.dependencies]` 或 `alm` extra；"all passing" 改为"CI 全绿"并附 workflow 链接。

### M-4 覆盖率徽章 90.87% 是 v3.14.0 的旧快照，与当前代码和自身门禁口径都不符

- **README 位置**：L16 `coverage-90.87%25-success`。
- **实际与证据**
  - 数字来源：`RELEASE_NOTES.md:185` `| 覆盖率 | **90.87%**（行 46469/50104 + 分支 14466/16950 加权） |`，同一表格上一行写的是 "**全量测试 (v3.14.0)** 12535 passed" —— 即该数字来自 v3.14.0（早于 v4.0.0）。
  - 当前代码规模已变化：本机 `pytest --collect-only --cov` 报表 `TOTAL 89433` 语句（旧快照 50104），分母增长 ~78%，旧百分比不可能继续成立。
  - 项目自身门禁口径也不是 90%：`pyproject.toml:99` `fail_under = 60`、`.github/workflows/ci.yml:190` `--cov-fail-under=60`、`pytest.ini:9` 本地地板 `--cov-fail-under=5`。
- **影响**：合规类产品用旧覆盖率做宣传，风险高于普通项目；与自家 CI 门槛（60%）相差 30 个百分点，容易被审计方直接质疑。
- **建议修正**：删除 90.87% 徽章，改为 Real 值或改为"CI 门禁 60%（`ci.yml`）"的如实表述；若要保留百分比，附注测量日期与 commit。
- **验证状态**：**部分核实**。本地全量 + coverage 运行 8 分钟仍停在 4%（下详）后终止，未取得当前总覆盖率实数；但"数字来自 v3.14.0 快照、且分母已从 50104 涨到 89433"是确定事实。

### M-5 `yuleosh help` 不是有效命令

- **README 位置**：L374（`From Source` 段末行）、L649（中文"源码安装"段末行）。
- **实际与证据**
  ```
  $ yuleosh help
  yuleosh: error: argument command: invalid choice: 'help' (choose from init, init-autosar, ... ui)
  ```
  顶层命令表（实测 `yuleosh --help`）无 `help`；且没有 `--version` 选项。
- **影响**：源码安装段最后一条"验证安装成功"的命令报错，用户会误以为安装失败。
- **建议修正**：改为 `yuleosh --help`；如确实希望有 `help` 子命令，则补实现（本报告不改代码）。

### M-6 `yuleosh audit-report` 不存在（README 用它解释 E1–E3 评级）

- **README 位置**：L723（"审计报告（`yuleosh audit-report`）中的 E1–E3 等级…"）。
- **实际与证据**
  - `pyproject.toml:55-56` 只注册了 `yuleosh = "yuleosh._entry:main"` 一个 console script。
  - `yuleosh audit --help` 的子命令为 `{evidence, sync-check, code-style, verify}`，无 `report`；顶层 42 个命令里也没有 `audit-report`。
  - 真实入口是模块方式：`python -m yuleosh.report.audit_report --help` 可用（`src/yuleosh/report/audit_report.py:1024 def main()`），实测能打印 `--evidence-dir/--format {html,pdf,json,text,all}` 等参数。
  - 顺带：仓库内 `docs/api/report_api.md:20` 也写 "CLI entry point for `yuleosh audit-report`"，同属过时描述。
  - E1–E3 逻辑本身存在：`src/yuleosh/report/audit_report.py:456-460`，且文件头 L13 明确"NOT capability level"，与 README 的自我澄清一致。
- **影响**：读者按命令复现 E1–E3 会直接失败，进而怀疑"合规评级说明"整节。
- **建议修正**：改为 `python -m yuleosh.report.audit_report`（或补注册 console script 后统一为 `yuleosh audit report`），并同步修 `docs/api/report_api.md`。

### M-7 指向 `docs/USER-GUIDE.md` 的链接失效

- **README 位置**：L64–65 `📖 完整使用说明: [docs/USER-GUIDE.md](docs/USER-GUIDE.md)`。
- **实际与证据**：`ls docs/USER-GUIDE.md` → No such file；实际文件在 `docs/guides/USER-GUIDE.md`（`RELEASE_NOTES.md:176` 也提到该文档以 `README 入口` 交付）。
- **影响**：README 唯一的"完整使用说明"入口 404，新用户失去唯一系统性指引。
- **建议修正**：链接改 `docs/guides/USER-GUIDE.md`（并考虑在根目录保留一个跳转说明）。
- 附带（同一条链的文档问题）：该指南 L25 写 `# 前提: Python ≥ 3.10, Git`、L26 写 `pip install yuleosh`，均与 `pyproject.toml:11 requires-python = ">=3.12,<3.14"` 和 B-1 冲突；指南头部标注 "适用版本: v3.13+"，已落后于 4.2.x。

### M-8 许可证"名实不符"：标题写 Elastic 2.0，正文是 MIT

- **README 位置**：L13（徽章 `license-Elastic%202.0`）、L390–394（"The open source edition is free under the Elastic License 2.0"、"**Open Source** (Elastic License 2.0) | Free"）、L446、L656/660（中文"开源版 (Elastic License 2.0) 免费"）、L741。
- **实际与证据**
  - `LICENSE:1` 标题 `Elastic License 2.0`，但 `LICENSE:5-20` 正文是标准 **MIT** 文本（"Permission is hereby granted, free of charge, … deal in the Software without restriction … THE SOFTWARE IS PROVIDED 'AS IS'"），全文 21 行，无 Elastic 条款（无"不得作为托管服务提供"、无 license key 条款）。
  - `pyproject.toml:29` 分类器写 `License :: OSI Approved :: Elastic License 2.0` —— Elastic 2.0 并非 OSI 认证许可（同时该 classifier 值本身也不在 PyPI 合法值列表内）。
- **影响**：对合规产品是高风险项：README 承诺的许可与随包发布的许可证正文不一致，二元表述（"开源"+"Elastic 2.0"）在法务与客户尽调中都会被追问。
- **建议修正**：先确定真实许可——若为 MIT，则 `LICENSE` 标题改 MIT、README/徽章/classifier 统一为 MIT 并保留 "Open Source"；若确为 Elastic 2.0，则替换为 Elastic 全文并删掉"开源版/OSI Approved"措辞（改为 source-available）。

### M-9 HIL"一条命令自动刷写/串口监视/GDB"在主链路不可达

- **README 位置**：L113–114（`Built-in adapters for OpenOCD (STM32), JLink (ARM Cortex-M), and esptool (ESP32). Auto-flash, serial monitor, and GDB debugging — one command away.`）；L508–509 中文同款；架构图 L178–184 的 `Deploy Hardware OpenOCD / JLink / esptool` 节点。
- **实际与证据**
  - 适配器确实存在：`src/yuleosh/hardware/flasher.py:198 OpenOCDFlasher`、`:281 JLinkFlasher`、`:383 ESPToolFlasher`；`monitor.py`/`debugger.py` 亦存在。
  - 但全仓库**没有任何生产调用方**：`grep -rn "OpenOCDFlasher|JLinkFlasher|ESPToolFlasher" --include=*.py .` 除 `hardware/flasher.py` 自身外，仅命中 `tests/test_hardware_flasher.py`。
  - `src/yuleosh/pipeline/step_handlers/*.py` 无 flasher 引用；`PIPELINE_STEPS` 无 deploy/flash 步骤（只有 `codegen-deploy` = 代码产物部署，见 `step_handlers/__init__.py:326-327`）；CLI 42 个命令中无 `flash`（`yuleosh device` 只做设备池 `list/add/remove/check/events/acquire/release`）。
- **影响**：硬件在环是 README 三大卖点之一，实际只有库函数 + 单测，用户"一条命令"找不到入口。属夸大描述。
- **建议修正**：改为"提供 OpenOCD/JLink/esptool 刷写适配器类与串口/GDB 封装，可通过 Python API 或插件调用（CLI 入口待接）"，或补一个 `yuleosh flash` / pipeline `deploy` 步骤后再恢复原表述。

### M-10 "并行四代理审查矩阵"与实现（串行）及 README 自身另一处描述冲突

- **README 位置**：L111（`Parallel 4-agent review matrix covering architecture, domain correctness, coding style, and test coverage.`）；L506 中文"四代理并行审查矩阵"。
- **实际与证据**
  - `src/yuleosh/review/run.py:358-364` `REVIEWER_MAP`：`feature` → `[review_architecture, review_domain_modeling, review_code_style, review_coverage]`（**4 个，数量正确**），`embedded` → `[architecture, embedded_c, style, coverage]`。
  - 但执行是**串行 for 循环**：`run.py:381` `for reviewer_fn in reviewers:`（文件内无 ThreadPool/asyncio/并发原语）。
  - README 自身在 L217 写的是 "**Layer 2.5 — AI Review**: multi-role review matrix (**sequential**)+ external agent dual-track" —— 与 L111 的 "Parallel" 自相矛盾。
  - 另注：`run.py:27` 的 findings 分类已含 `security`（architecture|domain|style|security|coverage），L111 的四项列举也略有滞后。
- **影响**：性能承诺（并行）不成立；同一文档两处互斥，读者无法判断。
- **建议修正**：L111/L506 的 "Parallel" 删掉，改为 "sequential 4-reviewer matrix (architecture / domain / style / coverage，另含 security 类别)"，与 L217 对齐。

### M-11 "From Source + Run Tests"路径实测不可行（`.[dev]` 装不上；dev 缺 saas 依赖）

- **README 位置**：L367–375（`pip install -e ".[dev]"`、`yuleosh help`）与 L377–384（`ulimit -n 4096` + `pytest tests/ --cov=src/yuleosh`）；中文 L642–650 用的是 `pip install -e .`（无 dev）。
- **实际与证据**
  1. `pip install -e ".[dev]"` 在本机（Linux / Python 3.13.5）**直接失败**：
     ```
     ERROR: Could not find a version that satisfies the requirement pgserver>=0.1.4; extra == "dev" (from yuleosh[dev]) (from versions: none)
     ```
     换成官方源 `--index-url https://pypi.org/simple` 同样 "from versions: none"（`pyproject.toml:49` 声明了 `pgserver>=0.1.4`）。
  2. 即便绕过 `pgserver` 单独装齐 `pytest/pytest-cov/pytest-mock/pytest-asyncio/pytest-randomly/numpy/sqlite-vec`，`pytest tests/` 仍有 **6 个收集错误**（`test_oidc_verification.py`、`test_v380_a1_auth_unify.py`、`test_alpha01_full_flow.py`、`test_onboarding_e2e.py`、`test_pipeline_checkpoint_board.py`、`test_pipeline_trigger_security.py`），根因 `ModuleNotFoundError: No module named 'jwt'` —— 因为 `pyjwt`/`bcrypt` 放在 `saas` extra（`pyproject.toml:43`），而 `dev` extra（L49）不含它们。补装 `pyjwt bcrypt psycopg2-binary` 后收集错误归零（16472 collected）。
- **影响**：README 的"跑测试"章节按字面执行得到红环境，与"all passing"叙事冲突；贡献者第一步就会卡住。
- **建议修正**：`dev` extra 增补 `pyjwt`、`bcrypt`（或把 `dev = ["yuleosh[saas]", ...]`）；对 `pgserver` 注明"仅 macOS/白名单平台可用，Linux 下请 `pip install --no-deps -e .` 后按需安装"，并补一句"无 saas 依赖时 6 个测试文件无法收集"。
- 备注：`ulimit -n 4096` 那条对 macOS 的说明本身合理，未发现问题。

### M-12 路线图与实际版本脱节（英文段尤甚）

- **README 位置**：L400–413（英文 Roadmap）、L666–686（中文路线图）。
- **实际与证据**
  - 英文版止于 `v3.5.0 … 🚧` 与 `v4.0.0 … 📋`；中文版列到 `v3.12.x ✅` 与 `v4.0.0 📋`。两段不一致（英文段缺 v3.5.x–v3.12.x 六行）。
  - 实际版本：`pyproject.toml:7 version = "4.2.1"`、`frontend/package.json:3` / `desktop/package.json:3` 均 4.2.1；`CHANGELOG.md` 已有 `[4.2.0] — 2026-09-02`、`[4.1.0] — 2026-08-31`、`[4.0.0]`；`RELEASE_NOTES.md:1` 已是 v4.0.0 发布通告（2026-08-21）。
  - 即：路线图既把已完成的 v3.5.0 标为 `🚧`，又把已发布并迭代到 4.2.x 的 v4.0.0 标为 `📋`，且完全没有 v4.1/v4.2 行。
- **影响**：路线图是采购/审计方最常看的一节，"计划项"与"已发布"错位会直接影响可信度。
- **建议修正**：中英两段合并为同一张表，补 v4.0.0(✅ 2026-08-21) / v4.1.0(✅) / v4.2.x(✅，标注"当前")，并把下一版（v4.3 / v5）写成真实计划；删掉英文段独立的旧表。

---

## 3. 建议级

| # | README 位置（原文摘要） | 实际情况与证据 | 建议修正 |
|:--|:--|:--|:--|
| S-1 | L298 与 L575：`projects/ Demo/sandbox projects (demo-project, my-project, test-proj, test-dogfood)` | 仓库根**无 `projects/`**（`ls -d projects` → No such file）。实际内容散落在 `.yuleosh/`、`specs/`、`demo/` | 删除该行；若要说明示例，指向真实存在的 `demo/`、`specs/` |
| S-2 | L269–311 / L569–588 目录树 | 漏掉大量现有包：`sil/`、`compliance/`、`mcp/`、`workspace/`、`report/`、`device/`、`agent_packs/`、`engine/`、`autosar/`、`plan/`、`hooks/`、`adapter/`、`templates/`、`knowledge/`、`knowledge_management/`、`realtime.py`、`store_pg.py`、`demo_cloud_sync.py`（均已 `ls` 验证存在） | 按 `src/yuleosh/` 实际目录重生成；或改为"以下为核心目录，完整清单见 `docs/architecture.md`"以免再次腐烂 |
| S-3 | L308 `docker-compose.yml Production Docker Compose`；L585 中文同款 | 根 `docker-compose.yml` 文件头自述"**一键本地体验**"，且 `YULEOSH_AUTH_DISABLED=true`；生产编排在 `deploy/docker-compose.yml`（+ `docker-compose.prod.yml` 叠加、`helm/`、`k8s/`） | 根文件标注"本地体验（8080，免认证）"；生产指向 `deploy/docker-compose.yml` |
| S-4 | L116–117 / L511–512 只提 "SaaS dashboard"；L251 `Dashboard UI frontend/`；L571–574 只列目录 | README 全文**无任何前端/桌面端/插件启动说明**，全文亦无端口号。实测：`yuleosh ui` 默认 `127.0.0.1:8080`（`ui/launcher.py:60`、`--port` help 文案）；未构建 `frontend/out` 时 `GET /dashboard` 返回 `{"error": "Static files not found"}`（`frontend/out`、`frontend/.next` 均不在仓库中） | 增加"看板"小节：`cd frontend && npm ci && npm run build` → `yuleosh ui --open` → 访问 `http://127.0.0.1:8080/dashboard`；桌面端 `cd desktop && npm i && npm start`；插件 `cd vscode-extension && npm i && npx vsce package` |
| S-5 | L14 徽章 `python-3.12` | `pyproject.toml:11` 是 `>=3.12,<3.14`；`Dockerfile:10,19` 基础镜像为 `python:3.13-slim`；README L370 自己写"3.12 首选，3.13 亦可" | 徽章改 `python-3.12 | 3.13`，并在 Docker 段说明镜像默认 3.13 |
| S-6 | L12 版本徽章 `4.2.1` | 版本号四处不一致：`pyproject.toml:7` = 4.2.1；`frontend/package.json:3` = 4.2.1；`desktop/package.json:3` = 4.2.1；但 `src/yuleosh/__init__.py:10 __version__ = "4.2.0"`、`vscode-extension/package.json:5` = 4.2.0，`CHANGELOG.md` 最新为 `[4.2.0]` 且无 4.2.1 条目；CLI 也没有 `--version` | 统一版本来源（建议 `__version__` 由 packaging 元数据读取）并补齐 4.2.1 的 CHANGELOG；README 标注版本时说明"对应 commit" |
| S-7 | L700–717 "MISRA 基准已知限制：**11 个场景**（5 个 known-positive 漏检 + 6 个 clean-code 误报）" | `benchmark/results/misra-benchmark-report.json` 当前快照：`summary.total_cases = 27`、`false_positives = 15`、`false_negatives = 0`；按 `class` 计数为 `fp 11 / tp 6 / tn 4 / fn 4 / unknown 2`。与"5 FN + 6 FP"不一致。（本机无 cppcheck，未能复测，且 `tests/test_misra_benchmark.py:173,237` 在工具缺失时会整体 skip，故此项为**文档与快照不一致**，非行为回归） | 用快照里的真实统计重写该段，或改为"详见 `benchmark/results/misra-benchmark-report.json`（快照日期/cppcheck 版本）"避免写死数字 |
| S-8 | L37 `> **🇬🇧 English** · [🇨🇳 中文](#yuleosh-嵌入式软件合规开发自动化平台)` | 标题实为 `# yuleOSH — 嵌入式软件合规开发自动化平台`（L456）；按 GitHub 锚点规则（小写、去标点、空格转 `-`）应为 `#yuleosh--嵌入式软件合规开发自动化平台`（双连字符）。**推断**（未在 GitHub 渲染验证） | 锚点改为双连字符，或直接把中文标题里的 `—` 去掉 |
| S-9 | L250 `API | 14+ resource handlers` | `src/yuleosh/api/router.py:88-107` 的 `ROUTES` 已有 18 条（health/wizard/spec/pipeline/ci/review/evidence/project/stats/notify/apikeys/secrets/audit/auth/kb/compliance/me/org），另有 tenant/billing 等懒加载；`api/*.py` 共 54 个模块 | 改为"20+ 资源路由（含懒加载）"，或不写数字 |
| S-10 | L122–123 在英文段有 "🛡️ Security & Auditability" 特性条目 | 中文"核心特性"（L502–539）**无对应条目**，但中文 L694–696 的"安全"只链到 SECURITY.md；另外英文段缺中文段的 v3.5.x–v3.12.x 路线图行（见 M-12） | 中英两段按同一骨架对齐（同一组特性、同一张路线图），或明确"中文为精简版，以英文为准"并删掉只在单侧存在的承诺 |

---

## 4. 已核实无误的关键描述（避免误伤，供维护者保留）

| README 描述 | 核实方式与证据 |
|:--|:--|
| 47 个 ASPICE 过程域（SWE/SYS/HWE/MLE/SUP/MAN/ACQ/SPL/PIM/REU/VAL），L17/L60/L120/L203/L477/L515 | `build_coverage_matrix()` 实测 **47 个 distinct process_ids**（ACQ.1-4 / HWE.1-4 / MAN.1-6 / MLE.1-4 / PIM.1-3 / REU.1-2 / SPL.1-2 / SUP.1-10 / SWE.1-6 / SYS.1-5 / VAL.1），且每个过程域都同时具备 `generation` 与 `verification` 两类活动（逐过程打印验证）；共 114 个 activity |
| 25 门 G0–G24 | `len(GATES) == 25`，首尾 `G0`/`G24`；三处测试断言 25 |
| "8 embedded-C static analysis checks"（L111/L506） | `src/yuleosh/review/c_review.py` 内含 8 个编号检查块（`:191` volatile、`:220` barrier、`:235` 中断竞争、`:277` 看门狗位置、`:302` 未保护全局、`:323` 硬延时、`:336` 大栈局部变量、`:356` release 遗留 printf/调试） |
| 资源使用预测（stack/heap/flash/RAM） | `src/yuleosh/review/resource_predictor.py` 存在 |
| D3 生成闭环"最多 3 轮自动修复" | `src/yuleosh/codegen/engine.py:292` `max_retries: Max repair rounds after a failed compile (default 3)` |
| 内置技能 `autosar-coding`/`misra-fix`/`python-testing` + `yuleosh skills list/show` | `yuleosh skills list` 实测三项均在内；`yuleosh skills {list,search,show}` 子命令存在（注册表总量远大于 3，README 未夸大数量） |
| Context guard "reference injection >50%" | `src/yuleosh/pipeline/context_guard.py:18-19`（≤50% normal，>50% 降级 reference），无静默截断 |
| S.U.P.E.R 启动分析 | `step_handlers/__init__.py:310` `("super-analysis", "小明", "S.U.P.E.R 启动分析", ...)` |
| 审计日志 `data/audit/YYYY-MM-DD.jsonl` + `yuleosh audit verify` 退出码 0/1 | `src/yuleosh/audit/__init__.py:8`、`audit/model.py:29-30`；实测 `yuleosh audit verify` 输出 `✅ 审计日志哈希链完整（安全可审计）`，EXIT=0；`audit evidence` 子命令存在 |
| 三层 CI（L1/L2/L2.5/L3） | `yuleosh ci run {1/2/2.5/3}` 帮助文案与实现一致 |
| 混合语言 CI `project_language: mixed` | `src/yuleosh/ci/config.py:264` 注释 `"go" | "python" | "c" | "mixed"`，`:421` 赋值路径存在 |
| 知识图谱 PostgreSQL 递归 CTE | `src/yuleosh/knowledge_graph/_graph_traversal.py:53,94` `WITH RECURSIVE` |
| 看板技术栈 Next 16 / React 19 / Tailwind 4 | `frontend/package.json:24-25,45`（`next ^16.3.0`、`react 19.2.7`、`tailwindcss ^4`） |
| 桌面端 Electron 43 | `desktop/package.json:25` `electron ^43.2.0` |
| `yuleosh ui` 默认端口 8080 | `ui/launcher.py:60`、`cli/main.py:735`；实测 `yuleosh ui --no-auth --port 8099` 正常启动并响应 |
| `specs/` 目录结构与文件清单（L313–329） | `specs/modules/{spec-fta,spec-fault-injection,spec-knowledge-management,tech-fta,tech-fault-injection,tech-knowledge-management}.md`、`specs/submodules/{compliance-engine,evidence-module,pipeline-module}.md` 全部存在 |
| `docs/specs-directory-structure.md` 链接 | 文件存在 |
| L3 方法论"一键挂载" | `yuleosh methodology init` 实测生成 `.yuleosh/agents/*`（6 个 md）+ `CONTEXT.md` + `ci-config.yaml`；`yuleosh methodology check`（六维检查）与 `scripts/build-methodology-gate-standalone.py` 独立门禁构建脚本俱在 |
| 12 个内置模板（USER-GUIDE 说法） | `yuleosh template list` = 12 |

---

## 5. 无法验证 / 推断项（明确标注）

| 项 | README 位置 | 原因 |
|:--|:--|:--|
| 覆盖率当前真实值 | L16 | 全量 `pytest --cov` 在本机运行 8 分钟仍停在 4%（伴生 6 处失败），判定为挂起后终止；**未取得当前实数**。仅确认旧值来自 v3.14.0 且分母已翻倍 |
| "CI Passing" 徽章 | L10 | 本环境无法访问 GitHub Actions 运行历史 |
| Docker / compose 实际拉起 | L341–349、L618–626 | 本机 `docker: command not found`；仅静态核对 compose 文件（B-4 的 env 文件名与强制变量是静态确定事实） |
| 一键安装脚本 `curl … | bash` | L359–363、L636–640 | 需联网 `git clone` + 建 venv，未执行；静态看 `install.sh:294-299` 走 `git clone`，`install.sh:236` 首装 `pip install -e ".[dev]"`（同样会撞 M-11 的 `pgserver`），失败后回退 `-e .`；另 `install.sh:23 MIN_PYTHON="3.10"` 与 `pyproject.toml:11`（>=3.12）不一致，建议一并修正 |
| "yuleDKCS 实测 MISRA 690 → 0"（L135/L527） | 外部项目指标 | 本仓库无该数据，属外部实测声明，**无法核实** |
| "已在 yuleASR 试点成功"（L132/L524） | 另一仓库 | 本次未读取 yuleASR 仓库 |
| 全量测试通过率 | L299/L576 | 同上（跑 900 例停在第 5 个失败；仅确认 ALM 6 例在干净环境必失败） |
| EN 锚点失效（S-8） | L37 | 基于 GitHub 锚点生成规则的推断，未在 GitHub 页面渲染验证 |

---

## 6. 复现用的关键命令（本次审计实际执行）

```bash
# 基线确认
git rev-parse --abbrev-ref HEAD; git log -1 --format='%H %ci %s'
git rev-list --left-right --count main...HEAD        # → 0  0

# 安装（B-1 / M-11）
pip download --no-deps yuleosh                                        # → 找不到
pip download --no-deps --index-url https://pypi.org/simple yuleosh    # → 找不到
python3 -m venv /tmp/venv && /tmp/venv/bin/pip install -e ".[dev]"    # → pgserver 无可用分发

# 快速开始 / Demo（B-2 / B-3 / M-5）
yuleosh init my-project && cd my-project && yuleosh pipeline run docs/spec.md   # → LLM API key not found, EXIT=1
yuleosh demo uart                                       # → demos/uart + 8 个 template missing
cd demos/uart && yuleosh pipeline run --mock docs/spec.md               # → docs/spec.md 不存在
yuleosh help                                            # → invalid choice: 'help'

# 命令面与数字（M-1 / M-2 / M-3）
yuleosh --help                                          # → 42 个顶层命令
python -c "from yuleosh.pipeline.step_handlers import PIPELINE_STEPS as S; print(len(S))"   # → 104
python -c "from yuleosh.pipeline.gates import GATES; print(len(GATES), GATES[0]['gate'], GATES[-1]['gate'])"  # → 25 G0 G24
find tests -name "test_*.py" | wc -l                    # → 703
pytest tests/ --collect-only -q                         # → 16472 collected（补 saas 依赖后）
pytest tests/ -q --maxfail=5                            # → 5 failed / 896 passed（ALM，缺 requests）

# 看板 / 审计 / 报告入口（S-4 / M-6）
yuleosh ui --no-auth --port 8099                        # → 起服务，GET /dashboard 返回 {"error":"Static files not found"}
yuleosh audit --help                                    # → {evidence,sync-check,code-style,verify}（无 report）
python -m yuleosh.report.audit_report --help            # → 可用（README 写的 yuleosh audit-report 不可用）
yuleosh audit verify                                    # → ✅ 哈希链完整，EXIT=0
```

> 审计过程未修改仓库任何文件；测试过程产生的 `htmlcov/`、`.coverage` 已清理，`git status` 为空。
