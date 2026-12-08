# MCP 集成设计

把 yuleOSH 暴露为 MCP（Model Context Protocol）服务，让 Claude Desktop / Cursor 等 Agent 客户端通过标准协议驱动 yuleOSH 的校验与门禁能力。

---

## 1. 概述

| 项目 | 内容 |
|:-----|:------|
| 集成方式 | MCP Server（stdio）+ 本地 HTTP API 薄代理 |
| 协议 | JSON-RPC 2.0 over stdio，MCP `protocolVersion` = `2024-11-05` |
| 服务标识 | `yuleosh-mcp` v0.1.0 |
| 认证方式 | 本地 `YULEOSH_AUTH_DISABLED=1`（免登录）；或 `YULEOSH_API_TOKEN` / `Authorization: Bearer` |
| 依赖 | 无第三方依赖（仅标准库），不引入 `mcp` SDK |
| 已有代码 | `src/yuleosh/mcp/server.py` |
| CLI 入口 | `yuleosh mcp serve [--api-base URL]` |

**定位**：yuleOSH 不做"又一个 Agent"，而是 Agent 的**确定性验证层**。MCP 只暴露只读的校验/门禁/追溯能力，不提供任何"跳过门禁"的入口。

---

## 2. 架构图

```
  Agent (Claude Desktop / Cursor / ...)
       │
       │  MCP JSON-RPC over stdio
       ▼
  yuleosh mcp serve            (src/yuleosh/mcp/server.py)
       │
       │  HTTP /api/v1/*（std urllib）
       ▼
  yuleosh ui                   (src/yuleosh/ui/server.py, 默认 127.0.0.1:8080)
       │
       ├── POST /api/v1/spec/validate
       ├── POST /api/v1/pipeline/run
       ├── GET  /api/v1/governance/runs/<run_id>
       └── GET  /api/v1/artifacts/preview
       │
       ▼
  pipeline 编排器 → session 产物（session.json / gate-summary.json / 四份契约报告）
```

MCP server 本身**不跑 pipeline**，它只是把请求转给已经运行的 `yuleosh ui`。长任务（104 步）在 API 侧后台执行，MCP 立即返回 `run_id`。

---

## 3. 前置条件

1. 先启动 HTTP API：

```bash
# 本地免登录（仅限本机开发）
YULEOSH_AUTH_DISABLED=1 OSH_HOME=/path/to/project yuleosh ui
# 默认监听 127.0.0.1:8080
```

2. 确认健康检查：

```bash
curl --noproxy '*' http://127.0.0.1:8080/api/v1/health
```

> 若沙箱/主机配置了 `HTTP_PROXY`，localhost 请求可能被代理拦截。MCP server 走 `urllib`，需确保 `no_proxy` 包含 `127.0.0.1,localhost`。

---

## 4. 快速开始

### 4.1 命令行自测（stdio）

```bash
printf '%s\n%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' \
  | yuleosh mcp serve
```

预期返回初始化信息与 4 个工具定义。

### 4.2 MCP 客户端配置

放入 Claude Desktop 的 `mcp.json`（或 Cursor 的 MCP 配置）：

```json
{
  "mcpServers": {
    "yuleosh": {
      "command": "yuleosh",
      "args": ["mcp", "serve"],
      "env": {
        "YULEOSH_API_BASE": "http://127.0.0.1:8080"
      }
    }
  }
}
```

若 API 开启了鉴权，额外设置：

```json
"env": { "YULEOSH_API_BASE": "http://127.0.0.1:8080", "YULEOSH_API_TOKEN": "<token>" }
```

---

## 5. 工具清单

| 工具 | 参数 | 映射端点 | 说明 |
|:-----|:-----|:---------|:-----|
| `spec_validate` | `path` | `POST /api/v1/spec/validate` | OpenSpec 校验：需求/场景数、覆盖率、错误数 |
| `pipeline_run` | `spec`（必填）、`project_dir`、`name`、`profile`、`mock`、`from_step` | `POST /api/v1/pipeline/run` | 启动一次运行，**异步**返回 `run_id` |
| `pipeline_status` | `run_id` | `GET /api/v1/governance/runs/<run_id>` | 运行状态与步数进度 |
| `gate_verdict` | `run_id` | `GET /api/v1/governance/runs/<run_id>` | 确定性门禁结论 + 逐门禁明细 + 四份契约报告 |

### 5.1 `pipeline_run` 入参

| 字段 | 类型 | 说明 |
|:-----|:-----|:-----|
| `spec` | string | 必填。相对 `OSH_HOME` 或在其内的绝对路径 |
| `project_dir` | string | 项目根，须在 `OSH_HOME` 内；缺省为 spec 父目录的父目录 |
| `name` | string | 运行名称，缺省 `run-<id>` |
| `profile` | string | Profile 覆盖（如 `safety`） |
| `mock` | boolean | `true` 用模拟 LLM，不调用真实模型 |
| `from_step` | integer | 从第 N 步续跑，`0` 为全量 |

返回示例：

