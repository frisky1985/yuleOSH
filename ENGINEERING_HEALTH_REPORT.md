# yuleOSH 工程体检报告

- 仓库：`yuleOSH`（工作区 `/workspace/yuleOSH-jv9j7eyp`），HEAD `2dd7b0e`，分支 `trae/agent-ca67cbe1f27357a5`
- 体检方式：**只读分析 + 隔离环境实测**（代码未做任何修改；所有依赖装在 `/tmp/oshvenv`，探针数据写在 `/tmp/ohtest`）
- 体检日期：2026-12-31
- 证据分级：每条问题标注 **【已核实】**（读过代码、或本次实测复现）或 **【推测】**（基于代码结构推断，未实测）

---

## 0. 结论摘要

### 整体健康度：**中等偏下（可维护性尚可，可发布性有硬伤）**

| 维度 | 评价 | 依据 |
| --- | --- | --- |
| 架构分层 | 良 | `src/yuleosh` 40+ 子包职责基本清晰，`pipeline/safe_run.py`、`pipeline/gates.py`（25 门契约测试）质量高 |
| 包边界 | **差** | 20+ 处运行时 `sys.path` 改写，3 处 `from store import Store` 造成同名双模块实例 |
| 构建与依赖 | **差** | 三套依赖清单互相漂移；`pip install -e ".[dev]"` 在 Python 3.13 直接失败；生产镜像缺前端产物 |
| 测试基础设施 | 差（可运行性）／良（用例质量） | 全量跑不完（收尾崩在 `OSError: [Errno 9] Bad file descriptor`）；但已能跑到的子集几乎全绿，用例本身写得不错 |
| CI 有效性 | **差** | 前端 49 个 jest、桌面端 7 个 jest、playwright、VS Code 插件全部不在 CI 内；RTM 门禁静默跳过 |
| 安全边界 | **差** | `/api/v1/desktop/*` 与 `/api/v1/workspaces/*` 在鉴权开启时仍可匿名读，`desktop` 的 DELETE/PATCH 无鉴权 |
| 跨端一致性 | 中 | 端口/版本/健康检查路径三处漂移，但协议层（`/api/v1`、Cookie 鉴权）设计统一 |

### 最优先的 3 件事

1. **修 CI 与测试的"取证能力"**：让全量 pytest 能跑完并产出汇总（当前 100% 复现收尾崩溃），再把前端/桌面端/插件的测试接进 CI。没有可信的测试信号，后面所有判断都只能靠人读代码。
2. **补齐鉴权边界**：`/api/v1/desktop/*`（读 + DELETE/PATCH）、`/api/v1/workspaces/*` 加 `@require_auth`，并在 `ui/api_dispatch.py` 加一道"默认 fail-closed、白名单放行"的总闸，避免"哪个 handler 忘了装饰器就裸奔"。
3. **统一依赖与产物**：`src/requirements.txt` 与 `pyproject.toml` 合并成单一事实来源、去掉 `pgserver` 对 3.13 的阻塞、把 `frontend/out` 纳入镜像构建；否则 Python 3.13 与 PostgreSQL 这两条被官方声明的部署路径都是坏的。

---

## 1. 严重程度 P0（阻断 / 安全 / 正确性）

### P0-1 全量 pytest 收尾崩溃，CI 拿不到汇总 【已核实，实测复现】

- 位置：`tests/conftest.py:19-113`（std-fd 守卫）、`tests/conftest.py:117-133`（`pytest_runtest_logreport` 修复钩子）
- 现象：按 CI 完全一致的参数跑全量用例，末尾必然出现：
  ```
  File ".../_pytest/config/__init__.py", line 254, in _console_main
      sys.stdout.flush()
  OSError: [Errno 9] Bad file descriptor
  Exception ignored on flushing sys.stdout
  ```
  进程以非 0 退出，**整轮汇总（passed/failed 计数）全部丢失**。
- 影响：CI 只能看到"红"，看不到"哪里红"；`ci-failure-report-6bbef9a2.md:3` 记录的 `50 failed / 73 errors` 就是这种状态下人工抢救出来的。这是本仓库所有质量信号不可信的总根源。
- 根因分析：conftest 的守卫只拦 `os.close()`，且用 `_same_file(fd, backup)` 判断"是否仍是启动时那份文件"。而 pytest 的 `capture=fd` 会把 fd 1 换成自己的临时文件，此时 `fstat` 比对必然不相等 → 守卫放行 → fd 1 被关掉 → 收尾 flush 崩溃。`/tmp/yuleosh-pytest-std-fd.log` 在本次运行中**未生成**，说明"被拦下的 os.close(1)"不是本次肇事路径。
- 修复建议（按性价比排序）：
  1. 用 `pytest -p no:cacheprovider --capture=sys` 二分定位肇事用例（
     `--capture=sys` 下 fd 1 不再被替换，守卫的比对会重新生效，能直接抓到调用栈）；
  2. 去掉 `except` 里对 `_same_file` 的依赖，改为"任何对 fd∈{0,1,2} 的 `os.close` 一律拒绝并告警"；
  3. 收尾汇总改用 `pytest_terminal_summary` 钩子 + 强制 `--junitxml`（本次实测中，崩溃发生在会话结束前，`--junitxml` 同样**没能落盘**，所以这一步必须和 1/2 一起做才有效）。

### P0-2 `/api/v1/desktop/*` 读接口与 DELETE/PATCH 无鉴权 【已核实，实测 200】

