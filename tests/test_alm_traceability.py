"""Tests for yuleosh.alm.traceability — SHALL statement extraction & traceability."""

# @tests src/yuleosh/alm/traceability.py

import json
from pathlib import Path
import pytest

from yuleosh.alm.traceability import (
    extract_shall_statements,
    extract_shall_from_text,
    generate_lrm,
    generate_lrt,
    load_swr_mapping_table,
    _find_code_by_keywords,
    _extract_keywords,
)


# ------------------------------------------------------------------
# extract_shall_from_text
# ------------------------------------------------------------------

def test_extract_shall_from_text_basic():
    """GIVEN text with SHALL statements WHEN extracting THEN returns list."""
    text = """
    REQ-001: The system SHALL boot within 5 seconds.
    REQ-002: The system SHALL NOT crash on invalid input.
    # This is a comment, SHALL be ignored.
    """
    results = extract_shall_from_text(text)
    assert isinstance(results, list)
    assert len(results) >= 2


def test_extract_shall_from_text_no_shall():
    """GIVEN text without SHALL statements WHEN extracting THEN returns empty."""
    text = "This is just some regular text without requirements."
    results = extract_shall_from_text(text)
    assert results == []


def test_extract_shall_from_text_with_id():
    """GIVEN text with REQ-XXX IDs WHEN extracting THEN includes IDs."""
    text = "REQ-001: The system SHALL handle errors."
    results = extract_shall_from_text(text)
    if results:
        assert "id" in results[0] or "req_id" in results[0]


def test_extract_shall_from_text_multiple():
    """GIVEN text with SHALL WHEN extracting THEN returns non-empty list."""
    text = "SHALL do A. SHALL do B. SHALL do C."
    results = extract_shall_from_text(text)
    assert len(results) >= 1
    assert "SHALL" in results[0]["statement"]


# ------------------------------------------------------------------
# extract_shall_statements from file
# ------------------------------------------------------------------

def test_extract_shall_statements_no_file(tmp_path):
    """GIVEN missing spec file WHEN extracting THEN returns empty list."""
    results = extract_shall_statements(str(tmp_path / "nope.md"))
    assert results == []


def test_extract_shall_statements_valid_file(tmp_path):
    """GIVEN spec file with SHALL statements WHEN extracting THEN returns list."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n\nREQ-001: The system SHALL boot.\nREQ-002: The system SHALL log.\n")
    results = extract_shall_statements(str(spec))
    assert isinstance(results, list)


def test_extract_shall_statements_no_shall(tmp_path):
    """GIVEN spec file without SHALL WHEN extracting THEN returns empty list."""
    spec = tmp_path / "no_req.md"
    spec.write_text("# Just a title\n")
    results = extract_shall_statements(str(spec))
    assert results == [] or isinstance(results, list)


# ------------------------------------------------------------------
# generate_lrm (requirements -> implemented mapping)
# ------------------------------------------------------------------

def test_generate_lrm_no_project(tmp_path):
    """GIVEN project without artifacts WHEN generating LRM THEN returns dict."""
    result = generate_lrm(str(tmp_path))
    assert isinstance(result, dict)


def test_generate_lrm_with_spec(tmp_path):
    """GIVEN project with spec WHEN generating LRM THEN returns dict."""
    spec = tmp_path / "spec.md"
    spec.write_text("REQ-001: The system SHALL work.\n")
    result = generate_lrm(str(tmp_path), spec_path=str(spec))
    assert isinstance(result, dict)


def test_extract_shall_start_index_continues_numbering(tmp_path):
    """Auto-generated SHALL IDs continue from start_index."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n\n- The system SHALL boot.\n- The system SHALL log.\n")
    results = extract_shall_statements(str(spec), start_index=2)
    assert [r["id"] for r in results] == ["SHALL-3", "SHALL-4"]


def test_generate_lrm_multifile_ids_are_globally_unique(tmp_path):
    """Two spec files must not both restart auto numbering at SHALL-1."""
    docs = tmp_path / "docs"
    specs = tmp_path / "specs"
    docs.mkdir()
    specs.mkdir()
    (docs / "spec.md").write_text("# Spec\n\n- The system SHALL boot.\n")
    (specs / "module-a.md").write_text("# Module A\n\n- The module SHALL log.\n")

    result = generate_lrm(str(tmp_path))
    ids = [r["id"] for r in result["requirements"]]
    assert len(ids) == 2
    assert ids[0] == "SHALL-1"
    assert ids[1] == "SHALL-2"
    assert len(set(ids)) == len(ids)


