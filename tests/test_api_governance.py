"""Unit tests for yuleosh.api.governance (Web UI 聚焦治理, 2026-12-03).

Covers offline (no HTTP server):
  - handle_governance routing (runs / runs/<id> + 404s) + require_auth 401
  - runs list: real aggregation (outcome / worst_gate_status / errors_count),
    updated_at desc ordering, stray dirs skipped, corrupt session -> degraded
  - tenant scoping: non-admin sees only own org, legacy (no org) admin-only,
    cross-tenant detail -> 404
  - run detail: persisted gate_verdict served as-is, gates array, four
    contract reports (available/compliance/blocking_count/patched_sections),
    missing/corrupt files degrade gracefully, steps counters, links
  - run_id traversal rejected 400, unknown run 404

Same isolation pattern as test_api_artifacts (tmp_path + OSH_SESSIONS_DIR).
"""

# @tests src/yuleosh/api/governance.py

import json

import pytest

from yuleosh.api import governance as G

# Bypass the auth wrapper like test_api_artifacts does.
_handle = G.handle_governance.__wrapped__

ADMIN = {"user_id": 42, "org_id": 1, "email": "t@example.com", "role": "admin"}
MEMBER = {"user_id": 7, "org_id": 2, "email": "m@example.com", "role": "member"}


def _req(method="GET", path="runs", body=None, query=None, user=None):
    return _handle(method, path, body or {}, query or {}, handler=None,
                   current_user=user or ADMIN)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / ".osh" / "sessions"))
    return tmp_path


def _write(tmp_path, relpath, content):
    p = tmp_path / relpath
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        p.write_text(content, encoding="utf-8")
    else:
        p.write_text(json.dumps(content), encoding="utf-8")
    return p


def _session(tmp_path, run_id, **extra):
    meta = {"name": f"run-{run_id}", "run_id": run_id, "status": "completed",
            "updated_at": "2026-12-02T15:57:43", "created_at": "2026-12-02T15:57:41"}
    meta.update(extra)
    _write(tmp_path, f".osh/sessions/{run_id}/session.json", meta)
    return tmp_path / ".osh" / "sessions" / run_id


def _verdict(outcome="unverified", worst="failed"):
    return {"outcome": outcome, "reason": "gate evidence incomplete",
            "worst_gate_status": worst,
            "blocking_gates": [{"gate": "G2", "status": "failed"}],
            "traceability": {"gate": "TRACE", "status": "failed",
                             "coverage_pct": 20.6}}


def _gate_summary():
    return {"schema": "gate-summary-v1", "worst_gate_status": "failed",
            "gates": [{"gate": "G0", "status": "passed"},
                      {"gate": "G2", "status": "failed"}],
            "not_run_gates": ["G6"], "stale_gates": [], "artifact_index_count": 128}


# ── routing + auth ─────────────────────────────────────────────────────

class TestRouting:
    def test_requires_auth(self):
        payload, status = G.handle_governance("GET", "runs", {}, {}, handler=None)
        assert status == 401 and payload["ok"] is False

    def test_decorated(self):
        assert hasattr(G.handle_governance, "__wrapped__")

    def test_unknown_subpath(self):
        payload, status = _req("GET", "nope")
        assert status == 404 and payload["ok"] is False

    def test_method_not_allowed(self):
        payload, status = _req("POST", "runs")
        assert status == 404

    def test_detail_traversal_rejected(self, _isolate):
        payload, status = _req("GET", "runs/..%2F..")
        assert status in (400, 404)
        payload, status = _req("GET", "runs/a/b")
        assert status == 400

    def test_detail_unknown_run(self, _isolate):
        payload, status = _req("GET", "runs/nonexistent")
        assert status == 404


# ── runs list ──────────────────────────────────────────────────────────

class TestRunsList:
    def test_empty_returns_note(self, _isolate):
        payload, status = _req("GET", "runs")
        assert status == 200
        data = payload["data"]
        assert data["runs"] == [] and data["count"] == 0
        assert data["note"]

    def test_aggregation_fields(self, _isolate):
        d = _session(_isolate, "r1", gate_verdict=_verdict(),
                     errors=["[arch-review] step verdict: RETRY"], mock_mode=True,
                     org_id=1)
        _write(_isolate, ".osh/sessions/r1/gate-summary.json", _gate_summary())
        payload, status = _req("GET", "runs")
        data = payload["data"]
        assert data["count"] == 1
        r = data["runs"][0]
        assert r["run_id"] == "r1"
        assert r["outcome"] == "unverified"
        assert r["worst_gate_status"] == "failed"
        assert r["errors_count"] == 1
        assert r["mock_mode"] is True
        assert r["degraded"] is False
        assert r["project_dir"]

    def test_ordering_updated_desc(self, _isolate):
        _session(_isolate, "old", updated_at="2026-12-01T00:00:00", org_id=1)
        _session(_isolate, "new", updated_at="2026-12-03T00:00:00", org_id=1)
        payload, _ = _req("GET", "runs")
        ids = [r["run_id"] for r in payload["data"]["runs"]]
        assert ids == ["new", "old"]

    def test_stray_dir_skipped(self, _isolate):
        (_isolate / ".osh" / "sessions" / "not-a-run").mkdir(parents=True)
        _session(_isolate, "real", org_id=1)
        payload, _ = _req("GET", "runs")
        ids = [r["run_id"] for r in payload["data"]["runs"]]
        assert ids == ["real"]

    def test_corrupt_session_marked_degraded(self, _isolate):
        _write(_isolate, ".osh/sessions/bad/session.json", "{not json")
        payload, status = _req("GET", "runs")
        assert status == 200
        r = payload["data"]["runs"][0]
        assert r["run_id"] == "bad" and r["degraded"] is True
        assert r["outcome"] is None