- 位置：
  - `src/yuleosh/api/desktop.py:640`（`handle_desktop` 无 `@require_auth`）
  - `src/yuleosh/api/desktop_domains/projects.py:56-57`（只有 POST 检查 `user`）
  - `src/yuleosh/api/desktop_domains/projects.py:70-74`（PATCH/PUT、DELETE **完全没有**用户检查）
  - 对照：`src/yuleosh/api/desktop_domains/_access.py:23-24` 的严格模式由 `YULEOSH_GOVERNANCE_STRICT` 控制，**默认关闭**
- 实测（`YULEOSH_AUTH_ENABLED` 生效、未带任何凭证）：
  ```
  GET /api/v1/desktop/projects            → 200 {"ok":true,"projects":[]}
  GET /api/v1/desktop/settings/llm        → 200 {"provider":"deepseek",...}
  GET /api/v1/spec                        → 401（对照组，说明鉴权本身是工作的）
  ```
- 影响：鉴权开启的多租户部署下，任何能访问 8080 的人可以枚举/读取项目、读取 LLM 配置，并 `DELETE /api/v1/desktop/projects/{id}` 删除项目（`projects.py:72-74` 直连 `workspace.delete_project`）。
- 修复建议：给 `handle_desktop` 加 `@require_auth`；`_access.project_access_error` 的严格模式改为默认开启（用环境变量显式"降级"而不是"升级"）；DELETE/PATCH 与 POST 保持同一套 `user` 判定。

### P0-3 `/api/v1/workspaces/*` 无鉴权，且 GET 会写库 【已核实，实测 200 + 记录被创建】

- 位置：`src/yuleosh/api/workspaces.py:48`（无 `@require_auth`）、`src/yuleosh/api/workspaces.py:59`（`get_or_create_for_project`）
- 实测：`GET /api/v1/workspaces/by-project/probe` → `200 {"ok":true,"data":{"workspace":{"id":1,...}}}`，**一次匿名 GET 就在库里落了一条 workspace**。
- 影响：①匿名数据泄露；②GET 非幂等，违反 HTTP 语义，爬虫/预取/重试都会制造脏数据。
- 修复建议：加 `@require_auth`；把"隐式创建"拆成显式 `POST /workspaces`，GET 只读或返回 404。

### P0-4 PostgreSQL 后端缺失 27 个方法，生产默认路径会 AttributeError 【已核实】

- 位置：`src/yuleosh/store.py`（`Store`，112 个方法） vs `src/yuleosh/store_pg.py`（`PostgresStore`，87 个方法）；接口基类 `src/yuleosh/store_interface.py` 只声明了 78 个
- 仅 SQLite 有、PG 没有的方法（节选）：`get_org_llm_config`、`set_org_llm_config`、`record_pipeline_run`、`get_pipeline_run`、`list_pipeline_runs`、`finish_pipeline_run`、`get_user_by_email`、`update_user_password`、`get_role_permissions`、`save_role_permissions`、`rename_project`、`update_org_project`、`add_permission_audit`、`list_permission_audit`…
- 生产调用点（未包 try/except，会直接 500）：`src/yuleosh/api/members.py:298`、`src/yuleosh/api/members.py:390`、`src/yuleosh/api/usage.py:212`、`src/yuleosh/api/project.py:292`、`src/yuleosh/ui/auth_extended.py:600,644,662`、`src/yuleosh/demo_cloud_sync.py:44`
- 触发条件：`deploy/docker-compose.yml:60` 明确注入 `YULEOSH_DB_URL=postgresql://...`，即**生产/预发默认就是 PG 后端**。
- 影响：成员管理、用量/LLM 配置读写、项目重命名、演示账号种子在 PG 模式下 500；而 SQLite 模式下测试全绿，问题被掩盖。
- 修复建议：把这 27 个方法提到 `store_interface.AbstractStore` 作为 `@abstractmethod`（抽象类会立刻在导入期把所有缺口暴露出来），再逐个实现 PG 版本；同时在 CI 加一条 `YULEOSH_DB_URL=postgresql://` 的最小冒烟（nightly-compose 已有容器，加一个 API 冒烟即可）。

### P0-5 `pip install -e ".[dev]"` 在 Python 3.13 直接失败 【已核实，实测】

- 位置：`pyproject.toml:11`（`requires-python = ">=3.12,<3.14"`）、`pyproject.toml:49`（`pgserver>=0.1.4`）
- 实测输出：
  ```
  ERROR: Could not find a version that satisfies the requirement pgserver>=0.1.4
         (from yuleosh[dev]) (from versions: none)
  ```
- 影响：仓库对外声明支持 3.12–3.13，但 3.13 上连开发环境都装不起来；`README` 与 `CONTRIBUTING` 里的安装步骤在 3.13 上必然失败。CI matrix 只有 3.12（`.github/workflows/ci.yml:67`），所以一直没被发现。
- 修复建议：把 `pgserver` 从 `dev` 拆到独立 extra（如 `dev-pg`），或加环境标记 `pgserver; python_version < "3.13"`；顺手把 CI matrix 加回 3.13（注释里提到"4 个 Python 版本"已退化成 1 个）。

---

## 2. 严重程度 P1（严重，但有绕行空间）

### P1-1 依赖清单三套并存，生产镜像缺 9 个运行时依赖 【已核实】

