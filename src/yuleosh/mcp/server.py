# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""yuleOSH MCP server (route B) — thin proxy over the local HTTP API.

Exposes a minimal, trust-oriented tool set to MCP clients (Claude Desktop /
Cursor / other agents) using JSON-RPC 2.0 over stdio.  Zero third-party
dependencies (stdlib only); the heavy lifting stays in the running
``yuleosh ui`` HTTP server.

Tools:
  - ``spec_validate``   → POST /api/v1/spec/validate
  - ``pipeline_run``    → POST /api/v1/pipeline/run
  - ``pipeline_status`` → GET  /api/v1/governance/runs/<run_id>
  - ``gate_verdict``    → GET  /api/v1/governance/runs/<run_id> (verdict + gates)

Resources:
  - ``artifacts://<run_id>/<file>`` → GET /api/v1/artifacts/preview

Design constraints (see docs/architecture review):
  * Read-only verdicts — never lets the client "skip" a gate.
  * Long runs are async: ``pipeline_run`` returns ``run_id`` immediately.
  * Binds to localhost by design; the API layer enforces path containment.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "yuleosh-mcp"
SERVER_VERSION = "0.1.0"

DEFAULT_TIMEOUT = 30


class ApiError(Exception):
    """Raised when the backing HTTP API is unreachable or returns an error."""


# ═══════════════════════════════════════════════════════════════════════
# HTTP plumbing
# ═══════════════════════════════════════════════════════════════════════

def _api_base(base: Optional[str] = None) -> str:
    return (base or os.environ.get("YULEOSH_API_BASE") or "http://127.0.0.1:8080").rstrip("/")


def _api_request(
    method: str,
    path: str,
    *,
    body: Optional[dict] = None,
    query: Optional[dict] = None,
    base: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> Any:
    """Call the yuleOSH HTTP API and return the unwrapped ``data`` payload."""
    url = _api_base(base) + path
    if query:
        url += "?" + urllib.parse.urlencode(
            {k: v for k, v in query.items() if v is not None})

    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    tok = token or os.environ.get("YULEOSH_API_TOKEN")
    if tok:
        headers["Authorization"] = f"Bearer {tok}"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:  # API returned a non-2xx
        detail = e.read().decode("utf-8", "replace")[:500]
        raise ApiError(f"HTTP {e.code} from {path}: {detail}") from e
    except urllib.error.URLError as e:  # API not running / DNS
        raise ApiError(
            f"yuleOSH API unreachable at {_api_base(base)}: {e.reason}. "
            "Start it with `yuleosh ui`."
        ) from e

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ApiError(f"Non-JSON response from {path}: {raw[:200]}") from e

    if isinstance(payload, dict):
        if payload.get("ok") is False:
            raise ApiError(str(payload.get("error") or "API error"))
        return payload.get("data", payload)
    return payload


# ═══════════════════════════════════════════════════════════════════════
# Tool implementations
# ═══════════════════════════════════════════════════════════════════════

def tool_spec_validate(args: dict, base: Optional[str] = None) -> Any:
    path = (args.get("path") or "").strip()
    if not path:
        raise ApiError("'path' is required")
    return _api_request("POST", "/api/v1/spec/validate", body={"path": path}, base=base)


def tool_pipeline_run(args: dict, base: Optional[str] = None) -> Any:
    spec = (args.get("spec") or "").strip()
    if not spec:
        raise ApiError("'spec' is required")
    body: dict[str, Any] = {"spec": spec}
    for key in ("project_dir", "name", "profile"):
        if args.get(key):
            body[key] = args[key]
    if "mock" in args and args.get("mock") is not None:
        body["mock"] = bool(args["mock"])
    if args.get("from_step") is not None:
        try:
            body["from_step"] = int(args["from_step"])
        except (TypeError, ValueError):
            raise ApiError("'from_step' must be an integer")
    return _api_request("POST", "/api/v1/pipeline/run", body=body, base=base)


def _governance_detail(run_id: str, base: Optional[str]) -> dict:
    if not run_id:
        raise ApiError("'run_id' is required")
    data = _api_request(
        "GET", f"/api/v1/governance/runs/{urllib.parse.quote(run_id)}", base=base)
    return data if isinstance(data, dict) else {}


def tool_pipeline_status(args: dict, base: Optional[str] = None) -> Any:
    detail = _governance_detail((args.get("run_id") or "").strip(), base)
    return {
        "run_id": detail.get("run_id"),
        "status": detail.get("status"),
        "outcome": (detail.get("verdict") or {}).get("outcome"),
        "worst_gate_status": (detail.get("verdict") or {}).get("worst_gate_status"),
        "steps_total": detail.get("steps_total"),
        "steps_completed": detail.get("steps_completed"),
        "errors_count": len(detail.get("errors") or []),
        "errors": detail.get("errors") or [],
    }


def tool_gate_verdict(args: dict, base: Optional[str] = None) -> Any:
    detail = _governance_detail((args.get("run_id") or "").strip(), base)
    gates = detail.get("gates") or {}
    verdict = detail.get("verdict") or {}
    return {
        "run_id": detail.get("run_id"),
        "outcome": verdict.get("outcome"),
        "worst_gate_status": verdict.get("worst_gate_status") or gates.get("worst_gate_status"),
        "verdict": verdict,
        "gates": gates.get("gates") or [],
        "not_run_gates": gates.get("not_run_gates") or [],
        "contracts": detail.get("contracts") or [],
        "steps_total": detail.get("steps_total"),
        "steps_completed": detail.get("steps_completed"),
    }


# ═══════════════════════════════════════════════════════════════════════
# Tool registry (name → (handler, description, inputSchema))
# ═══════════════════════════════════════════════════════════════════════

_STR = {"type": "string"}
TOOLS: dict[str, dict] = {
    "spec_validate": {
        "handler": tool_spec_validate,
        "description": "Validate an OpenSpec file (coverage / requirement / scenario counts).",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {**_STR, "description": "Spec path relative to OSH_HOME (or absolute within it)."}},
            "required": ["path"],
        },
    },
    "pipeline_run": {
        "handler": tool_pipeline_run,
        "description": (
            "Start a yuleOSH pipeline run (async). Returns run_id immediately; "
            "poll pipeline_status / gate_verdict with it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "spec": {**_STR, "description": "Spec path (relative to OSH_HOME or absolute within it)."},
                "project_dir": {**_STR, "description": "Project root within OSH_HOME (default: spec's parent's parent)."},
                "name": {**_STR, "description": "Optional run name."},
                "profile": {**_STR, "description": "Optional profile override (e.g. safety)."},
                "mock": {"type": "boolean", "description": "Run in mock mode (no real LLM)."},
                "from_step": {"type": "integer", "description": "Resume from step N (0 = full run)."},
            },
            "required": ["spec"],
        },
    },
    "pipeline_status": {
        "handler": tool_pipeline_status,
        "description": "Get aggregate status of a run (steps completed/total, errors).",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": _STR},
            "required": ["run_id"],
        },
    },
    "gate_verdict": {
        "handler": tool_gate_verdict,
        "description": (
            "Return the persisted deterministic gate verdict for a run: "
            "outcome, worst gate status, per-gate detail, and the four output contracts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": _STR},
            "required": ["run_id"],
        },
    },
}

