#!/usr/bin/env python3

# @tests src/yuleosh/pipeline/review_guard.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""P1 review findings schema 契约 + 需求引用校验单测。"""

from yuleosh.pipeline.review_guard import (
    sanitize_review,
    validate_claim_references,
    validate_findings_schema,
)


def _review(*findings, status="failed"):
    return {
        "status": status,
        "findings": list(findings),
        "finding_breakdown": {"critical": 0, "major": 0, "minor": 0, "info": 0},
    }


class TestFindingsSchema:
    def test_severity_normalized(self):
        r = _review({"severity": "BLOCKER", "message": "x", "file": "a.c",
                     "line": 1, "evidence": "y"})
        validate_findings_schema(r)
        assert r["findings"][0]["severity"] == "critical"
        assert r["schema_stats"]["normalized"] == 1

    def test_critical_without_evidence_downgraded(self):
        r = _review({"severity": "critical", "message": "越界写", "file": "a.c",
                     "line": 3})
        validate_findings_schema(r)
        f = r["findings"][0]
        assert f["severity"] == "minor"
        assert f["schema_invalid"] == "blocker_without_evidence"
        assert r["status"] == "passed"  # 无 critical/major → 重算通过

    def test_critical_with_evidence_kept(self):
        r = _review({"severity": "critical", "message": "越界写", "file": "a.c",
                     "line": 3, "snippet": "buf[10] = 0;"})
        validate_findings_schema(r)
        assert r["findings"][0]["severity"] == "critical"
        assert r["status"] == "failed"

    def test_missing_file_downgraded(self):
        r = _review({"severity": "major", "message": "问题", "line": 3,
                     "evidence": "x"})
        validate_findings_schema(r)
        assert r["findings"][0]["severity"] == "minor"
        assert r["findings"][0]["schema_invalid"] == "missing_file"

    def test_missing_message_becomes_info(self):
        r = _review({"severity": "major", "file": "a.c", "line": 3,
                     "evidence": "x"})
        validate_findings_schema(r)
        assert r["findings"][0]["severity"] == "info"
        assert r["findings"][0]["schema_invalid"] == "missing_message"

    def test_non_dict_dropped(self):
        r = _review("乱码", {"severity": "minor", "message": "ok", "file": "a.c"})
        validate_findings_schema(r)
        assert len(r["findings"]) == 1
        assert r["schema_stats"]["dropped"] == 1

    def test_description_accepted_as_message(self):
        r = _review({"severity": "major", "description": "描述", "file": "a.c",
                     "line": 1, "evidence": "x"})
        validate_findings_schema(r)
        assert r["findings"][0]["severity"] == "major"


class TestClaimReferences:
    def test_unknown_requirement_id_downgraded(self):
        r = _review({"severity": "major", "message": "违反 FR-999 的要求",
                     "file": "a.c", "line": 1, "evidence": "x"})
        validate_claim_references(r, "# Spec\nFR-001 SHALL do X\n")
        f = r["findings"][0]
        assert f["unsupported_claim_ids"] == ["FR-999"]
        assert f["severity"] == "minor"
        assert r["claim_check"]["unsupported_findings"] == 1

    def test_known_requirement_id_kept(self):
        r = _review({"severity": "major", "message": "违反 FR-001",
                     "file": "a.c", "line": 1, "evidence": "x"})
        validate_claim_references(r, "# Spec\nFR-001 SHALL do X\n")
        assert r["findings"][0]["severity"] == "major"
        assert r["claim_check"]["unsupported_findings"] == 0

    def test_no_upstream_text_skips(self):
        r = _review({"severity": "major", "message": "FR-999"})
        validate_claim_references(r, "")
        assert r["findings"][0]["severity"] == "major"
        assert "claim_check" not in r


class TestSanitizeReview:
    def test_pipeline_combines_all_checks(self):
        source = [{"path": "a.c", "lines": 2, "content": "int main(void)\n{\n"}]
        r = _review(
            {"severity": "critical", "message": "违反 FR-999", "file": "a.c",
             "line": 1, "snippet": "int main(void)"},
            {"severity": "critical", "message": "违反 FR-999", "file": "a.c",
             "line": 1, "snippet": "int main(void)"},  # 重复
            {"severity": "critical", "message": "编造位置", "file": "ghost.c",
             "line": 9, "snippet": "x"},
        )
        sanitize_review(r, source, upstream_text="# Spec\nFR-001 SHALL\n")
        # 去重后 2 条；一条幻觉、一条引用不存在需求 → 均降级
        assert len(r["findings"]) == 2
        assert r["status"] == "passed"
        assert r["dedupe_stats"]["removed"] == 1
        assert r["hallucination_stats"]["hallucinated_findings"] == 1
        assert r["claim_check"]["unsupported_findings"] == 1