- 位置：`pyproject.toml:13-25`（12 个运行时依赖） vs `src/requirements.txt:1-7`（7 个）vs `deploy/Dockerfile.backend:9`（`COPY src/requirements.txt .` 后安装）
- 缺失项：`msgpack`、`starlette`、`click`、`pillow`、`openpyxl`、`markdown`、`cryptography`、`tree-sitter`、`tree-sitter-c`；`bcrypt` 版本也不一致（`>=4.1` vs `>=5.0`）
- 影响：证据包 Excel 导出（`openpyxl`）、Markdown→HTML/PDF（`markdown`）、API Key 加密保险库（`cryptography`）、C AST 扫描（`tree-sitter*`）在生产镜像里都是 `ImportError`。SQLite 本地跑测试完全看不出来。
- 修复建议：删掉 `src/requirements.txt`，Dockerfile 改为 `pip install .`（构建期已能拿到 `pyproject.toml`）；确有需要保留时加一条 CI 断言"requirements.txt ⊆ pyproject.dependencies"。

### P1-2 生产镜像不含前端静态产物，但文档承诺有 Web UI 【已核实】

- 位置：`Dockerfile:33-35`（`COPY . .`，而 `frontend/out/` 在 `.gitignore` 中被排除，镜像里没有）、`Dockerfile:52`（`ENTRYPOINT python3 -m yuleosh ui`）、`deploy/Dockerfile.backend:25`（只 `COPY src/ .`）、`docker-compose.yml:6`（"浏览器访问 http://localhost:8080"）
- 影响：`docker compose up -d` 起来后 API 可用、UI 404。用户按 README 操作会认为"部署失败"。
- 修复建议：在 Dockerfile 里增加一个 `node:22` 构建阶段产出 `frontend/out`，再 `COPY --from=frontend /app/out /app/frontend/out`；或者显式在 compose 里挂载宿主机的 `frontend/out` 并在 README 注明"需先 `npm run build`"。

### P1-3 版本号五个来源互相不一致，CI 门禁只查其中两个 【已核实】

| 来源 | 值 |
| --- | --- |
| `pyproject.toml:7` | 4.2.1 |
| `README.md:12`（徽章） | 4.2.1 |
| `src/yuleosh/__init__.py:10`（`__version__`，`/api/health` 直接返回） | **4.2.0** |
| `vscode-extension/package.json:5` | **4.2.0** |
| `Dockerfile:23`（OCI LABEL） | **3.12.1** |
| `CHANGELOG.md`（最新条目） | **4.2.0** |

- 位置：`.github/workflows/ci.yml:139-147` 的 "Version drift gate" 只比对 `pyproject.toml` 与 `README.md` 徽章
- 实测：`GET /api/health` 返回 `{"version": "4.2.0", ...}`，与包元数据 4.2.1 不符
- 修复建议：`__version__` 改为 `importlib.metadata.version("yuleosh")`；版本门禁扩展为"pyproject / `__version__` / 三个 package.json / CHANGELOG 首条"全比对。

### P1-4 三端测试 0 覆盖率：前端 jest、桌面 jest、playwright、VS Code 插件都不在 CI 【已核实】

- 位置：`.github/actions/frontend-build/action.yml:46-52` 只跑 `lint:ratchet` + `build`；全部 workflow 中 **没有任何** `npm test` / `jest` / `playwright` 调用（`grep` 全仓 `.github/` 结果为空）
- 存量测试：`frontend/src/__tests__/*.test.ts(x)` 49 个；`desktop/tests/*.test.js` 7 个；`frontend/e2e/dual-view.spec.ts` 1 个；`vscode-extension/src/*.ts` 1954 行 **0 个测试**
- 附加风险：`frontend/package.json:15` 是 `jest --passWithNoTests`，即使测试文件被误删/改名也不会报错；`vscode-extension` 连 `tsc` 编译都不在 CI 里（`package.json:143`）
- 修复建议：`frontend-build` action 里加一步 `npm test -- --ci`；桌面打包 job 加 `npm test`；插件加 `npm ci && npm run compile`。

### P1-5 CI 把全量 pytest 跑了两遍 【已核实】

- 位置：`.github/workflows/ci.yml:175`（`--no-cov` 全量）与 `:180-183`（带 `--cov --cov-fail-under=60` 再全量）
- 影响：`timeout-minutes: 45`（`:63`）的一半预算花在重复执行上；且两次运行的随机种子不同（`-p randomly`），第一遍绿、第二遍红这种"薛定谔 CI"会真实发生。
- 修复建议：合并成一次 `pytest --cov=src/yuleosh --cov-fail-under=60`，用 `--junitxml` + `tee` 同时满足取证与门禁。

### P1-6 硬编码演示账号在生产每次启动都会写入 【已核实】

- 位置：`src/yuleosh/ui/auth_extended.py:579-580`（`DEMO_EMAIL = "demo@yuleosh.com"` / `DEMO_PASSWORD = "Demo2026!yuleosh"`）、`src/yuleosh/ui/http_app.py:51-61`（只要 `AUTH_ENABLED` 就调用 `ensure_demo_account` / `ensure_view_test_accounts`）
- 实测：`YULEOSH_HOST=0.0.0.0`（鉴权开启）启动时日志出现
  `Seeded demo account demo@yuleosh.com (org=demo)`、`Seeded view-test account decision@yuleosh.com (role=admin, org=1)`
- 影响：任何部署实例都存在一个**已知口令的管理员账号**；且每次重启都会把被改过的口令"修回"默认值（`auth_extended.py:604-606`）。
- 修复建议：种子逻辑加 `YULEOSH_SEED_DEMO=1` 显式开关（默认关），或在 `AUTH_ENABLED` 时只允许在空库首启时创建并强制改密。

