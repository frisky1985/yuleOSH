"""ci-config.yaml 的 llm 块（LLM 溯源策略）解析测试。"""

# @tests src/yuleosh/ci/config.py

import pytest

from yuleosh.ci.config import CiConfig, load_ci_config
from yuleosh.pipeline import llm_provenance as prov


def _write_config(project, body: str):
    cfg_dir = project / ".yuleosh"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "ci-config.yaml").write_text(body, encoding="utf-8")


def test_default_llm_policy_is_record(tmp_path):
    cfg = load_ci_config(str(tmp_path))
    assert isinstance(cfg, CiConfig)
    assert cfg.llm.strict_audit is False
    assert cfg.llm.temperature is None
    assert cfg.llm.seed is None


def test_llm_block_parsed(tmp_path):
    _write_config(tmp_path, """
llm:
  strict_audit: true
  temperature: 0
  top_p: 1.0
  seed: 7
  max_tokens: 2048
""")
    cfg = load_ci_config(str(tmp_path))
    assert cfg.llm.strict_audit is True
    assert cfg.llm.temperature == 0.0
    assert cfg.llm.top_p == 1.0
    assert cfg.llm.seed == 7
    assert cfg.llm.max_tokens == 2048


def test_root_level_ci_config_supported(tmp_path):
    (tmp_path / "ci-config.yaml").write_text(
        "llm:\n  strict_audit: true\n", encoding="utf-8"
    )
    assert load_ci_config(str(tmp_path)).llm.strict_audit is True


def test_resolve_policy_reads_ci_config(tmp_path, monkeypatch):
    monkeypatch.delenv(prov.STRICT_AUDIT_ENV, raising=False)
    _write_config(tmp_path, "llm:\n  strict_audit: true\n  seed: 42\n")
    policy = prov.resolve_policy(None, project_dir=str(tmp_path))
    assert policy["mode"] == prov.POLICY_STRICT
    assert policy["source"] == "ci-config"
    assert policy["params"]["seed"] == 42


def test_resolve_policy_default_record_without_config(tmp_path, monkeypatch):
    monkeypatch.delenv(prov.STRICT_AUDIT_ENV, raising=False)
    policy = prov.resolve_policy(None, project_dir=str(tmp_path))
    assert policy["mode"] == prov.POLICY_RECORD


def test_invalid_llm_values_fail_closed(tmp_path):
    _write_config(tmp_path, "llm:\n  max_tokens: not-a-number\n")
    with pytest.raises(ValueError):
        load_ci_config(str(tmp_path))