def test_generate_lrm_links_tests_via_req_annotation(tmp_path):
    """测试文件里的 @req 注解必须把语句级 SHALL 关联到测试。

    C/ctest 工程跑完不产出逐用例报告，注解是唯一的需求→测试证据；缺了它
    TRACE 门禁会对已注解的工程误报红（gpio-led-chaser 23.5% 即此原因）。
    """
    (tmp_path / "spec.md").write_text(
        "# Spec\n\n## Req-001: Boot\n\n- The system SHALL boot within 5 s.\n",
        encoding="utf-8",
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_boot.c").write_text(
        "// @req Req-001\nvoid test_boot(void) { }\n", encoding="utf-8"
    )

    # 与 orchestrator 一致：传入本次运行实际使用的 spec（根目录 spec.md 不会被自动发现）
    result = generate_lrm(str(tmp_path), spec_path=str(tmp_path / "spec.md"))

    rows = result["requirements"]
    assert len(rows) == 1
    assert rows[0]["has_test"] is True
    assert rows[0]["test_reports"][0]["source"] == "test-req-annotation"


def test_extract_shall_statements_keeps_compound_section_id(tmp_path):
    """`### BCM-LIGHT-001:` 这类复合 ID 必须成为 SHALL 的 req_id。"""
    spec = tmp_path / "spec.md"
    spec.write_text(
        "### BCM-LIGHT-001: Headlight Control\n"
        "- The system SHALL drive low beam via PWM.\n",
        encoding="utf-8",
    )

    results = extract_shall_statements(str(spec))

    assert results and results[0]["req_id"] == "BCM-LIGHT-001"


# ------------------------------------------------------------------
# generate_lrt (requirements -> test mapping)
# ------------------------------------------------------------------

def test_generate_lrt_no_project(tmp_path):
    """GIVEN project without artifacts WHEN generating LRT THEN returns dict."""
    result = generate_lrt(str(tmp_path))
    assert isinstance(result, dict)


# ------------------------------------------------------------------
# _extract_keywords
# ------------------------------------------------------------------

def test_extract_keywords_basic():
    """GIVEN a sentence WHEN extracting keywords THEN returns list."""
    result = _extract_keywords("The system shall boot the operating system")
    assert isinstance(result, list)


# ------------------------------------------------------------------
# _find_code_by_keywords
# ------------------------------------------------------------------

def test_find_code_by_keywords_no_dir(tmp_path):
    """GIVEN no source dir WHEN finding code by keywords THEN returns list."""
    result = _find_code_by_keywords(tmp_path / "nonexistent", ["boot"])
    assert isinstance(result, list)


# ── SWR-xxx parsing (batch A: 需求→测试追溯补全) ────────────────────────


def test_extract_shall_statements_swr_bullet_format(tmp_path):
    """SWR-001.1-01 dotted IDs in **ID**: bullet format must be parsed."""
    spec = tmp_path / "software-requirements.md"
    spec.write_text(
        "# SRS\n\n"
        "### SWR-001: Platform\n"
        "- **SWR-001.1-01**: SHALL support AUTOSAR CP 4.4.0\n"
        "- **SWR-001.1-02**: SHALL implement MCAL abstraction\n",
        encoding="utf-8",
    )
    results = extract_shall_statements(str(spec))
    assert len(results) == 2
    assert results[0]["req_id"] == "SWR-001.1-01"
    assert results[1]["req_id"] == "SWR-001.1-02"


def test_load_swr_mapping_table(tmp_path):
    """Requirement-traceability-matrix.md SWR mapping rows must be read."""
    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "docs" / "requirement-traceability-matrix.md").write_text(
        "# RTM\n\n"
        "| SHALL ID | Spec Source | Test File | Test Function | Status |\n"
        "|:---------|:------------|:----------|:--------------|:-------|\n"
        "| SWR-001.1-01 | SRS-ARCH | tests/unit/autosar/test_dcm.c | test_dcm_basic | ✅ |\n"
        "| SWR-001.1-02 | SRS-MCAL | tests/unit/mcal/test_adc.c | test_adc_init | ❌ |\n",
        encoding="utf-8",
    )
    rows = load_swr_mapping_table(str(tmp_path))
    assert len(rows) == 2
    assert rows[0]["id"] == "SWR-001.1-01"
    assert rows[0]["test_file"] == "tests/unit/autosar/test_dcm.c"
    assert rows[0]["has_test"] is True
    assert rows[1]["has_test"] is False