```json
{
  "run_id": "3cf319745ddf",
  "spec": "/path/to/project/docs/spec.md",
  "project_dir": "/path/to/project",
  "session_dir": "/path/to/project/.osh/sessions/3cf319745ddf",
  "status": "running",
  "mock": true,
  "from_step": 0
}
```

### 5.2 `gate_verdict` 返回

```json
{
  "run_id": "3cf319745ddf",
  "outcome": "unverified",
  "worst_gate_status": "failed",
  "verdict": { "outcome": "unverified", "worst_gate_status": "failed", "blocking_gates": [] },
  "gates": [ { "gate": "G0", "status": "passed" }, { "gate": "G2", "status": "failed" } ],
  "not_run_gates": ["G6"],
  "contracts": [ { "key": "prd", "contract_version": "prd-v1", "compliance": "legacy", "blocking_count": 0 } ],
  "steps_total": 104,
  "steps_completed": 104
}
```

`outcome` 取值来自落盘的 `gate_verdict`（`GREEN` / `UNVERIFIED` 等），**服务端不重算**，保证 Agent 看到的就是审计证据。

---

## 6. Resources

资源 URI 模板：`artifacts://{run_id}/{file}`，用于只读读取某次运行的产物（经 `/api/v1/artifacts/preview`，上限 100KB）。

- `resources/templates/list` 返回模板定义
- `resources/read` 示例：

```json
{ "jsonrpc": "2.0", "id": 3, "method": "resources/read",
  "params": { "uri": "artifacts://3cf319745ddf/final-report.md" } }
```

---

## 7. 典型工作流

```text
1. spec_validate(path="docs/spec.md")          → 覆盖率/错误数
2. pipeline_run(spec="docs/spec.md", mock=false) → run_id（立即返回）
3. 循环 pipeline_status(run_id)                 → steps_completed == steps_total
4. gate_verdict(run_id)                         → outcome / 门禁明细 / 契约
5. resources/read(artifacts://<run_id>/final-report.md)
```

按 `outcome` 判定：
- `GREEN`：门禁证据完整且通过
- `UNVERIFIED`：存在 skipped / failed / not-run 门禁（如 mock 模式必然如此）
- 其它取值以 `verdict.outcome` 原值为准

---

## 8. 认证与安全

| 场景 | 做法 |
|:-----|:-----|
| 本地开发 | `YULEOSH_AUTH_DISABLED=1 yuleosh ui`，MCP 无需 token |
| 启用鉴权 | `yuleosh ui` 默认鉴权开启；MCP 侧设置 `YULEOSH_API_TOKEN` |
| 监听范围 | 仅 `127.0.0.1`，不对外暴露 |
| 路径约束 | API 层强制 `spec` / `project_dir` / `from_step` 落在 `OSH_HOME` 内，防目录穿越 |
| 只读边界 | 工具集不含任何"跳过/忽略门禁"参数；verdict 原样返回 |

---

## 9. 限制与注意事项

1. **异步运行**：`pipeline_run` 立即返回，须轮询 `pipeline_status`，不要阻塞等待。
2. **落盘竞态**：运行刚结束时 `session.json` 与 `gate-summary.json` 分两次写入，`gate_verdict` 可能短暂为空；`outcome` 为空时再轮询一次即可。
3. **`resume` 语义**：MCP 的 `from_step` 走编排器续跑；HTTP 的 `/api/v1/pipeline/resume` 是另一套 CheckpointEngine 语义，二者不等价。
4. **mock 模式**：占位文本无法通过内容类门禁，`outcome` 通常为 `UNVERIFIED`，仅用于验证编排/契约链路。
5. **无 SDK 依赖**：协议按行分隔 JSON-RPC 2.0 实现；如需 SSE/HTTP 传输或更多 MCP 方法，可后续扩展。

---

## 10. 故障排查

| 现象 | 原因 | 处理 |
|:-----|:-----|:-----|
| `yuleOSH API unreachable` | `yuleosh ui` 未启动或端口不符 | 启动 ui；设置 `YULEOSH_API_BASE` |
| `HTTP 401` | API 开启了鉴权且未带 token | 设置 `YULEOSH_API_TOKEN` |
| `Egress traffic denied` | 代理拦截了 localhost | 设 `no_proxy=127.0.0.1,localhost`，或 `curl --noproxy '*'` |
| `gate_verdict` 返回空 | 运行刚结束的落盘竞态 | 稍后重试 |
| `port already in use` | 端口被占 | 换 `YULEOSH_PORT` |

---

## 11. 相关文件

- `src/yuleosh/mcp/server.py` — MCP server（工具/资源/stdio 传输）
- `src/yuleosh/cli/main.py` — `mcp serve` 子命令注册
- `src/yuleosh/api/pipeline.py` — `pipeline/run` 的 `mock/profile/from_step` 透传
- `src/yuleosh/api/governance.py` — 只读治理聚合（verdict / gates / contracts）
- `src/yuleosh/api/artifacts.py` — 产物预览（resources/read 后端）
- `tests/test_mcp_server.py` — 单测（握手、工具映射、stdio 往返、资源读取）