### P1-7 包边界靠运行时改 `sys.path` 维持，`Store` 出现同名双实例 【已核实】

- 位置：
  - `src/yuleosh/pipeline/session.py:34-45`：`sys.path.insert` 后 `from store import Store`，`finally` 里又把该路径**全部**移除
  - `src/yuleosh/cli/stats.py:28`、`src/yuleosh/pipeline/stages/spec.py:227`：同样是 `from store import Store`
  - `src/yuleosh/api/__init__.py:22`：`sys.path.insert(0, str(PROJECT_ROOT))`（把**仓库根**塞进搜索路径）
  - 全包共 20+ 处 `sys.path.insert/append`
- 影响：`sys.modules` 里会同时存在 `store` 和 `yuleosh.store` 两个模块对象 → 两套 `Store._instances` 单例、两次 `_migrate()`、两条 SQLite 连接；`mock.patch("yuleosh.store.Store")` 对 `pipeline/session.py` 的 `_store` 无效。`session.py:38-40` 把导入异常吞成 `_store = None`，一旦路径假设失效，**会话持久化会静默停止**。
- 修复建议：三处改为 `from yuleosh.store import Store`；`session.py` 的 store 改为惰性获取（`def _get_store()`），避免导入期副作用；`api/__init__.py:22` 的 `sys.path.insert` 直接删除。

### P1-8 ASPICE RTM 门禁静默跳过，等于没有门禁 【已核实】

- 位置：`.github/workflows/ci.yml:369`（`bash docs/guides/ci-rtm-check.sh 80 project-docs/spec.md tests/`）、`docs/guides/ci-rtm-check.sh:53-64`（找不到 spec 时 `exit 0` 并打印"RTM CHECK SKIPPED"）、`.github/workflows/ci.yml:41`（`detect` 过滤器引用了不存在的 `project-docs/**`）
- 实测：仓库根**没有** `project-docs/` 目录 → 脚本走 fallback → `exit 0`
- 影响：对外宣称的 "ASPICE SWE.4 RTM 门禁" 从未真正执行过；这类"静默降级"在没有 RTM 数据时最危险——它恰好是产品要交付的能力。
- 修复建议：脚本改为"找不到 spec → `exit 1`"，并把 spec 路径指向真实存在的 `specs/` 或 `docs/`；门禁失败要阻断而不是 SKIP。

### P1-9 本地一键体验默认"无认证 + 弱默认密钥 + 全网卡监听" 【已核实】

- 位置：`docker-compose.yml:23-24`（`YULEOSH_AUTH_DISABLED=true`、`YULEOSH_JWT_SECRET=${YULEOSH_JWT_SECRET:-local-dev-secret-change-me}`）、`fe_server.py:22,28`（`host=0.0.0.0` + `no_auth=True` 写死）
- 影响：`docker compose up -d` 后在局域网内任何人都能操作 API（含 P0-2 的 DELETE）；`fe_server.py` 作为"preview helper"默认对全网卡开放且强制关鉴权。
- 修复建议：compose 默认只绑 `127.0.0.1:8080`；`fe_server.py` 的 `no_auth` 改为 `None`（走环回自动判定），默认 host 改 `127.0.0.1`。

### P1-10 Electron `read-file` IPC 可读任意本地文件 【已核实】

- 位置：`desktop/preload.js:155`（`readFile(filePath)`）、`desktop/main.js:784-791`（`fs.readFileSync(filePath)` 无任何路径校验）
- 对照：同文件 `main.js:809` 的 `reveal-artifact` 注释明确写"限制在工作区目录内，防止任意路径访问"——同一个文件里两套标准
- 影响：渲染进程一旦被 XSS（前端加载的是本地静态导出，但会渲染 markdown/LLM 返回内容），可读 `~/.ssh/id_rsa`、`~/.yuleosh/store.db`。
- 修复建议：`read-file` 增加 `path.resolve(p).startsWith(workspaceRoot)` 校验并拒绝符号链接跳出。

### P1-11 死代码：`/api/v1` 的两组分支永远不可达 【已核实】

- 位置：`src/yuleosh/ui/routes/handler_helpers.py:217-243`（6 个 `elif path.startswith("/api/v1/pipeline/...")`）、`:342-357`（`/api/v1/pipeline/trigger`、`yuleasr-notify`）
- 原因：同函数 `:110-112` / `:316-319` 已经把任何 `/api/v1/` 前缀交给 `api_v1_dispatch`，而 `src/yuleosh/ui/api_dispatch.py:30-48` 对该前缀**无条件返回 True**，`return` 之后的分支不可能执行。
- 影响：约 40 行死代码，且误导后续维护者以为这里还有一条"直连 pipeline"的旁路（它其实已被 router 接管，鉴权语义也随之不同）。
- 修复建议：删除这两组分支；保留一条注释指向 `api/router.py`。

---

### P1-12 跑一次测试会改写受版本控制的文档（本次实测误伤，已还原） 【已核实】

- 现象：在干净工作树上跑全量 pytest 后，`git status` 出现 5 个**已跟踪文件**被修改：
  ```
  docs/system-architecture.md | 72 +--------------------------
  docs/system-integration.md  | 72 +--------------------------
  docs/system-requirements.md | 43 +----------------------
  docs/system-validation.md   | 72 +--------------------------
  docs/system-verification.md |105 +--------------------------------
  5 files changed, 14 insertions(+), 350 deletions(-)
  ```
  同时新增 4 个未跟踪文件 `docs/sys-{architecture,integration,requirements,validation}-verification.json`。