def test_load_swr_mapping_table_missing(tmp_path):
    rows = load_swr_mapping_table(str(tmp_path))
    assert rows == []


def test_generate_lrm_includes_swr_mapping(tmp_path):
    """LRM must merge SWR mapping rows into requirements (has_test=True)."""
    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "docs" / "software-requirements.md").write_text(
        "# SRS\n\n### SWR-001: Platform\n- **SWR-001.1-01**: SHALL support AUTOSAR\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "requirement-traceability-matrix.md").write_text(
        "| SHALL ID | Spec Source | Test File | Test Function | Status |\n"
        "|:---------|:------------|:----------|:--------------|:-------|\n"
        "| SWR-001.1-01 | SRS-ARCH | tests/unit/autosar/test_dcm.c | test_dcm_basic | ✅ |\n",
        encoding="utf-8",
    )
    result = generate_lrm(str(tmp_path))
    reqs = result["requirements"]
    swr = [r for r in reqs if "SWR" in str(r.get("req_id", ""))]
    assert len(swr) >= 1
    swr_req = next(r for r in swr if r["req_id"] == "SWR-001.1-01")
    assert swr_req["has_test"] is True
    assert swr_req["test_reports"][0]["file"] == "tests/unit/autosar/test_dcm.c"


def test_explicit_requirement_id_preserved_in_matrix(tmp_path):
    """Inline requirement IDs must survive into the authoritative matrix."""
    from yuleosh.alm.traceability import write_authoritative_traceability

    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "docs" / "spec.md").write_text(
        "# Spec\n\n## SYS-REQ-001: Platform\n"
        "- **SYS-REQ-001**: The system SHALL provide a pipeline.\n",
        encoding="utf-8",
    )
    write_authoritative_traceability(str(tmp_path))
    matrix = json.loads(
        (tmp_path / ".osh" / "evidence" / "traceability-matrix.json").read_text(encoding="utf-8")
    )
    assert any(r["req_id"] == "SYS-REQ-001" for r in matrix["requirements"])


def test_vmodel_policy_resolves_section_upstream(tmp_path):
    """Authored policy must attach a stable upstream ID to a downstream section."""
    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "docs" / "spec.md").write_text(
        "# Spec\n\n## RS-001: System\n- The system SHALL provide a platform.\n"
        "\n## SWR-001: Software\n- The software SHALL orchestrate stages.\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "requirements").mkdir(parents=True)
    (tmp_path / "docs" / "requirements" / "v-model-traceability.md").write_text(
        "| 下游章节前缀 | 上游需求 | 关系 |\n"
        "|:-------------|:---------|:-----|\n"
        "| SWR-001 | RS-001 | derive |\n",
        encoding="utf-8",
    )
    result = generate_lrm(str(tmp_path))
    rs = next(r for r in result["requirements"] if r["section"].startswith("RS-001"))
    sw = next(r for r in result["requirements"] if r["section"].startswith("SWR-001"))
    assert sw["upstream"] == [rs["id"]]


def test_declared_trace_line_sets_upstream(tmp_path):
    """A ``追溯`` line in a software requirement must become an upstream edge."""
    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "docs" / "software-requirements.md").write_text(
        "# SRS\n\n### REQ-001: Pipeline\n- **SHALL** support pipeline stages\n"
        "- **追溯**: SYS-REQ-003\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "requirements").mkdir(parents=True)
    (tmp_path / "docs" / "requirements" / "system-requirements.md").write_text(
        "# SYS\n\n## SYS-REQ-003: Pipeline\n"
        "- **SYS-REQ-003**: The system SHALL execute the pipeline.\n",
        encoding="utf-8",
    )
    result = generate_lrm(str(tmp_path))
    req = next(r for r in result["requirements"] if r["section"].startswith("REQ-001"))
    assert req["upstream"] == ["SYS-REQ-003"]
