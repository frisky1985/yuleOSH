# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Tests for the yuleOSH MCP server (route B — proxy over local HTTP API).

Covers:
  - JSON-RPC handshake (initialize / ping / notifications)
  - tools/list schema surface
  - tools/call dispatch + argument mapping for all four tools
  - gate_verdict extraction from governance detail
  - resources/read artifact URI parsing
  - stdio serve_forever round-trip
  - API error surfacing as tool isError
  - _api_request envelope unwrap / error handling
"""

import json
import io

import pytest

from yuleosh.mcp import server


# ── helpers ──────────────────────────────────────────────────────────

def _rpc(method, params=None, req_id=1):
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}


# ── handshake ────────────────────────────────────────────────────────

def test_initialize_returns_protocol_and_capabilities():
    resp = server.handle_request(_rpc("initialize"))
    assert resp["result"]["protocolVersion"] == server.PROTOCOL_VERSION
    assert "tools" in resp["result"]["capabilities"]
    assert resp["result"]["serverInfo"]["name"] == server.SERVER_NAME


def test_ping():
    resp = server.handle_request(_rpc("ping"))
    assert resp["result"] == {}


def test_initialized_notification_returns_none():
    assert server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_unknown_method_returns_error():
    resp = server.handle_request(_rpc("no/such/method"))
    assert resp["error"]["code"] == -32601


# ── tools/list ───────────────────────────────────────────────────────

def test_tools_list_exposes_minimal_set():
    resp = server.handle_request(_rpc("tools/list"))
    names = {t["name"] for t in resp["result"]["tools"]}
    assert names == {"spec_validate", "pipeline_run", "pipeline_status", "gate_verdict"}
    for t in resp["result"]["tools"]:
        assert t["inputSchema"]["type"] == "object"


# ── tools/call dispatch ──────────────────────────────────────────────

def test_spec_validate_calls_api(monkeypatch):
    captured = {}

    def fake(method, path, **kw):
        captured.update(method=method, path=path, body=kw.get("body"))
        return {"coverage": {"score": 100.0}, "error_count": 0}

    monkeypatch.setattr(server, "_api_request", fake)
    resp = server.handle_request(_rpc("tools/call", {
        "name": "spec_validate", "arguments": {"path": "docs/spec.md"}}))
    assert resp["result"]["isError"] is False
    assert captured["method"] == "POST"
    assert captured["path"] == "/api/v1/spec/validate"
    assert captured["body"] == {"path": "docs/spec.md"}


def test_spec_validate_requires_path():
    resp = server.handle_request(_rpc("tools/call", {
        "name": "spec_validate", "arguments": {}}))
    assert resp["result"]["isError"] is True
    assert "path" in resp["result"]["content"][0]["text"]


def test_pipeline_run_passes_mock_profile_from_step(monkeypatch):
    captured = {}

    def fake(method, path, **kw):
        captured.update(method=method, path=path, body=kw.get("body"))
        return {"run_id": "abc123", "status": "running"}

    monkeypatch.setattr(server, "_api_request", fake)
    resp = server.handle_request(_rpc("tools/call", {
        "name": "pipeline_run",
        "arguments": {
            "spec": "docs/spec.md", "project_dir": "proj",
            "mock": True, "profile": "safety", "from_step": 9,
        },
    }))
    assert resp["result"]["isError"] is False
    assert captured["path"] == "/api/v1/pipeline/run"
    body = captured["body"]
    assert body["spec"] == "docs/spec.md"
    assert body["project_dir"] == "proj"
    assert body["mock"] is True
    assert body["profile"] == "safety"
    assert body["from_step"] == 9


def test_pipeline_run_rejects_bad_from_step(monkeypatch):
    monkeypatch.setattr(server, "_api_request", lambda *a, **k: {})
    resp = server.handle_request(_rpc("tools/call", {
        "name": "pipeline_run",
        "arguments": {"spec": "docs/spec.md", "from_step": "abc"},
    }))
    assert resp["result"]["isError"] is True


def test_pipeline_status_extracts_fields(monkeypatch):
    detail = {
        "run_id": "run1", "status": "completed",
        "verdict": {"outcome": "GREEN", "worst_gate_status": "passed"},
        "steps_total": 104, "steps_completed": 104, "errors": [],
    }
    monkeypatch.setattr(server, "_api_request", lambda *a, **k: detail)
    resp = server.handle_request(_rpc("tools/call", {
        "name": "pipeline_status", "arguments": {"run_id": "run1"}}))
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["outcome"] == "GREEN"
    assert payload["steps_completed"] == 104
    assert payload["errors_count"] == 0


def test_gate_verdict_extracts_gates_and_contracts(monkeypatch):
    detail = {
        "run_id": "run1",
        "verdict": {"outcome": "UNVERIFIED", "worst_gate_status": "failed"},
        "gates": {"gates": [{"gate": "G2", "status": "failed"}],
                  "worst_gate_status": "failed", "not_run_gates": ["G6"]},
        "contracts": [{"key": "prd", "compliance": "legacy"}],
        "steps_total": 104, "steps_completed": 104,
    }
    monkeypatch.setattr(server, "_api_request", lambda *a, **k: detail)
    resp = server.handle_request(_rpc("tools/call", {
        "name": "gate_verdict", "arguments": {"run_id": "run1"}}))
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["outcome"] == "UNVERIFIED"
    assert payload["worst_gate_status"] == "failed"
    assert payload["gates"][0]["gate"] == "G2"
    assert payload["contracts"][0]["key"] == "prd"


def test_unknown_tool_returns_jsonrpc_error():
    resp = server.handle_request(_rpc("tools/call", {"name": "nope", "arguments": {}}))
    assert resp["error"]["code"] == -32602


def test_api_error_surfaces_as_tool_iserror(monkeypatch):
    def boom(*a, **k):
        raise server.ApiError("API unreachable")

    monkeypatch.setattr(server, "_api_request", boom)
    resp = server.handle_request(_rpc("tools/call", {
        "name": "pipeline_status", "arguments": {"run_id": "x"}}))
    assert resp["result"]["isError"] is True
    assert "unreachable" in resp["result"]["content"][0]["text"]


# ── resources ────────────────────────────────────────────────────────

def test_resources_templates_list():
    resp = server.handle_request(_rpc("resources/templates/list"))
    tmpl = resp["result"]["resourceTemplates"][0]
    assert tmpl["uriTemplate"] == "artifacts://{run_id}/{file}"


def test_resources_read_artifacts_uri(monkeypatch):
    captured = {}

    def fake(method, path, **kw):
        captured.update(method=method, path=path, query=kw.get("query"))
        return {"content": "# Final Report\nok", "truncated": False}

    monkeypatch.setattr(server, "_api_request", fake)
    resp = server.handle_request(_rpc("resources/read", {
        "uri": "artifacts://run1/final-report.md"}))
    contents = resp["result"]["contents"]
    assert contents[0]["uri"] == "artifacts://run1/final-report.md"
    assert "Final Report" in contents[0]["text"]
    assert captured["path"] == "/api/v1/artifacts/preview"
    assert captured["query"] == {"run": "run1", "file": "final-report.md"}


def test_resources_read_rejects_bad_uri():
    resp = server.handle_request(_rpc("resources/read", {"uri": "http://evil/x"}))
    assert resp["error"]["code"] == -32602


# ── stdio round-trip ─────────────────────────────────────────────────

def test_serve_forever_round_trip(monkeypatch):
    monkeypatch.setattr(server, "_api_request", lambda *a, **k: {"ok": 1})
    lines = [
        json.dumps(_rpc("initialize", req_id=1)),
        json.dumps(_rpc("tools/list", req_id=2)),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
    ]
    stdin = io.StringIO("\n".join(lines) + "\n")
    stdout = io.StringIO()
    server.serve_forever(stdin=stdin, stdout=stdout, base="http://127.0.0.1:9999")
    out = [json.loads(l) for l in stdout.getvalue().strip().splitlines()]
    # notification produces no output → exactly two responses
    assert len(out) == 2
    assert out[0]["id"] == 1
    assert {t["name"] for t in out[1]["result"]["tools"]} >= {"gate_verdict"}


def test_serve_forever_parse_error():
    stdin = io.StringIO("not json\n")
    stdout = io.StringIO()
    server.serve_forever(stdin=stdin, stdout=stdout)
    out = json.loads(stdout.getvalue().strip())
    assert out["error"]["code"] == -32700


# ── _api_request envelope ────────────────────────────────────────────

class _FakeResp:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_api_request_unwraps_data(monkeypatch):
    monkeypatch.setattr(server.urllib.request, "urlopen",
                        lambda req, timeout=30: _FakeResp({"ok": True, "data": {"x": 1}}))
    assert server._api_request("GET", "/api/v1/health") == {"x": 1}


def test_api_request_raises_on_ok_false(monkeypatch):
    monkeypatch.setattr(server.urllib.request, "urlopen",
                        lambda req, timeout=30: _FakeResp({"ok": False, "error": "boom"}))
    with pytest.raises(server.ApiError):
        server._api_request("GET", "/api/v1/x")