- 含义：某条用例会"生成/覆写" `docs/system-*.md`（本次是**删掉 242 行 SYS-REQ 条目**），并把验证结果写进仓库 `docs/`。测试应当只写临时目录。
- 影响：贡献者本地跑完测试后若 `git commit -a`，会把"文档被清空"一起提交；这类事故在 review 里极难发现（diff 看起来像"文档重构"）。
- 处置：本次体检已把 5 个文件 `git checkout` 还原、删掉 4 个未跟踪 json，工作树恢复干净（只剩本报告）。
- 修复建议：`OSH_SYS_ALIGN_STRICT` 相关的生成逻辑在测试中固定指向 `tmp_path`；在 conftest 增加一条 session 级断言——**测试结束后 `git status --porcelain` 必须为空**（CI 里几乎零成本，能一劳永逸挡住所有"测试写仓库"的再犯，包括 P2-7）。

---

## 3. 严重程度 P2（中等：性能、健壮性、可维护性）

### P2-1 每个 HTTP 请求都重建限流存储（含建表 + WAL 切换） 【已核实】

- 位置：`src/yuleosh/ui/http_security.py:169-177`（`RateLimitStore(db_path=...)` 每次请求新建）；`src/yuleosh/api/ratelimit_shared.py:90-119`（`__init__` → `_init_schema()`：`mkdir` + 新连接 + `CREATE TABLE IF NOT EXISTS` + `PRAGMA journal_mode=WAL`）；`:176`（`window_remaining_seconds` 再开一条连接）
- 影响：每个请求 ≥2 次 SQLite 连接 + 1 次 DDL + 1 次 WAL pragma（WAL 切换是写操作，会拿写锁）。这是纯开销，且在 ThreadingHTTPServer 下会被并发放大。
- 修复建议：`RateLimitStore` 做进程内单例（按 db_path 缓存），连接复用；`_init_schema` 只在首次执行。

### P2-2 主存储没有 WAL，写并发可能阻塞 30 秒 【已核实】

- 位置：`src/yuleosh/store.py:108-113`（只设 `busy_timeout=30000`，无 `journal_mode=WAL`）
- 对比：`api/ratelimit_shared.py:103` 是设了 WAL 的——同一仓库两种 SQLite 用法
- 影响：一条长写事务会让所有其它写请求排队到 30s 超时，表现为 UI 卡死/接口超时。
- 修复建议：连接初始化时加 `PRAGMA journal_mode=WAL`（需在迁移期一次性切换），并考虑 `synchronous=NORMAL`。

### P2-3 进程内状态无界增长 【已核实】

- `src/yuleosh/api/pipeline.py:218`（`_RUN_JOBS` 只写不删）、`src/yuleosh/api/preview.py`（`_assessment_store`）、`src/yuleosh/ui/http_security.py:136`（`_rate_limit_buckets` 按 IP 只增不减）
- 影响：长跑实例内存缓慢上涨；进程重启后这些"运行记录"全部消失（与仓库其它地方的持久化语义不一致）。
- 修复建议：加 TTL 清理或落库。

### P2-4 每个请求 spawn 一个裸线程，无并发上限 【已核实】

- 位置：`src/yuleosh/api/pipeline.py:529,821,863`、`src/yuleosh/api/dashboard.py:792,948,995,1073`、`src/yuleosh/api/evidence/workproduct_service.py` 等共 20 处 `threading.Thread(...)`
- 对比：`src/yuleosh/pipeline/orchestrator.py:2079` 的并行组用 `ThreadPoolExecutor(max_workers=len(members))`，是受控的
- 影响：N 个并发 pipeline 触发 → N 个线程 + N 个 subprocess，没有拒绝/排队机制；配合 P2-1/P2-2 会放大 SQLite 争用。

### P2-5 异常吞噬面过大，故障不可观测 【已核实】

- 统计（本仓 `src/yuleosh`）：`except ...: pass` 形态 92 处、`except` 后紧跟 `pass` 共 205 处、`# noqa: BLE001` 304 处
- 丢失上下文的关键位置举例：`src/yuleosh/ui/http_app.py:80-81`（Store 初始化失败只 warning，随后所有 store 相关接口 500）、`src/yuleosh/ui/routes/handler_helpers.py:181-183`（首页路由异常降级为静态页）
- 影响：审计/合规类产品最怕"静默降级"，出问题时无法追溯是"没有数据"还是"读失败了"。
- 修复建议：至少把 `pass` 形态改为 `log.debug/warning(..., exc_info=True)`；对"降级返回空数据"的路径在响应里显式标注 `degraded: true`（仓库已有 `resolve_osh_home` 这类优秀实践，可以推广）。

### P2-6 `OSH_HOME` 有 15 个模块级常量、两套默认值 【已核实】

- 位置：`grep "^OSH_HOME = "` 命中 15 处；默认值分两类：
  - 仓库根：`src/yuleosh/api/__init__.py:23`、`api/artifacts.py:41`、`api/logs.py:41`、`api/dashboard.py:39` 等
  - `os.getcwd()`：`src/yuleosh/cli/main.py:43-46`
  - **`~/.openclaw`**：`src/yuleosh/cli/commands/init.py:9`、`src/yuleosh/cli/commands/template.py:9`（作者本机路径残留）
- 说明：`~/.openclaw` 目前被 `cli/main.py:148` 的 `os.environ.setdefault("OSH_HOME", ...)` 掩盖，直接 import 这两个模块才会暴露 → 属**潜在**缺陷，不是当前用户可见故障。
- 影响：同一进程里 CLI（cwd）与 API（仓库根）对"数据放哪"理解不同；`api/__init__.py:24-60` 的 `resolve_osh_home()` 长注释就是在给这个设计还债。
- 修复建议：抽一个 `yuleosh.paths.osh_home()` 单一入口，其余模块改为函数调用而非导入期常量。

