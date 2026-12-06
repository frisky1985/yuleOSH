#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""pipeline/replay.py — 把一次真实 pipeline run 的 session 导出为静态回放包。

回放包供前端 ``/demo`` 页做"真实运行回放"：manifest 描述 run / 104 步状态 /
门禁 / 产物索引，产物文件与证据 ZIP 一并复制到静态目录，部署后无需后端即可
回放。**禁止 mock run 导出**（mock_mode=True 时抛 ReplayValidationError）。

数据契约（schema ``yuleosh-demo-replay/1.0``）见项目方案文档；本模块是唯一
写入方，前端 ``frontend/src/lib/demo-replay.ts`` 是唯一读取方，两边必须同步。
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from yuleosh.pipeline.step_handlers import PIPELINE_STEPS

REPLAY_SCHEMA = "yuleosh-demo-replay/1.0"
STATIC_PREFIX = "/demo-replay"

# 只复制可在浏览器安全预览的文本类产物；二进制 / 可执行等不进回放包。
ALLOWED_PREVIEW_EXTS = frozenset({
    ".md", ".json", ".txt", ".log", ".yaml", ".yml",
    ".csv", ".xml", ".html", ".c", ".h",
})

# 终态：这些步骤状态才算"跑过"，参与 timeline 判定与证据展示。
_TERMINAL_STATUSES = frozenset({"completed", "failed", "skipped"})
# session 里的 pending / running 等在回放中统一视为 not-run（不得伪造成成功）。
_NON_TERMINAL_TO_NOT_RUN = frozenset({"pending", "running", ""})


class ReplayValidationError(Exception):
    """回放导出校验失败（mock run、路径逃逸、篡改等）。"""


# ──────────────────────────────────────────────────────────────────────
# 小工具
# ──────────────────────────────────────────────────────────────────────

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_filename(name: str) -> str:
    """把任意名称清洗成安全的单段文件名：无路径分隔符、无 ``..``、无协议。

    清洗后为空或只剩点时，退化为名称的 sha256 前 12 位，保证可写且不冲突。
    """
    cleaned = re.sub(r"[\\/]+", "_", name)          # 去路径分隔符
    cleaned = cleaned.replace("..", "_")             # 去父级引用
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", cleaned)
    cleaned = cleaned.strip("._")
    if not cleaned:
        cleaned = hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
    return cleaned


def _is_safe_url(url: str) -> bool:
    return (
        isinstance(url, str)
        and url.startswith(f"{STATIC_PREFIX}/")
        and ".." not in url
        and "://" not in url
    )


def _ensure_within(child: Path, parent: Path) -> Path:
    """确认 child 解析后位于 parent 内，否则抛 ReplayValidationError（防逃逸）。"""
    child_resolved = child.resolve()
    parent_resolved = parent.resolve()
    try:
        child_resolved.relative_to(parent_resolved)
    except ValueError as e:
        raise ReplayValidationError(
            f"路径逃逸：{child} 不在输出目录 {parent} 内"
        ) from e
    return child_resolved


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ──────────────────────────────────────────────────────────────────────
# manifest 构建（不写盘，只计算元数据）
# ──────────────────────────────────────────────────────────────────────

