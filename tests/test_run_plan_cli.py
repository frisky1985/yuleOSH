"""CLI contract for non-executing RunPlan previews."""

import sys
from unittest.mock import patch

import pytest

from yuleosh.cli import main as cli_main
from yuleosh.cli.commands.misc import cmd_pipeline_run
from yuleosh.pipeline.run_plan import create_pipeline_run_plan


def test_pipeline_parser_accepts_run_plan_and_dry_run_arguments():
    parser = cli_main._build_parser()

    args = parser.parse_args([
        "pipeline", "run", "--dry-run", "--profile", "safety",
        "--only", "G1", "--only", "G2",
        "--skip", "arch-review", "--not-applicable", "G17",
        "--reason", "software-only applicability review",
        "--approved-by", "qa-lead", "--from-step", "2", "spec.md",
    ])

    assert args.dry_run is True
    assert args.profile == "safety"
    assert args.only == ["G1", "G2"]
    assert args.skip == ["arch-review"]
    assert args.not_applicable == ["G17"]
    assert args.reason == "software-only applicability review"
    assert args.approved_by == "qa-lead"
    assert args.from_step == 2


def test_dry_run_command_previews_without_calling_pipeline_executor(
    tmp_path, monkeypatch, capsys
):
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    monkeypatch.setenv("OSH_HOME", str(tmp_path))

    with patch("yuleosh.pipeline.run.run_pipeline") as execute:
        with pytest.raises(SystemExit) as raised:
            cmd_pipeline_run(
                str(spec), dry_run=True, profile="safety", only=["G1"]
            )

    assert raised.value.code == 0
    execute.assert_not_called()
    output = capsys.readouterr().out
    assert "DRY-RUN RunPlan" in output
    assert "profile=safety" in output
    assert "run=6" in output
    assert "RUN" in output
    assert "spec-check" in output
    assert "no steps executed" in output


def test_plan_factory_does_not_construct_session_or_require_llm_key(
    tmp_path, monkeypatch
):
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    with patch("yuleosh.pipeline.session.PipelineSession") as session_type:
        plan = create_pipeline_run_plan(
            str(spec), profile="safety", skip=["G2"], reason="preview scope"
        )

    session_type.assert_not_called()
    assert plan.spec_path == str(spec)
    assert plan.decision_for("architecture").source == "user"
    assert len(plan.decisions) == 104


def test_custom_active_profile_is_accepted_by_plan_factory(tmp_path, monkeypatch):
    import yaml

    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    config_dir = tmp_path / ".yuleosh"
    config_dir.mkdir()
    (config_dir / "ci-config.yaml").write_text(yaml.safe_dump({
        "misra": {
            "active_profile": "focused",
            "profiles": {
                "focused": {"include_steps": ["spec-check", "prd", "prd-review"]},
            },
        },
    }), encoding="utf-8")
    monkeypatch.setenv("OSH_HOME", str(tmp_path))

    plan = create_pipeline_run_plan(str(spec))

    assert plan.profile == "focused"
    assert {"spec-check", "prd", "prd-review"}.issubset(plan.execution_keys)
    assert "architecture" not in plan.execution_keys


def test_invalid_profile_fallback_is_visible_in_preview(tmp_path, monkeypatch):
    import yaml

    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    config_dir = tmp_path / ".yuleosh"
    config_dir.mkdir()
    (config_dir / "ci-config.yaml").write_text(yaml.safe_dump({
        "misra": {"active_profile": "does-not-exist"},
    }), encoding="utf-8")
    monkeypatch.setenv("OSH_HOME", str(tmp_path))

    plan = create_pipeline_run_plan(str(spec))

    assert plan.profile == "safety"
    assert any(
        "does-not-exist" in warning and "falling back to safety" in warning
        for warning in plan.warnings
    )


def test_explicit_profile_override_is_validated_independently(tmp_path, monkeypatch):
    import yaml

    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    config_dir = tmp_path / ".yuleosh"
    config_dir.mkdir()
    (config_dir / "ci-config.yaml").write_text(yaml.safe_dump({
        "misra": {"active_profile": "stale-custom-name"},
    }), encoding="utf-8")
    monkeypatch.setenv("OSH_HOME", str(tmp_path))

    plan = create_pipeline_run_plan(str(spec), profile="ci")

    assert plan.profile == "ci"


def test_cli_dispatch_forwards_plan_arguments(main_module=None):
    argv = [
        "yuleosh", "pipeline", "run", "--dry-run", "--profile", "safety",
        "--only", "G1", "--skip", "prd-review",
        "--reason", "focused preview", "spec.md",
    ]
    with patch.object(sys, "argv", argv):
        with patch("yuleosh.cli.main.cmd_pipeline_run") as command:
            cli_main.main()

    command.assert_called_once_with(
        "spec.md", mock=False, from_step=0, profile="safety",
        only=["G1"], skip=["prd-review"], not_applicable=None,
        reason="focused preview", approved_by=None, dry_run=True,
        strict_audit=False, slices=False,
    )