### P2-7 测试污染工作树，且污染对 git 不可见 【已核实】

- 位置：`tests/test_api.py:24`、`tests/test_api_smoke.py:17`、`tests/test_api_supplementary.py:21`、`tests/test_kb_api.py:17`、`tests/test_kg_performance.py:36` 等 **11 个测试模块**在导入期 `os.environ.setdefault("OSH_HOME", <仓库根>)`
- 实测：本次跑全量后仓库根出现 `.osh/logs`，`git status` 仍显示干净（`.gitignore:148` 忽略了 `.osh/`）
- 历史佐证：`tests/conftest.py:196-205` 记录"3611 个残留 session 目录"、"100+ 个 MagicMock 目录"，并为 FD/路径/MagicMock 打了三套补丁
- 修复建议：conftest 里把 `OSH_HOME` 钉到 session 级临时目录并**禁止**测试模块再 `setdefault`（加一个 `pytest_configure` 断言）；把 run 产物目录改为显式参数而非环境变量。

### P2-8 E2E / 端到端用例被 CI 永久排除 【已核实】

- 位置：`.github/workflows/ci.yml:175,180-183` 的 6 个 `--ignore`（`test_e2e.py`、`test_e2e_pipeline.py`、`test_alpha01_full_flow.py`、`test_alpha02_onboarding.py`、`test_onboarding_e2e.py`、`ci/test_e2e_report_pipeline.py`）
- 影响："全流程可用"这个最核心的产品承诺，恰恰没有任何 CI 覆盖。`nightly-compose.yml` 只验证容器起来 + `/api/health` 200，不跑业务流。
- 修复建议：在 nightly 里加一条"mock profile 跑完整 25 门 + 断言 evidence zip 产出"的端到端用例。

### P2-9 CI 与工具配置的注释/事实漂移 【已核实】

| 位置 | 注释说 | 实际 |
| --- | --- | --- |
| `pytest.ini:14` | "fail_under=30" | `pyproject.toml:99` 是 60 |
| `pytest.ini:5-9` | "pytest 9 不自动发现 pytest-randomly，`--randomly` 报 unrecognized" | 实测 pytest 9.1.1 + pytest-randomly 4.0.1，`--randomly-seed=123` **无需** `-p randomly` 即可用（已实测） |
| `src/yuleosh/api/ratelimit_shared.py:34-35` | "不要接进 ui/server.py" | `ui/http_security.py:170` 已经接了 |
| `Makefile:172` | `pytest --cov=cross` | `src/cross` 不存在（C 源码在 `src/yuleosh/cross`），该覆盖率统计为空 |
| `docs/guides/ci-rtm-check.sh:13-15` | 引用 `project-docs/*.md` | 目录不存在（见 P1-8） |

### P2-10 Docker/部署脚本一致性 【已核实】

- `deploy/Dockerfile.backend`：无 `USER`（以 root 运行），而根 `Dockerfile:51` 有 `USER osh`；`:31` `ENV PYTHONPATH=/app/src` 但代码被 `COPY src/ .` 摊平到 `/app`（靠 `python -m` 的 cwd 兜底才没出事）
- `deploy/docker-compose.yml`：只有 `db`/`backend`/`nginx`/`certbot`，**没有前端服务**也没有 `frontend/out` 挂载（与 P1-2 同源）
- 根 `docker-compose.yml` 与 `deploy/docker-compose.yml` 是两套并存的"一键启动"，README 里只提后者

### P2-11 跨端端口/健康检查契约四处漂移 【已核实】

| 端 | 端口 | 健康检查 |
| --- | --- | --- |
| `python -m yuleosh ui` / `yuleosh ui`（`ui/launcher.py:60`） | 8080 | `/api/health` |
| Docker（`Dockerfile:48`、`docker-compose.yml:20`） | 8080 | `/api/health` |
| Electron 后端（`desktop/server-manager.js:21-22`） | **18788** | **`/api/v1/health`** |
| `fe_server.py:23` | **18789** | — |
| 前端 dev 代理（`frontend/next.config.ts:6-8`） | **18788** | — |
| VS Code 插件默认（`vscode-extension/package.json:117-120`） | **8080** | — |

- 影响：装了桌面端（后端在 18788）再用 VS Code 插件（默认连 8080），开箱即用会失败；用户在三个端口之间来回试。
- 修复建议：抽一个 `yuleosh.ports` 常量 + 统一 `GET /api/health`（`/api/v1/health` 作为别名保留），三端都从这里取值。

---

## 4. 严重程度 P3（轻微 / 整洁度）

