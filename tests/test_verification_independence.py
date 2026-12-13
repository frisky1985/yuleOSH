"""AUD-ASPICE-001 NC-03 回归：验证独立性台账 + 测试上下文隔离。

撤销 ``verification_independence`` 的接线（orchestrator 不再记录、session
不再落盘）后，本文件的用例会失败。
"""

# @tests src/yuleosh/pipeline/verification_independence.py, src/yuleosh/pipeline/session.py

from pathlib import Path
from types import SimpleNamespace

from yuleosh.pipeline.verification_independence import (
    LEVEL_DEGRADED,
    LEVEL_ISOLATED,
    LEVEL_NONE,
    classify,
    channel_for,
    record,
    source_body_leak,
    summarize,
)


class TestChannelMapping:
    def test_unknown_step_is_not_a_verification_step(self):
        assert channel_for("prd") is None
        assert classify("prd") is None

    def test_deterministic_and_toolchain_steps_are_isolated(self):
        for key in ("test-case-gen", "c-unit-test", "c-coverage-gate"):
            assert classify(key, "completed")["level"] == LEVEL_ISOLATED

    def test_external_agent_is_isolated(self):
        assert classify("claude-review", "completed")["level"] == LEVEL_ISOLATED

    def test_same_model_review_is_degraded(self):
        verdict = classify("arch-review", "completed")
        assert verdict["level"] == LEVEL_DEGRADED
        assert "independent review channel absent" in verdict["reason"]

    def test_verify_loop_is_isolated_after_split(self):
        """verify-loop 拆分后只含自测与 Codex 外部验证 → isolated。"""
        verdict = classify("verify-loop", "completed")
        assert verdict["level"] == LEVEL_ISOLATED
        assert verdict["channel"] == "toolchain"
        assert "role_independent" not in verdict

    def test_self_test_review_is_role_independent(self):
        """自测审查已独立成步并归 verifier：通道 degraded，但角色独立。"""
        verdict = classify("self-test-review", "completed")
        assert verdict["level"] == LEVEL_DEGRADED
        assert verdict["reviewer_role"] == "verifier"
        assert verdict["role_independent"] is True

    def test_review_role_independence_recorded(self):
        """评审者角色与生产者角色不同 → role_independent=True。"""
        for key in ("arch-review", "development-review",
                    "internal-code-review", "code-review"):
            verdict = classify(key, "completed")
            assert verdict["role_independent"] is True, key
            assert verdict["reviewer_role"] == "verifier", key

    def test_external_channel_self_review_is_still_flagged(self):
        """claude-review 通道隔离，但 Claude 评审 Claude → 角色自评审。"""
        verdict = classify("claude-review", "completed")
        assert verdict["level"] == LEVEL_ISOLATED
        assert verdict["role_independent"] is False


class TestClassifyOutcomes:
    def test_skipped_step_is_none(self):
        verdict = classify("c-unit-test", "skipped")
        assert verdict["level"] == LEVEL_NONE
        assert verdict["step_status"] == "skipped"

    def test_failed_step_is_none(self):
        assert classify("c-unit-test", "failed")["level"] == LEVEL_NONE

    def test_artifact_marked_skipped_is_none(self):
        artifact = {"skipped": True, "reason": "claude CLI not installed"}
        verdict = classify("claude-review", "completed", artifact)
        assert verdict["level"] == LEVEL_NONE
        assert verdict["reason"] == "claude CLI not installed"

    def test_artifact_status_skipped_is_none(self):
        artifact = {"status": "skipped", "reason": "mock mode"}
        assert classify("codex-verify", "completed", artifact)["level"] == LEVEL_NONE


class TestRecordAndSummarize:
    def test_record_writes_ledger(self, tmp_path):
        session = SimpleNamespace(verification_independence={})
        report = tmp_path / "r.json"
        report.write_text('{"status": "passed"}', encoding="utf-8")

        verdict = record(session, "c-unit-test", "completed", report)
        assert verdict["level"] == LEVEL_ISOLATED
        assert session.verification_independence["c-unit-test"]["level"] == LEVEL_ISOLATED

    def test_record_ignores_non_verification_step(self):
        session = SimpleNamespace(verification_independence={})
        assert record(session, "development", "completed") is None
        assert session.verification_independence == {}

    def test_record_creates_ledger_when_missing(self):
        session = SimpleNamespace()
        record(session, "test-case-gen", "completed")
        assert session.verification_independence["test-case-gen"]["level"] == LEVEL_ISOLATED

    def test_summarize_counts_levels(self):
        session = SimpleNamespace(verification_independence={
            "c-unit-test": {"level": LEVEL_ISOLATED},
            "arch-review": {"level": LEVEL_DEGRADED},
            "claude-review": {"level": LEVEL_NONE},
        })
        summary = summarize(session)
        assert summary["counts"] == {
            LEVEL_ISOLATED: 1, LEVEL_DEGRADED: 1, LEVEL_NONE: 1,
        }
        assert summary["degraded"] == ["arch-review"]
        assert summary["not_verified"] == ["claude-review"]


