# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Configuration baselines (ASPICE SUP.8 minimal loop).

A baseline is an immutable snapshot of the project's configuration items::

    {project}/baselines/{name}.json

Each baseline records every artifact file with its SHA-256 digest, the author,
the optional pipeline run it belongs to, and a timestamp. Two baselines can be
diffed to produce a change list, which is archived as release evidence::

    {project}/.osh/evidence/baseline-diff-{from}--{to}.json
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from yuleosh.desktop import workspace

BASELINE_DIR = "baselines"
IMPACT_EVIDENCE_DIR = Path(".osh") / "evidence"
# 行级 diff 只在基线里保存小文本文件内容，避免归档膨胀；二进制/超大文件不捕获。
_MAX_CONTENT_BYTES = 256 * 1024

# 纳入基线的配置项分区。pipeline 下是运行历史，不算配置项，故排除。
CI_DIRS = ("requirements", "design", "code", "tests", "evidence", "change-requests")

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class BaselineConflict(ValueError):
    """Raised when a baseline with the same name already exists."""


def _baseline_dir(project_id: str, create: bool = False) -> Path:
    d = workspace._project_dir(project_id) / BASELINE_DIR
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _validate_name(name: str) -> str:
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        raise ValueError(
            "baseline name must be 1-64 chars of letters, digits, '.', '_' or '-'"
        )
    return name


def _auto_name() -> str:
    return f"BSL-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _read_text_content(path: Path) -> str | None:
    """Read a file as UTF-8 text for diff capture, or None if binary/too large/unreadable."""
    try:
        if path.stat().st_size > _MAX_CONTENT_BYTES:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _with_content(project_id: str, entry: dict) -> dict:
    """Attach captured text content to a manifest entry when available."""
    text = _read_text_content(workspace._project_dir(project_id) / entry["path"])
    if text is None:
        return entry
    enriched = dict(entry)
    enriched["content"] = text
    return enriched


def _unified_patch(old_text: Any, new_text: Any, path: str) -> str | None:
    """Return a unified diff between two text snapshots, or None if unavailable/identical."""
    if not isinstance(old_text, str) or not isinstance(new_text, str):
        return None
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    if old_lines == new_lines:
        return None
    diff = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        lineterm="",
    )
    return "\n".join(diff)


def _single_side_patch(path: str, entry: dict, *, added: bool) -> dict:
    """Build a diff entry for a file that exists on only one side.

    ``added`` files diff against empty content (all lines show as additions);
    removed files diff against empty content on the new side (all deletions).
    """
    out: dict[str, Any] = {"path": path, "sha256": entry["sha256"]}
    if "content" not in entry:
        out["patch_omitted"] = "baseline content not captured"
        return out
    content = entry["content"]
    if content == "":
        out["patch_omitted"] = "empty file"
        return out
    patch = _unified_patch("", content, path) if added else _unified_patch(content, "", path)
    if patch is None:
        out["patch_omitted"] = "baseline content not captured"
    else:
        out["patch"] = patch
    return out


def public_baseline(b: dict) -> dict:
    """Strip captured file content before returning a baseline over the API."""
    out = dict(b)
    out["files"] = [
        {k: v for k, v in f.items() if k != "content"} for f in b.get("files", [])
    ]
    return out


def _manifest(project_id: str) -> list[dict]:
    proj_dir = workspace._project_dir(project_id)
    files = []
    for sub in CI_DIRS:
        base = proj_dir / sub
        if not base.is_dir():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file():
                continue
            files.append({
                "path": str(f.relative_to(proj_dir)),
                "sha256": _sha256(f),
                "size": f.stat().st_size,
            })
    files.sort(key=lambda x: x["path"])
    return files


def create_baseline(project_id: str, body: dict[str, Any] | None = None) -> dict:
    """Snapshot the current configuration items into ``baselines/{name}.json``."""
    workspace._load_meta(project_id)
    body = body or {}

    name = _validate_name(body.get("name") or "") if body.get("name") else _auto_name()
    path = _baseline_dir(project_id) / f"{name}.json"
    if path.exists():
        raise BaselineConflict(f"Baseline already exists: {name}")

    files = _manifest(project_id)
    # manifest_sha 只基于摘要计算，保持「相同文件状态 → 相同哈希」稳定，
    # 不受内容捕获与否影响。
    manifest_sha = hashlib.sha256(
        json.dumps(files, sort_keys=True).encode("utf-8")
    ).hexdigest()
    # 归档时附加文本内容，供后续行级 diff；缺失内容的旧基线仍可正常比对（降级）。
    files = [_with_content(project_id, f) for f in files]

    baseline = {
        "name": name,
        "label": (body.get("label") or "").strip(),
        "notes": (body.get("notes") or "").strip(),
        "author": (body.get("author") or "local").strip(),
        "pipeline_run": (body.get("pipeline_run") or "").strip() or None,
        "created_at": datetime.now().isoformat(),
        "file_count": len(files),
        "manifest_sha256": manifest_sha,
        "files": files,
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    return baseline


def load_baseline(project_id: str, name: str) -> dict:
    workspace._load_meta(project_id)
    name = _validate_name(name)
    path = _baseline_dir(project_id) / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"Baseline not found: {name}")
    return json.loads(path.read_text(encoding="utf-8"))


def list_baselines(project_id: str) -> list[dict]:
    workspace._load_meta(project_id)
    d = _baseline_dir(project_id)
    if not d.exists():
        return []
    items = []
    for p in d.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        # 列表不返回完整文件清单，避免响应过大。
        items.append({
            "name": data.get("name", p.stem),
            "label": data.get("label", ""),
            "author": data.get("author"),
            "pipeline_run": data.get("pipeline_run"),
            "created_at": data.get("created_at"),
            "file_count": data.get("file_count", 0),
            "manifest_sha256": data.get("manifest_sha256"),
        })
    items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return items


def diff_baselines(project_id: str, from_name: str, to_name: str) -> dict:
    """Compare two baselines and archive the change list as evidence."""
    workspace._load_meta(project_id)
    before = load_baseline(project_id, from_name)
    after = load_baseline(project_id, to_name)

    old = {f["path"]: f for f in before["files"]}
    new = {f["path"]: f for f in after["files"]}

    added = [
        _single_side_patch(p, new[p], added=True) for p in sorted(set(new) - set(old))
    ]
    removed = [
        _single_side_patch(p, old[p], added=False) for p in sorted(set(old) - set(new))
    ]
    modified: list[dict] = []
    for p in sorted(set(old) & set(new)):
        if old[p]["sha256"] == new[p]["sha256"]:
            continue
        entry: dict[str, Any] = {
            "path": p,
            "sha256_from": old[p]["sha256"],
            "sha256_to": new[p]["sha256"],
        }
        patch = _unified_patch(old[p].get("content"), new[p].get("content"), p)
        if patch is not None:
            entry["patch"] = patch
        else:
            entry["patch_omitted"] = "baseline content not captured"
        modified.append(entry)

    diff = {
        "from": before["name"],
        "to": after["name"],
        "generated_at": datetime.now().isoformat(),
        "added": added,
        "removed": removed,
        "modified": modified,
        "summary": {
            "added": len(added),
            "removed": len(removed),
            "modified": len(modified),
            "total_changes": len(added) + len(removed) + len(modified),
        },
    }

    evidence = (
        workspace._project_dir(project_id)
        / IMPACT_EVIDENCE_DIR
        / f"baseline-diff-{before['name']}--{after['name']}.json"
    )
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
    diff["evidence_path"] = str(evidence.relative_to(workspace._project_dir(project_id)))
    return diff