1. **重复代码块**：`src/yuleosh/api/router.py:143-146` 与 `:148-151` 完全重复（解析 resource/path_tail），直接删后半段。 【已核实】
2. **空操作赋值**：`src/yuleosh/ui/server.py:288,305,320,339,358` 的 `finally` 里 `self._response_status = getattr(self, "_response_status", 200)` 是自赋值，除了掩盖"到底哪个分支设过 500"没有作用。 【已核实】
3. **两套 dashboard 实现**：`src/yuleosh/api/dashboard.py`（1689 行，部分端点仍返回 "⚠️ 演示数据"）与 `api/dashboard_v2.py`（标注"禁止造演示数据"）。两者前端都在用（`frontend/src/lib/api.ts` 同时调 `/api/v1/dashboard/*` 与 `/api/v1/dashboard-v2/*`）。建议把 v1 的演示回退全部下线或显式标 `source: "demo"`。 【已核实】
4. **文档冗余**：根目录堆积 `GAP_ANALYSIS_REPORT.md`(92KB)、`TASK_STATUS`(45KB，无扩展名)、`ci-failure-report-6bbef9a2.md`、`V_MODEL_SUPPORT_REPORT.md`、`dist/methodology-gate.py`、`screenshots/`(5.1MB) 等过程产物；建议移入 `docs/` 归档目录。 【已核实】
5. **VS Code 插件缺 `.vscodeignore`**，`vsce package` 会把 `src/`、`package-lock.json` 一起打进去。 【已核实】
6. **`_handle_login` 未设读体上限**：`src/yuleosh/ui/api_dispatch.py:81-82` 直接 `rfile.read(int(Content-Length))`，而 v1 路径走的是带限流的 `read_body`。 【已核实】
7. **外部二进制依赖无 `skipif`**：33 个测试文件依赖 `cppcheck`（`tests/test_coverage_phase10_review.py` 等），但全仓没有 `skipif(shutil.which("cppcheck"))`；CI 用 apt 装了所以掩盖，贡献者本地必然假红（本次体检即在无 cppcheck 环境复现 1 例）。 【已核实】

---

## 5. 做得好的地方（避免过度负面）

- `src/yuleosh/pipeline/safe_run.py:83-234`：明确解决"captured pipe + 孙进程持有写端 → timeout 失效"的经典死锁，用临时文件 + `start_new_session` + `killpg`；140 处 subprocess 调用里 136 处带 `timeout`，37 处 `safe_subprocess_run`/`run_captured` 调用**全部**带超时。这是全仓质量最高的模块之一。
- 25 道门有契约测试守护（`src/yuleosh/pipeline/gates.py:26-27` 注释指向 `tests/test_step_handlers_init_deep.py`），实测 `len(GATES) == 25`、`G0..G24` 连续无缺口。
- CSP 采用"每响应随机 nonce + 按模板字节决定外部来源"（`src/yuleosh/ui/http_security.py:43-131`），并明确说明 nginx 不再叠加 CSP 的原因——安全设计有据可依。
- 鉴权默认 fail-closed（`src/yuleosh/ui/auth.py:44` 由 `YULEOSH_AUTH_DISABLED` 反推 + `src/yuleosh/ui/server.py:232-238` 的白名单语义 + `api/middleware.py:151-159` 无 handler 上下文时拒绝而非伪造用户），`/api/v1/spec` 实测 401 符合预期。
- `Store` 用 `threading.local()` 做每线程连接（`src/yuleosh/store.py:105-118`），正确匹配 `ThreadingHTTPServer` 模型。
- 已有"诚实性门禁"（`.github/workflows/honesty-gate.yml`）与覆盖率子门禁（`scripts/coverage_subgate.sh`），理念正确。
- Electron 侧 `contextIsolation: true` / `nodeIntegration: false` / 导航与 `window.open` 拦截齐全（`desktop/main.js:384-421`），仅 `read-file` 一处越界。

---

## 6. 技术债优先路线（建议执行顺序）

| 顺序 | 事项 | 对应条目 | 理由 |
| --- | --- | --- | --- |
| 1 | 修 pytest 收尾崩溃 + 合并重复全量运行 + 加"测试不得写工作树"断言 | P0-1、P1-5、P1-12 | 没有可信信号，后续改动全是盲改；且当前"跑测试"本身会破坏仓库 |
| 2 | 鉴权总闸 + desktop/workspaces 补装饰器 + DELETE/PATCH 校验 | P0-2、P0-3 | 安全，且改动局部 |
| 3 | 依赖单一化 + 3.13 可安装 + 镜像含前端 | P0-5、P1-1、P1-2 | 决定"能不能交付给别人用" |
| 4 | PG 后端补齐 27 个方法（先抽象类化暴露缺口） | P0-4 | 生产默认路径，影响面最大 |
| 5 | 三端测试入 CI（jest×2 / playwright / tsc） | P1-4 | 让前端与插件的改动开始有护栏 |
| 6 | 版本号单一来源 + 五处对齐 + 门禁扩展 | P1-3 | 低成本，避免发布事故 |
| 7 | 清理 `sys.path` hack 与 `from store import` | P1-7 | 长期收益最大，但要改 3 处导入 + 回归 |
| 8 | RTM 门禁改为真阻断 | P1-8 | 直接关系到产品宣称的 ASPICE 能力 |
| 9 | 限流单例化 + SQLite WAL + 进程内状态 TTL | P2-1~P2-3 | 性能与稳定性 |
| 10 | 删除死代码、清理过程产物、补 `.vscodeignore` | P1-11、P3 | 低风险整理 |

---

## 7. 本次体检的实测结果（关键校正）

为避免把"环境问题"误报成"仓库缺陷"，实验数据按子集拆分如下（全部 `-p no:randomly`、`--no-cov`、`YULEOSH_JWT_SECRET` 取 conftest 同名默认值）：