def build_replay_manifest(
    session_dir: str | Path,
    *,
    source_commit: str | None = None,
    project: str | None = None,
) -> dict[str, Any]:
    """从 session 目录构建回放 manifest（只读，不复制文件）。

    Raises:
        ReplayValidationError: session 是 mock run，或关键文件缺失/格式非法。
    """
    sess = Path(session_dir)
    session_path = sess / "session.json"
    if not session_path.is_file():
        raise ReplayValidationError(f"session.json 不存在: {session_path}")
    session = _load_json(session_path)

    # 硬约束：禁止把 mock run 包装成"真实回放"。
    if session.get("mock_mode") is True:
        raise ReplayValidationError(
            "拒绝导出 mock run（mock_mode=True）：回放必须来自真实 LLM 运行"
        )

    run_id = session.get("run_id") or sess.name
    spec_path = Path(session.get("spec_path", ""))
    project_name = project or (spec_path.parent.parent.name if spec_path.parent.name == "docs" else sess.name)

    gate_verdict = session.get("gate_verdict") or {}
    outcome = gate_verdict.get("outcome")

    # 门禁汇总（原始 gate-summary.json，前端原样展示）
    gates: dict[str, Any] = {}
    gs_path = sess / "gate-summary.json"
    if gs_path.is_file():
        try:
            gates = _load_json(gs_path)
        except (OSError, json.JSONDecodeError):
            gates = {}

    # 104 步：以 PIPELINE_STEPS 注册表为骨架（保证永远 104 步），用 session
    # 的真实状态覆盖；session 没有的步骤标 not-run。
    session_steps = session.get("steps") or []
    by_num: dict[int, dict] = {}
    by_key: dict[str, dict] = {}
    for s in session_steps:
        if not isinstance(s, dict):
            continue
        if isinstance(s.get("step"), int):
            by_num[s["step"]] = s
        if s.get("name"):
            by_key[s["name"]] = s

    steps_out: list[dict[str, Any]] = []
    terminal_with_ts = 0
    terminal_total = 0
    for i, entry in enumerate(PIPELINE_STEPS):
        key, agent, action = entry[0], entry[1], entry[2]
        step_num = i + 1
        src = by_num.get(step_num) or by_key.get(key) or {}
        raw_status = src.get("status") or "not-run"
        status = raw_status if raw_status in _TERMINAL_STATUSES else "not-run"

        started = src.get("started_at") if isinstance(src.get("started_at"), str) else None
        completed = src.get("completed_at") if isinstance(src.get("completed_at"), str) else None

        if status in _TERMINAL_STATUSES:
            terminal_total += 1
            if started and completed:
                terminal_with_ts += 1

        steps_out.append({
            "index": step_num,
            "key": key,
            "agent": agent,
            "name": action,
            "status": status,
            "started_at": started,
            "completed_at": completed,
            "errors": list(src.get("errors") or []),
            "artifact_ids": [],  # 稍后由 _attach_artifact_ids 填充
        })

    # 产物元数据：session.artifacts 中存在且扩展名可预览的文件
    artifacts: dict[str, dict[str, Any]] = {}
    src_artifacts = session.get("artifacts") or {}
    path_to_keys: dict[str, list[str]] = {}
    for art_key, art_path in src_artifacts.items():
        if not isinstance(art_path, str):
            continue
        p = Path(art_path)
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext not in ALLOWED_PREVIEW_EXTS:
            continue
        fname = _safe_filename(str(art_key)) + ext
        url = f"{STATIC_PREFIX}/artifacts/{fname}"
        if not _is_safe_url(url):
            continue
        try:
            size = p.stat().st_size
            sha = _sha256_file(p)
        except OSError:
            continue
        artifacts[art_key] = {
            "url": url,
            "size": size,
            "sha256": sha,
            "source_path": art_path,
        }
        path_to_keys.setdefault(str(p.resolve()), []).append(art_key)

    # 步骤 → 产物关联：按 output_path 反查
    for st in steps_out:
        src = by_num.get(st["index"]) or by_key.get(st["key"]) or {}
        out_path = src.get("output_path")
        if out_path:
            try:
                resolved = str(Path(out_path).resolve())
                st["artifact_ids"] = path_to_keys.get(resolved, [])
            except OSError:
                st["artifact_ids"] = []

    # source spec
    source_spec: dict[str, Any] = {"url": None, "sha256": None}
    spec_sha256: str | None = None
    if spec_path.is_file():
        ext = spec_path.suffix.lower() or ".md"
        source_spec = {
            "url": f"{STATIC_PREFIX}/source-spec{ext}",
            "sha256": _sha256_file(spec_path),
        }
        spec_sha256 = source_spec["sha256"]

    timeline_supported = terminal_total > 0 and terminal_with_ts == terminal_total

    return {
        "schema": REPLAY_SCHEMA,
        "run": {
            "id": run_id,
            "project": project_name,
            "status": session.get("status"),
            "outcome": outcome,
            "created_at": session.get("created_at"),
            "updated_at": session.get("updated_at"),
            "source_commit": source_commit,
            "spec_sha256": spec_sha256,
        },
        "steps": steps_out,
        "gates": gates,
        "artifacts": artifacts,
        "source_spec": source_spec,
        "evidence_pack": {"url": f"{STATIC_PREFIX}/evidence-pack.zip", "sha256": None},
        "timeline_supported": timeline_supported,
    }


# ──────────────────────────────────────────────────────────────────────
# 导出：写盘（复制产物 + 写 ZIP + 写 manifest.json）
# ──────────────────────────────────────────────────────────────────────

