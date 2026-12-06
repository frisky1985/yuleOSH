"""ReplayBundle 导出器测试（真实运行回放，禁止 mock）。

# @tests src/yuleosh/pipeline/replay.py

覆盖：
- manifest 永远含 104 步（来自 PIPELINE_STEPS 注册表），index/key/agent/name 对齐
- completed / failed / not-run 状态如实保留（pending → not-run，不得伪造成成功）
- mock_mode=True 的 run 拒绝导出（ReplayValidationError）
- 产物 URL 安全：无 ``..``、无协议前缀、不写出 output_dir（路径逃逸防护）
- validate_replay_bundle 能检出产物被篡改（sha256 校验）
- source_spec 复制且 sha256 正确
- evidence_pack.zip 完整性 + sha256
- timeline_supported 判定（所有终态步骤都有起止时间戳才为 true）
- 非预览扩展名（.bin 等）不进 artifacts
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from yuleosh.pipeline.step_handlers import PIPELINE_STEPS
from yuleosh.pipeline.replay import (
    ReplayValidationError,
    build_replay_manifest,
    export_replay_bundle,
    validate_replay_bundle,
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_session(
    base: Path,
    *,
    run_id: str = "run-abc",
    status: str = "completed",
    mock_mode: bool = False,
    outcome: str | None = "green",
    steps: list[dict] | None = None,
    artifacts: dict | None = None,
    gate_summary: dict | None = None,
    spec_text: str = "# spec\n",
):
    """在 base 下构造一个最小但真实的 session 目录结构。"""
    proj = base / "proj"
    sess = proj / ".osh" / "sessions" / run_id
    sess.mkdir(parents=True)

    spec = proj / "docs" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(spec_text, encoding="utf-8")

    # 默认两步：一步 completed（带产物）、一步 failed
    if steps is None:
        arch = sess / "architecture.md"
        arch.write_text("# arch\nreal content\n", encoding="utf-8")
        steps = [
            {
                "step": 1,
                "name": "sys-requirements",
                "agent": "小明",
                "action": "系统需求获取 (SYS.1)",
                "status": "completed",
                "started_at": "2026-12-07T00:00:01",
                "completed_at": "2026-12-07T00:00:02",
                "output_path": str(spec),
                "errors": [],
            },
            {
                "step": 2,
                "name": "sys-architecture",
                "agent": "Claude",
                "action": "系统架构设计 (SYS.2)",
                "status": "failed",
                "started_at": "2026-12-07T00:00:03",
                "completed_at": "2026-12-07T00:00:04",
                "output_path": str(arch),
                "errors": ["boom"],
            },
        ]
    if artifacts is None:
        artifacts = {}
        for s in steps:
            if s.get("output_path") and Path(s["output_path"]).exists():
                artifacts[s["name"]] = s["output_path"]

    session = {
        "run_id": run_id,
        "name": "demo",
        "status": status,
        "mock_mode": mock_mode,
        "created_at": "2026-12-07T00:00:00",
        "updated_at": "2026-12-07T00:01:00",
        "spec_path": str(spec),
        "gate_verdict": {"outcome": outcome} if outcome else None,
        "steps": steps,
        "artifacts": artifacts,
        "errors": [],
    }
    (sess / "session.json").write_text(json.dumps(session), encoding="utf-8")

    gs = gate_summary or {"schema": "gate-summary-v1", "verdict": outcome or "unverified", "gates": {}}
    (sess / "gate-summary.json").write_text(json.dumps(gs), encoding="utf-8")
    return sess


def test_manifest_has_104_steps_matching_registry(tmp_path):
    """manifest 永远含 104 步，且 index/key/agent/name 与 PIPELINE_STEPS 对齐。"""
    sess = _write_session(tmp_path)
    m = build_replay_manifest(sess, source_commit="deadbeef")

    assert m["schema"] == "yuleosh-demo-replay/1.0"
    assert len(m["steps"]) == len(PIPELINE_STEPS) == 104

    for i, entry in enumerate(PIPELINE_STEPS):
        step = m["steps"][i]
        assert step["index"] == i + 1
        assert step["key"] == entry[0]
        assert step["agent"] == entry[1]
        assert step["name"] == entry[2]


def test_completed_failed_notrun_status_preserved(tmp_path):
    """completed 保留 completed；failed 保留 failed + errors；未跑的注册表步骤标 not-run。"""
    sess = _write_session(tmp_path)
    m = build_replay_manifest(sess)

    by_key = {s["key"]: s for s in m["steps"]}
    assert by_key["sys-requirements"]["status"] == "completed"
    failed = by_key["sys-architecture"]
    assert failed["status"] == "failed"
    assert failed["errors"] == ["boom"]
    # 一个 session 里没出现的注册表步骤 → not-run（不得伪造 completed）
    assert by_key["final-report"]["status"] == "not-run"


def test_mock_run_rejected(tmp_path):
    """mock_mode=True 的 run 禁止导出为真实回放。"""
    sess = _write_session(tmp_path, mock_mode=True)
    with pytest.raises(ReplayValidationError):
        build_replay_manifest(sess)
    with pytest.raises(ReplayValidationError):
        export_replay_bundle(sess, tmp_path / "out")


def test_artifact_urls_safe_no_path_escape(tmp_path):
    """产物 URL 不得含 .. / 协议前缀，且不得写出 output_dir。"""
    sess = _write_session(tmp_path)
    out = tmp_path / "out"
    m = export_replay_bundle(sess, out, source_commit="c0ffee")

    for art in m["artifacts"].values():
        url = art["url"]
        assert ".." not in url, f"unsafe url: {url}"
        assert "://" not in url, f"protocol in url: {url}"
        assert url.startswith("/demo-replay/"), f"bad prefix: {url}"
        # 对应文件必须真实落在 output_dir 内
        rel = url[len("/demo-replay/"):]
        assert (out / rel).is_file(), f"artifact not in output_dir: {url}"

    # output_dir 之外的同级目录不得被创建（无逃逸）
    siblings = [p.name for p in tmp_path.iterdir()]
    assert "out" in siblings
    # 没有任何写到 tmp_path 根的逃逸文件
    for p in tmp_path.iterdir():
        assert p.name in ("proj", "out"), f"escape file created: {p}"


def test_validate_detects_tampered_artifact(tmp_path):
    """导出后篡改产物内容，validate_replay_bundle 必须检出。"""
    sess = _write_session(tmp_path)
    out = tmp_path / "out"
    export_replay_bundle(sess, out)

    result = validate_replay_bundle(out)
    assert result["ok"] is True, result

    # 篡改第一个产物文件
    art = next(iter((out / "artifacts").glob("*")))
    art.write_text("tampered!", encoding="utf-8")

    result2 = validate_replay_bundle(out)
    assert result2["ok"] is False
    assert any("sha256" in e.lower() or "mismatch" in e.lower() or "tamper" in e.lower()
               for e in result2["errors"])


def test_source_spec_copied_with_sha256(tmp_path):
    """source_spec 被复制到 output，manifest 中的 sha256 与文件一致。"""
    spec_text = "# GPIO spec\nrequirement: LEDs blink\n"
    sess = _write_session(tmp_path, spec_text=spec_text)
    out = tmp_path / "out"
    m = export_replay_bundle(sess, out)

    ss = m["source_spec"]
    copied = out / ss["url"][len("/demo-replay/"):]
    assert copied.is_file()
    assert _sha256(copied) == ss["sha256"]
    assert copied.read_text(encoding="utf-8") == spec_text


def test_evidence_pack_zip_integrity(tmp_path):
    """evidence-pack.zip 是合法 zip、含产物、sha256 与 manifest 一致。"""
    sess = _write_session(tmp_path)
    out = tmp_path / "out"
    m = export_replay_bundle(sess, out)

    ep = m["evidence_pack"]
    zip_path = out / ep["url"][len("/demo-replay/"):]
    assert zip_path.is_file()
    assert _sha256(zip_path) == ep["sha256"]

    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        assert bad is None, f"corrupt zip entry: {bad}"
        names = zf.namelist()
        assert any(n.endswith("architecture.md") for n in names)


def test_timeline_supported_true_when_all_terminal_have_timestamps(tmp_path):
    sess = _write_session(tmp_path)  # 两步终态都有起止时间
    m = build_replay_manifest(sess)
    assert m["timeline_supported"] is True


def test_timeline_supported_false_when_terminal_lacks_timestamp(tmp_path):
    arch = tmp_path / "x.md"
    arch.write_text("x")
    steps = [
        {"step": 1, "name": "sys-requirements", "agent": "小明", "action": "a",
         "status": "completed", "started_at": "t1", "completed_at": None,
         "output_path": str(arch), "errors": []},
    ]
    sess = _write_session(tmp_path, steps=steps, artifacts={"sys-requirements": str(arch)})
    m = build_replay_manifest(sess)
    assert m["timeline_supported"] is False


def test_non_preview_extensions_excluded(tmp_path):
    """.bin 等非预览扩展名不进 artifacts（但产物目录也不会复制它）。"""
    sess = _write_session(tmp_path)
    # 注入一个 .bin 产物
    secret = sess / "firmware.bin"
    secret.write_bytes(b"\x00\x01\x02")
    session = json.loads((sess / "session.json").read_text())
    session["artifacts"]["firmware"] = str(secret)
    (sess / "session.json").write_text(json.dumps(session))

    m = build_replay_manifest(sess)
    assert "firmware" not in m["artifacts"]