| 子集 | 规模 | 结果 | 解读 |
| --- | --- | --- | --- |
| 全量（与 `ci.yml` 同参数） | 全体 | **exit=120**，收尾 `OSError: [Errno 9] Bad file descriptor`，`--junitxml` **未产出** | 复现 P0-1；这是 CI 取证的硬阻塞 |
| A：`test_api*.py` `test_ui_server.py` `test_auth*.py` `test_store*.py` | 577 例 | **577 passed, 0 failed**（18.6s） | API/鉴权/存储层用例质量好，足以支撑改造（这也是我敢确认 P0-4「PG 缺方法」不是测试噪声的前提） |
| B：`test_pipeline*.py` `test_gate*.py` `test_honesty*.py` `test_coverage_phase*.py` | 2870 例 | 2851 passed / 15 failed（6m19s） | 其中 **14 例是我的环境用错 JWT secret 所致**（`test_pipeline_checkpoint_board.py` 用固定 secret 签名），换成 conftest 默认值后 161/1 通过 → **非仓库缺陷**；仅剩 1 例见下 |

**子集 B 唯一真实失败**：`tests/test_coverage_phase10_review.py:786` `test_import_error_falls_back`。
根因是本沙箱**没有 cppcheck**（`which cppcheck` 为空），`run_misra_check` 因外部工具缺失返回 False，而该用例断言 `result is True`。
它揭示一个真实的可维护性问题：**全仓 33 个测试文件依赖 cppcheck，但没有一处 `skipif(shutil.which("cppcheck"))`**，CI 靠 apt 装上了所以看不出，贡献者本地必然踩坑（新增为 P3-7）。

### 由此校正的整体判断

- 用例**数量**与**质量**都不差（2870 例 6 分钟跑完，覆盖门禁 60% 也不难达到）；
- 真正的短板是**信号链路**：跑不全（前端 49 + 桌面 7 + playwright + 插件全缺）、跑不完（收尾崩溃）、跑两遍（CI 重复全量）、跑不出报告（无 junit）。
- 换句话说：这个仓库的问题不是"没人写测试"，而是"测试结果没人能可靠地看到"。这也解释了为什么 `ci-failure-report-6bbef9a2.md` 里 `50 failed / 73 errors` 需要人工抢救成一篇文档——那正是 P0-1 的直接后果。

---

## 8. 未核实 / 属推断的部分（诚实边界）

以下结论我**没有**做端到端实测，只有代码与配置层面的依据，报告中已按最低可信度描述，落地前建议先验证：

| 条目 | 我的依据 | 未做的验证 |
| --- | --- | --- |
| P0-4「PG 模式下这些接口会 500」 | `store_pg.py` 缺少方法（AST 比对）+ 调用点未包 try/except | 未起 PostgreSQL 实例实跑（`pgserver` 在 3.13 装不上，容器也未拉起） |
| P1-2「镜像起来后 UI 404」 | `Dockerfile` 无前端构建阶段 + `.gitignore:192` 排除 `frontend/out` | 未实际 `docker build`（沙箱无 docker daemon 权限） |
| P1-4「前端 jest 全绿/全红」 | 只确认 49 个测试文件存在、CI 未调用 | 未跑 `npm ci && npm test`（node_modules 未安装） |
| P2-1/P2-2 的性能影响量级 | 代码路径 + SQLite 语义推断 | 未做压测（未测 QPS 前后对比） |
| P2-4「N 个并发触发会打满」 | 代码为每请求裸起线程，无池化 | 未做并发压测 |
| 主分支 CI 当前是否仍红 | `ci-failure-report-6bbef9a2.md` 自述「main 自 2026-10-17 起持续红色」 | 无 GitHub Actions 访问权限，无法查看运行记录 |

已实测确认的部分（可复现）：P0-1、P0-2、P0-3、P0-5、P1-3（`/api/health` 返回 4.2.0）、P1-6（种子账号日志）、P1-9、P1-11（不可达分支）、P2-9（`--randomly-seed` 实测）、P3-7（无 cppcheck 时 1 例假红）。

---

## 9. 本次体检的执行记录（可复现）

```bash
# 1) 隔离环境安装：暴露 Python 3.13 下 [dev] extra 不可用
python3 -m venv /tmp/oshvenv
/tmp/oshvenv/bin/pip install -e "/workspace/yuleOSH-jv9j7eyp[dev]"
#   → ERROR: Could not find a version that satisfies the requirement pgserver>=0.1.4

# 2) 绕过 dev extra 后导入与 CLI 冒烟
/tmp/oshvenv/bin/pip install -e /workspace/yuleOSH-jv9j7eyp --no-deps
YULEOSH_JWT_SECRET=x /tmp/oshvenv/bin/python -m yuleosh --help      # OK，42 个子命令
YULEOSH_JWT_SECRET=x /tmp/oshvenv/bin/python -m yuleosh template list  # OK

# 3) 鉴权实测（AUTH_ENABLED=True，无凭证）
YULEOSH_HOST=0.0.0.0 ... python -m yuleosh ui
curl /api/health                       → 200 {"auth_enabled": true, "version": "4.2.0"}
curl /api/v1/spec                      → 401  ← 对照组
curl /api/v1/desktop/projects          → 200  ← P0-2
curl /api/v1/workspaces/by-project/probe → 200（并创建记录）← P0-3
curl -X POST /api/v1/desktop/projects   → 401（说明写路径有校验、DELETE/PATCH 没有）

# 4) 全量 pytest（与 ci.yml 完全一致的忽略列表）
python -m pytest tests/ -q --no-cov --ignore=... 
#   → 收尾 OSError: [Errno 9] Bad file descriptor，无汇总 ← P0-1
```

环境：Python 3.13.5 / pytest 9.1.1 / pytest-randomly 4.0.1；探针数据全部写 `/tmp/ohtest`，仓库工作树 `git status` 保持干净。