RESOURCE_TEMPLATE = {
    "uriTemplate": "artifacts://{run_id}/{file}",
    "name": "Run artifact",
    "description": "Read-only preview of one artifact file from a pipeline run.",
    "mimeType": "text/plain",
}


# ═══════════════════════════════════════════════════════════════════════
# MCP request handling (JSON-RPC 2.0)
# ═══════════════════════════════════════════════════════════════════════

def _text_result(payload: Any, *, is_error: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
        "isError": is_error,
    }


def _read_resource(uri: str, base: Optional[str]) -> dict:
    # artifacts://<run_id>/<file>
    if not uri.startswith("artifacts://"):
        raise ApiError(f"Unsupported resource URI: {uri}")
    rest = uri[len("artifacts://"):]
    run_id, _, file = rest.partition("/")
    if not run_id or not file:
        raise ApiError("Resource URI must be artifacts://<run_id>/<file>")
    data = _api_request(
        "GET", "/api/v1/artifacts/preview",
        query={"run": run_id, "file": file}, base=base)
    content = (data or {}).get("content", "") if isinstance(data, dict) else ""
    return {
        "contents": [{
            "uri": uri,
            "mimeType": "text/plain",
            "text": content,
        }]
    }


def handle_request(request: dict, base: Optional[str] = None) -> Optional[dict]:
    """Handle one JSON-RPC request. Returns a response dict, or None for notifications."""
    req_id = request.get("id")
    method = request.get("method", "")
    params = request.get("params") or {}
    is_notification = "id" not in request

    def ok(result: Any) -> Optional[dict]:
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> Optional[dict]:
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok({
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })

    if method in ("notifications/initialized", "initialized"):
        return None

    if method == "ping":
        return ok({})

    if method == "tools/list":
        return ok({"tools": [
            {"name": name, "description": spec["description"], "inputSchema": spec["inputSchema"]}
            for name, spec in TOOLS.items()
        ]})

    if method == "tools/call":
        name = params.get("name")
        spec = TOOLS.get(name)
        if spec is None:
            return err(-32602, f"Unknown tool: {name}")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return err(-32602, "'arguments' must be an object")
        try:
            result = spec["handler"](args, base=base)
        except ApiError as e:
            return ok(_text_result({"error": str(e)}, is_error=True))
        except Exception as e:  # noqa: BLE001 —工具边界兜底
            return ok(_text_result({"error": f"{type(e).__name__}: {e}"}, is_error=True))
        return ok(_text_result(result))

    if method == "resources/list":
        return ok({"resources": []})

    if method == "resources/templates/list":
        return ok({"resourceTemplates": [RESOURCE_TEMPLATE]})

    if method == "resources/read":
        uri = params.get("uri") or ""
        try:
            return ok(_read_resource(uri, base))
        except ApiError as e:
            return err(-32602, str(e))

    return err(-32601, f"Method not found: {method}")


# ═══════════════════════════════════════════════════════════════════════
# stdio transport
# ═══════════════════════════════════════════════════════════════════════

def serve_forever(
    stdin: Any = None,
    stdout: Any = None,
    *,
    base: Optional[str] = None,
) -> None:
    """Read newline-delimited JSON-RPC requests from stdin, write responses to stdout."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "Parse error"}}
        else:
            if isinstance(request, list):  # batch
                responses = [r for r in (handle_request(r, base=base) for r in request) if r is not None]
                if not responses:
                    continue
                stdout.write(json.dumps(responses, ensure_ascii=False) + "\n")
                stdout.flush()
                continue
            response = handle_request(request, base=base)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()


def serve(base: Optional[str] = None) -> None:
    """CLI entry: ``yuleosh mcp serve``."""
    serve_forever(base=base)


if __name__ == "__main__":  # pragma: no cover
    serve()
