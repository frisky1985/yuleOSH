"""Tests for api/pipeline.py — Pipeline endpoints."""

# @tests src/yuleosh/api/pipeline.py

import pytest
from unittest.mock import patch, MagicMock
from yuleosh.api.pipeline import (
    handle_pipeline,
    _run_pipeline,
    _list_pipeline_steps,
    _list_pipelines,
    _retry_pipeline,
)


class TestApiPipeline:
    """Test pipeline API endpoints."""

    @patch("yuleosh.api.pipeline.subprocess.run")
    @patch("yuleosh.api.pipeline.os.environ.get")
    def test_run_pipeline(self, mock_env, mock_subproc):
        """POST /pipeline/run executes pipeline."""
        mock_env.return_value = "/tmp"
        mock_subproc.return_value = MagicMock(returncode=0, stdout="done", stderr="")

        mock_path = MagicMock()
        mock_path.is_absolute.return_value = True
        mock_path.exists.return_value = True
        mock_path.stem = "test-spec"

        with patch("yuleosh.api.pipeline.Path", return_value=mock_path):
            result, code = handle_pipeline("POST", "run", {"spec": "/tmp/test.md"}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
            assert code == 200

    def test_run_pipeline_no_spec(self):
        """POST without spec returns 400."""
        result, code = handle_pipeline("POST", "run", {}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
        assert code == 400

    def test_run_pipeline_missing_project_dir_400(self, tmp_path):
        """D1: non-existent project_dir within OSH_HOME must 400, not silently mkdir + 200.

        Regression for the bug where ``candidate.parent.mkdir(parents=True)`` in
        the lazy-starter-spec path materialized a non-existent project_dir and
        the run returned 200.
        """
        osh_home = tmp_path / "oshome"
        osh_home.mkdir()
        project_dir = osh_home / "newproj"  # intentionally does NOT exist
        with patch("yuleosh.api.OSH_HOME", str(osh_home)):
            result, code = _run_pipeline({"project_dir": str(project_dir), "name": "x"})
        assert code == 400
        # 关键回归点：不得凭空创建不存在的 project_dir
        assert not project_dir.exists()
        assert not (osh_home / "newproj").exists()

    def test_run_pipeline_not_found(self):
        """POST with non-existent spec returns 400."""
        mock_path = MagicMock()
        mock_path.is_absolute.return_value = True
        mock_path.exists.return_value = False
        mock_path.resolve.return_value = mock_path

        with patch("yuleosh.api.pipeline.Path", return_value=mock_path):
            result, code = handle_pipeline("POST", "run", {"spec": "/tmp/nonexistent.md"}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
            assert code == 400

    @patch("yuleosh.api.pipeline.subprocess.run")
    @patch("yuleosh.api.pipeline.os.environ.get")
    def test_run_pipeline_timeout(self, mock_env, mock_subproc):
        """Async submit: pipeline run accepts spec and returns run_id (200).

        NOTE: _run_pipeline is async (starts a daemon thread, returns run_id
        immediately). A subprocess TimeoutExpired is handled inside the background
        job thread, NOT in the synchronous HTTP response — so the contract is
        200 + run_id, not a synchronous 504.
        """
        mock_env.return_value = "/tmp"
        mock_subproc.side_effect = __import__("subprocess").TimeoutExpired("cmd", 300)

        mock_path = MagicMock()
        mock_path.is_absolute.return_value = True
        mock_path.exists.return_value = True
        mock_path.stem = "test"

        with patch("yuleosh.api.pipeline.Path", return_value=mock_path):
            result, code = handle_pipeline("POST", "run", {"spec": "/tmp/test.md"}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
            assert code == 200
            assert "run_id" in result.get("data", {})

    @patch("yuleosh.api.pipeline.subprocess.run")
    @patch("yuleosh.api.pipeline.os.environ.get")
    def test_run_pipeline_exception(self, mock_env, mock_subproc):
        """Async submit: pipeline run accepts spec and returns run_id (200).

        NOTE: _run_pipeline is async (starts a daemon thread, returns run_id
        immediately). An unhandled Exception is handled inside the background job
        thread, NOT in the synchronous HTTP response — so the contract is 200 +
        run_id, not a synchronous 500.
        """
        mock_env.return_value = "/tmp"
        mock_subproc.side_effect = Exception("Something broke")

        mock_path = MagicMock()
        mock_path.is_absolute.return_value = True
        mock_path.exists.return_value = True
        mock_path.stem = "test"

        with patch("yuleosh.api.pipeline.Path", return_value=mock_path):
            result, code = handle_pipeline("POST", "run", {"spec": "/tmp/test.md"}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
            assert code == 200
            assert "run_id" in result.get("data", {})

    def test_get_pipeline_no_post(self):
        """GET on pipeline/run returns 405."""
        result, code = handle_pipeline("GET", "run", {}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
        assert code == 405

    @patch("yuleosh.store.Store")
    @patch("yuleosh.api.OSH_HOME", "/tmp")
    def test_list_pipelines_empty(self, mock_store_cls):
        """GET /pipeline/status empty."""
        mock_store = MagicMock()
        mock_store.list_pipelines.return_value = []
        mock_store_cls.return_value = mock_store

        mock_path = MagicMock()
        mock_path.exists.return_value = False

        with patch("yuleosh.api.pipeline.Path", return_value=mock_path):
            result, code = handle_pipeline("GET", "status", {}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
            assert code == 200

    def test_list_pipeline_steps(self):
        """GET /pipeline/steps returns step list."""
        with patch("yuleosh.pipeline.step_handlers.PIPELINE_STEPS", []):
            result, code = handle_pipeline("GET", "steps", {}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
            assert code == 200
            assert result["data"]["count"] == 0

    def test_list_pipeline_steps_empty(self):
        with patch("yuleosh.pipeline.step_handlers.PIPELINE_STEPS", []):
            result, code = _list_pipeline_steps()
            assert result["data"]["count"] == 0

    def test_list_pipeline_steps_exposes_gate_contract(self):
        """Step metadata and Gate groups must come from the same registry."""
        from yuleosh.pipeline.gates import GATES

        result, code = _list_pipeline_steps()

        assert code == 200
        data = result["data"]
        expected_gates = [
            {
                "gate": gate["gate"],
                "name": gate["name"],
                "step_keys": list(gate["step_keys"]),
                "advisory": gate.get("advisory", False),
                "default_selected": gate["gate"] in {f"G{i}" for i in range(14)},
            }
            for gate in GATES
        ]
        assert data["gates"] == expected_gates
        assert data["gate_count"] == len(GATES)
        steps_by_key = {step["key"]: step for step in data["steps"]}
        for gate in GATES:
            for step_key in gate["step_keys"]:
                step = steps_by_key[step_key]
                assert step["gate"] == gate["gate"]
                assert step["gate_name"] == gate["name"]
                assert step["advisory"] == gate.get("advisory", False)
                assert step["default_selected"] == (
                    gate["gate"] in {f"G{i}" for i in range(14)}
                )

    def test_selected_run_forwards_project_spec(self, tmp_path, monkeypatch):
        """Selected runs on demo projects must use their actual spec, not docs/spec.md."""
        monkeypatch.setenv("OSH_HOME", str(tmp_path))
        spec = tmp_path / "spec.yaml"
        spec.write_text("project: demo", encoding="utf-8")
        with patch("yuleosh.api.pipeline.threading.Thread") as thread_cls:
            result, code = _retry_pipeline({
                "project_dir": str(tmp_path),
                "step_ids": ["spec-check"],
                "spec_path": str(spec),
            })
        try:
            assert code == 200
            assert result["data"]["mode"] == "selected"
            assert thread_cls.call_args.kwargs["args"][-1] == str(spec)
        finally:
            from yuleosh.api.pipeline import _ENGINE_OP_ACTIVE
            _ENGINE_OP_ACTIVE.clear()

    def test_engine_selected_run_uses_explicit_spec(self, tmp_path, monkeypatch):
        """The engine session factory receives the selected project's spec."""
        from yuleosh.api.pipeline import _run_engine_op, _ENGINE_OP_ACTIVE
        from yuleosh.engine.checkpoint import CheckpointEngine

        monkeypatch.setenv("OSH_HOME", str(tmp_path))
        spec = tmp_path / "spec.yaml"
        spec.write_text("project: demo", encoding="utf-8")
        with (
            patch(
                "yuleosh.engine.agent_checkpoint._make_session_factory",
                return_value=MagicMock(),
            ) as factory,
            patch.object(CheckpointEngine, "run", return_value=True),
        ):
            _run_engine_op(
                "agent-pipeline", str(tmp_path), "retry",
                selected=["spec-check"], spec_path=str(spec),
            )
        _ENGINE_OP_ACTIVE.clear()
        factory.assert_called_once_with(str(tmp_path), str(spec), False)

    def test_unknown_resource(self):
        """Unknown resource returns 404."""
        result, code = handle_pipeline("GET", "unknown", {}, {}, current_user={"user_id": 1, "org_id": 1, "email": "t@t.com", "role": "admin"})
        assert code == 404

    @patch("yuleosh.api.pipeline.subprocess.run")
    def test_run_pipeline_direct(self, mock_subproc):
        """Direct call to _run_pipeline."""
        mock_subproc.return_value = MagicMock(returncode=0, stdout="done", stderr="")

        mock_path = MagicMock()
        mock_path.is_absolute.return_value = True
        mock_path.exists.return_value = True
        mock_path.stem = "s"
        mock_path.parent = MagicMock()

        with patch("yuleosh.api.pipeline.Path", return_value=mock_path):
            mock_path.__truediv__.return_value = MagicMock()
            result, code = _run_pipeline({"spec": "/tmp/s.md", "name": "test"})
            assert code == 200
            assert result["data"]["name"] == "test"

    @patch("yuleosh.store.Store")
    @patch("yuleosh.api.OSH_HOME", "/tmp")
    def test_list_pipelines_direct(self, mock_store_cls):
        """Direct call to _list_pipelines."""
        mock_store = MagicMock()
        mock_store.list_pipelines.return_value = []
        mock_store_cls.return_value = mock_store

        mock_path = MagicMock()
        mock_path.exists.return_value = False

        with patch("yuleosh.api.pipeline.Path", return_value=mock_path):
            result, code = _list_pipelines()
            assert code == 200

    def test_pipeline_steps_direct(self):
        with patch("yuleosh.pipeline.step_handlers.PIPELINE_STEPS", [
            ("sc", "小明", "Spec Check", lambda s: None),
        ]):
            result, code = _list_pipeline_steps()
            assert result["data"]["count"] == 1