class TestSourceBodyLeak:
    SRC = """#include <stdio.h>

int led_tick(int state) {
    int next = state ? 0 : 1;
    printf("tick %d\\n", next);
    return next;
}
"""

    def test_clean_artifact_has_no_leak(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "led.c").write_text(self.SRC, encoding="utf-8")
        artifact = tmp_path / "test-cases.json"
        artifact.write_text('{"test_cases": [{"name": "blink 1s"}]}', encoding="utf-8")
        assert source_body_leak(artifact, tmp_path) == []

    def test_copied_body_is_detected(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "led.c").write_text(self.SRC, encoding="utf-8")
        artifact = tmp_path / "test-cases.json"
        artifact.write_text(
            '{"snippet": "{\\n    int next = state ? 0 : 1;\\n'
            '    printf(\\"tick %d\\\\n\\", next);\\n    return next;\\n}"}',
            encoding="utf-8",
        )
        assert source_body_leak(artifact, tmp_path) == ["src/led.c"]

    def test_artifacts_dir_is_not_scanned(self, tmp_path):
        staging = tmp_path / "artifacts" / "generated-code" / "x" / "src"
        staging.mkdir(parents=True)
        (staging / "led.c").write_text(self.SRC, encoding="utf-8")
        artifact = tmp_path / "test-cases.json"
        artifact.write_text(self.SRC, encoding="utf-8")
        assert source_body_leak(artifact, tmp_path) == []


class TestSessionSerialisation:
    def test_session_json_records_independence(self, tmp_path, monkeypatch):
        from yuleosh.pipeline.session import PipelineSession

        monkeypatch.setenv("OSH_SESSIONS_DIR", str(tmp_path / "sessions"))
        spec = tmp_path / "spec.md"
        spec.write_text("# spec\n\n### SR-001\n- The system SHALL blink.\n", encoding="utf-8")
        session = PipelineSession("independence", str(spec))

        record(session, "arch-review", "completed")
        data = session.to_dict()
        assert data["verification_independence"]["arch-review"]["level"] == LEVEL_DEGRADED

        session._save()
        saved = (Path(session.session_dir) / "session.json").read_text(encoding="utf-8")
        assert "verification_independence" in saved


class TestMergedReviewBackfill:
    """36 个「生成 + 确定性门禁」合并步的评审记录回写台账。"""

    def test_all_merged_pairs_have_deterministic_channel(self):
        from yuleosh.pipeline.gates import DETERMINISTIC_GATE_PAIRS

        assert len(DETERMINISTIC_GATE_PAIRS) == 36
        assert len(set(DETERMINISTIC_GATE_PAIRS.values())) == 36
        for generator, review in DETERMINISTIC_GATE_PAIRS.items():
            entry = channel_for(review)
            assert entry is not None, review
            assert entry[0] == "deterministic"
            assert generator in entry[1]

    def test_merged_review_records_isolated_with_evidence(self, tmp_path):
        session = SimpleNamespace(verification_independence={})
        marker = tmp_path / "sup1-review.json"
        marker.write_text('{"status": "completed"}', encoding="utf-8")

        verdict = record(session, "sup1-review", "completed", marker)
        assert verdict["level"] == LEVEL_ISOLATED
        assert verdict["evidence"] == str(marker)
        assert session.verification_independence["sup1-review"]["level"] == LEVEL_ISOLATED

    def test_orchestrator_backfills_review_key(self, tmp_path):
        from yuleosh.pipeline.orchestrator import _record_merged_review_independence

        session = SimpleNamespace(
            verification_independence={}, session_dir=str(tmp_path)
        )
        (tmp_path / "hwe1-review.json").write_text(
            '{"status": "completed"}', encoding="utf-8"
        )

        _record_merged_review_independence(session, "hwe1-requirements", "completed")
        entry = session.verification_independence["hwe1-review"]
        assert entry["level"] == LEVEL_ISOLATED
        assert entry["evidence"].endswith("hwe1-review.json")

    def test_orchestrator_records_failed_merged_review_as_none(self, tmp_path):
        from yuleosh.pipeline.orchestrator import _record_merged_review_independence

        session = SimpleNamespace(
            verification_independence={}, session_dir=str(tmp_path)
        )
        _record_merged_review_independence(
            session, "acq1-preparation", "failed", reason="gate RED"
        )
        entry = session.verification_independence["acq1-review"]
        assert entry["level"] == LEVEL_NONE
        assert entry["reason"] == "gate RED"

    def test_non_merged_step_is_noop(self, tmp_path):
        from yuleosh.pipeline.orchestrator import _record_merged_review_independence

        session = SimpleNamespace(
            verification_independence={}, session_dir=str(tmp_path)
        )
        _record_merged_review_independence(session, "development", "completed")
        assert session.verification_independence == {}