def export_replay_bundle(
    session_dir: str | Path,
    output_dir: str | Path,
    *,
    source_commit: str | None = None,
    project: str | None = None,
) -> dict[str, Any]:
    """把真实 run 导出为静态回放包到 output_dir，返回最终 manifest。"""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    out_resolved = out.resolve()

    manifest = build_replay_manifest(session_dir, source_commit=source_commit, project=project)

    sess = Path(session_dir)
    session = _load_json(sess / "session.json")
    src_artifacts = session.get("artifacts") or {}

    # 1. 复制产物文件
    artifacts_dir = out / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for art_key, meta in manifest["artifacts"].items():
        src = Path(src_artifacts[art_key])
        rel = meta["url"][len(f"{STATIC_PREFIX}/"):]
        dest = out / rel
        _ensure_within(dest, out_resolved)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(src.read_bytes())
        # 写入后立即校验哈希，防止复制过程被篡改
        if _sha256_file(dest) != meta["sha256"]:
            raise ReplayValidationError(f"产物复制后哈希不匹配: {art_key}")
        written.append(dest)

    # 2. 复制 source spec
    ss = manifest["source_spec"]
    if ss.get("url"):
        spec_src = Path(session.get("spec_path", ""))
        dest = out / ss["url"][len(f"{STATIC_PREFIX}/"):]
        _ensure_within(dest, out_resolved)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(spec_src.read_bytes())
        if _sha256_file(dest) != ss["sha256"]:
            raise ReplayValidationError("source_spec 复制后哈希不匹配")
        written.append(dest)

    # 3. 证据包 ZIP：包含所有已复制产物 + source spec
    zip_path = out / "evidence-pack.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in written:
            zf.write(f, arcname=f.relative_to(out_resolved).as_posix())
    manifest["evidence_pack"]["sha256"] = _sha256_file(zip_path)

    # 4. 写 manifest.json（最后写，保证引用的文件都已落盘）
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


# ──────────────────────────────────────────────────────────────────────
# 校验：读回已导出的回放包，检测篡改 / 缺失
# ──────────────────────────────────────────────────────────────────────

def validate_replay_bundle(output_dir: str | Path) -> dict[str, Any]:
    """校验已导出的回放包完整性。返回 ``{"ok": bool, "errors": [...]}``。"""
    out = Path(output_dir)
    errors: list[str] = []

    manifest_path = out / "manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "errors": ["manifest.json 缺失"]}
    try:
        m = _load_json(manifest_path)
    except (OSError, json.JSONDecodeError) as e:
        return {"ok": False, "errors": [f"manifest.json 解析失败: {e}"]}

    if m.get("schema") != REPLAY_SCHEMA:
        errors.append(f"schema 不匹配: {m.get('schema')!r}")

    out_resolved = out.resolve()

    def _check(url: str | None, sha: str | None, label: str) -> None:
        if not url:
            errors.append(f"{label}: url 缺失")
            return
        if not _is_safe_url(url):
            errors.append(f"{label}: url 不安全: {url}")
            return
        rel = url[len(f"{STATIC_PREFIX}/"):]
        f = out / rel
        try:
            _ensure_within(f, out_resolved)
        except ReplayValidationError as e:
            errors.append(f"{label}: {e}")
            return
        if not f.is_file():
            errors.append(f"{label}: 文件缺失 {rel}")
            return
        if sha and _sha256_file(f) != sha:
            errors.append(f"{label}: sha256 mismatch（文件可能被篡改）: {rel}")

    for art_key, meta in (m.get("artifacts") or {}).items():
        _check(meta.get("url"), meta.get("sha256"), f"artifact[{art_key}]")

    ss = m.get("source_spec") or {}
    _check(ss.get("url"), ss.get("sha256"), "source_spec")

    ep = m.get("evidence_pack") or {}
    _check(ep.get("url"), ep.get("sha256"), "evidence_pack")
    if ep.get("url"):
        zip_path = out / ep["url"][len(f"{STATIC_PREFIX}/"):]
        if zip_path.is_file():
            try:
                with zipfile.ZipFile(zip_path) as zf:
                    bad = zf.testzip()
                    if bad is not None:
                        errors.append(f"evidence_pack: zip 损坏条目 {bad}")
            except zipfile.BadZipFile as e:
                errors.append(f"evidence_pack: 不是合法 zip: {e}")

    return {"ok": not errors, "errors": errors}