# ── tenant scoping ─────────────────────────────────────────────────────

class TestTenancy:
    def test_member_sees_only_own_org(self, _isolate):
        _session(_isolate, "mine", org_id=2)
        _session(_isolate, "other", org_id=3)
        _session(_isolate, "legacy")  # no org_id -> admin only
        payload, _ = _req("GET", "runs", user=MEMBER)
        ids = [r["run_id"] for r in payload["data"]["runs"]]
        assert ids == ["mine"]

    def test_admin_sees_all(self, _isolate):
        _session(_isolate, "mine", org_id=2)
        _session(_isolate, "legacy")
        payload, _ = _req("GET", "runs", user=ADMIN)
        assert payload["data"]["count"] == 2

    def test_cross_tenant_detail_404(self, _isolate):
        _session(_isolate, "other", org_id=3)
        payload, status = _req("GET", "runs/other", user=MEMBER)
        assert status == 404

    def test_legacy_detail_admin_only(self, _isolate):
        _session(_isolate, "legacy")
        _, status_member = _req("GET", "runs/legacy", user=MEMBER)
        _, status_admin = _req("GET", "runs/legacy", user=ADMIN)
        assert status_member == 404 and status_admin == 200


# ── run detail ─────────────────────────────────────────────────────────

class TestRunDetail:
    def _full_run(self, tmp_path):
        d = _session(tmp_path, "r1", gate_verdict=_verdict(),
                     errors=["e1"], org_id=1,
                     steps=[{"step": 1, "status": "completed"},
                            {"step": 2, "status": "completed"},
                            {"step": 3, "status": "pending"}])
        _write(tmp_path, ".osh/sessions/r1/gate-summary.json", _gate_summary())
        _write(tmp_path, ".osh/sessions/r1/prd-contract-report.json", {
            "contract_version": "prd-v1", "compliance": "partial",
            "issues": [{"severity": "blocking", "code": "missing_section"},
                       {"severity": "warning", "code": "short_section"}],
            "patched_sections": ["03"]})
        _write(tmp_path, ".osh/sessions/r1/final-report.md", "# Final\n")
        return d

    def test_verdict_served_as_is(self, _isolate):
        self._full_run(_isolate)
        payload, status = _req("GET", "runs/r1")
        assert status == 200
        data = payload["data"]
        assert data["verdict"]["outcome"] == "unverified"
        assert data["verdict"]["traceability"]["coverage_pct"] == 20.6
        assert data["gates"]["available"] is True
        assert len(data["gates"]["gates"]) == 2
        assert data["gates"]["artifact_index_count"] == 128
        assert data["steps_total"] == 3 and data["steps_completed"] == 2
        assert data["errors"] == ["e1"]

    def test_contract_reports(self, _isolate):
        self._full_run(_isolate)
        payload, _ = _req("GET", "runs/r1")
        contracts = {c["key"]: c for c in payload["data"]["contracts"]}
        assert len(contracts) == 4
        prd = contracts["prd"]
        assert prd["available"] is True
        assert prd["contract_version"] == "prd-v1"
        assert prd["compliance"] == "partial"
        assert prd["issues_count"] == 2 and prd["blocking_count"] == 1
        assert prd["patched_sections"] == ["03"]
        for key in ("architecture", "test-planning", "final-report"):
            assert contracts[key]["available"] is False

    def test_links(self, _isolate):
        self._full_run(_isolate)
        payload, _ = _req("GET", "runs/r1")
        links = payload["data"]["links"]
        assert links["final_report_preview"].endswith("run=r1&file=final-report.md")
        assert links["evidence_pack"].endswith("evidence-pack?run=r1")

    def test_final_report_link_absent_without_file(self, _isolate):
        _session(_isolate, "r2", org_id=1)
        payload, _ = _req("GET", "runs/r2")
        assert payload["data"]["links"]["final_report_preview"] is None

    def test_missing_verdict_not_inferred(self, _isolate):
        _session(_isolate, "r3", org_id=1)
        payload, status = _req("GET", "runs/r3")
        assert status == 200
        data = payload["data"]
        assert data["verdict"] is None
        assert data["outcome"] is None
        assert data["gates"]["available"] is False

    def test_corrupt_gate_summary_degrades(self, _isolate):
        _session(_isolate, "r4", org_id=1)
        _write(_isolate, ".osh/sessions/r4/gate-summary.json", "{broken")
        payload, status = _req("GET", "runs/r4")
        assert status == 200
        data = payload["data"]
        assert data["gates"]["available"] is False
        assert data["gates"]["degraded"] is True
        assert any("gate-summary" in w for w in data["warnings"])
