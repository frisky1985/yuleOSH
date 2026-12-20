#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Read-only, self-contained exports of the work-product evidence store."""

from __future__ import annotations

import copy
import hashlib
import html
import json
import os
import re
import stat
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


DISCLAIMER = "证据状态视图，非ASPICE合规认证 / Evidence status view, not an ASPICE compliance certification."
MANIFEST_SHA256_RULE = (
    "SHA-256 of UTF-8 canonical JSON for {'file_count': file_count, 'files': files}; "
    "canonical JSON uses sort_keys=True, ensure_ascii=False and separators=(',', ':'). "
    "manifest.json itself is excluded from files and file_count."
)
_COMPONENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def _canonical_sha256(value) -> str:
    payload = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _component(value, label: str) -> str:
    if (
        not isinstance(value, str)
        or _COMPONENT_RE.fullmatch(value) is None
        or value in {".", ".."}
    ):
        raise ValueError(f"unsafe audit-pack {label}: {value!r}")
    return value


def _add(files: dict[str, bytes], path: str, payload) -> None:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or "\\" in path:
        raise ValueError(f"unsafe audit-pack path: {path!r}")
    normalized = pure.as_posix()
    if normalized in files:
        raise ValueError(f"duplicate audit-pack path: {normalized}")
    files[normalized] = payload if isinstance(payload, bytes) else _json_bytes(payload)


def _complete_defects(service, objects: list[dict], summaries=None) -> list[dict]:
    defects = [copy.deepcopy(item) for item in objects if item["type"] == "Defect"]
    known = {item["id"] for item in defects}
    if summaries is None:
        summaries = service.list_defects()
    for summary in summaries:
        defect = service.get_defect(summary["id"])
        if defect["id"] not in known:
            defects.append(defect)
            known.add(defect["id"])
    defects.sort(key=lambda item: str(item.get("id")))
    return defects


def _add_baselines(files: dict[str, bytes], service, objects: list[dict]) -> list[dict]:
    summaries = []
    for current in objects:
        if current["type"] != "Baseline":
            continue
        baseline_id = _component(current["id"], "baseline ID")
        try:
            baseline = service.load_baseline(baseline_id)
            error = None
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            baseline = copy.deepcopy(current)
            error = str(exc)
        if error is not None:
            baseline["integrity_error"] = error
        _add(files, f"baselines/{baseline_id}/baseline.json", baseline)
        document = baseline.get("document")
        manifest = document.get("manifest") if isinstance(document, dict) else None
        _add(files, f"baselines/{baseline_id}/manifest.json", {
            "baseline_id": baseline_id,
            "manifest": copy.deepcopy(manifest),
            "manifest_sha256": baseline.get("manifest_sha256"),
            "integrity_error": error,
        })
        snapshots = baseline.get("snapshots")
        if not isinstance(snapshots, dict) and isinstance(document, dict):
            snapshots = document.get("snapshots")
        if isinstance(snapshots, dict):
            for object_id, snapshot in sorted(snapshots.items()):
                if isinstance(object_id, str) and _COMPONENT_RE.fullmatch(object_id):
                    _add(
                        files,
                        f"baselines/{baseline_id}/snapshots/{object_id}.json",
                        snapshot,
                    )
        summaries.append({
            "id": baseline_id,
            "title": baseline.get("title"),
            "status": baseline.get("status"),
            "manifest_sha256": baseline.get("manifest_sha256"),
            "integrity_error": error,
        })
    return summaries


def _add_test_run_evidence(files: dict[str, bytes], service, run: dict) -> set[Path]:
    run_id = _component(run["id"], "TestRun ID")
    fields = run.get("fields") if isinstance(run.get("fields"), dict) else {}
    exported: set[Path] = set()
    payloads = {}
    for prefix, filename in (("raw_json", "execution.json"), ("raw_log", "raw.log")):
        payload, _ = service._test_run_evidence_file(fields, prefix)
        payloads[prefix] = payload
        if payload is not None:
            _add(files, f"test-runs/{run_id}/{filename}", payload)
            exported.add(Path(fields[f"{prefix}_path"]).resolve())
    checks = service._test_run_checks(run)
    complete = not any(
        check.get("status") != "PASS" and check.get("severity") == "blocking"
        for check in checks
    )
    _add(files, f"test-runs/{run_id}/integrity.json", {
        "test_run_id": run_id,
        "evidence_id": fields.get("evidence_id"),
        "complete": complete,
        "execution_json_exported": payloads["raw_json"] is not None,
        "raw_log_exported": payloads["raw_log"] is not None,
        "checks": checks,
    })
    return exported


def _read_regular_inside(root: Path, path: Path) -> tuple[Path, bytes] | None:
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
        descriptor = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                return None
            with os.fdopen(descriptor, "rb") as stream:
                descriptor = -1
                return resolved, stream.read()
        finally:
            if descriptor >= 0:
                os.close(descriptor)
    except FileNotFoundError:
        return None
    except ValueError:
        return None


def _add_unreferenced_test_run_evidence(
    files: dict[str, bytes], service, referenced: set[Path]
) -> None:
    try:
        root = service._test_runs_root()
    except ValueError:
        return
    try:
        entries = sorted(root.iterdir(), key=lambda path: path.name)
    except FileNotFoundError:
        return
    exported = set(referenced)
    for entry in entries:
        evidence_id = entry.name
        if re.fullmatch(r"[0-9a-f]{32}", evidence_id) is None:
            continue
        try:
            directory_mode = entry.stat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(directory_mode):
            continue
        added = []
        for filename in ("execution.json", "raw.log"):
            result = _read_regular_inside(root, entry / filename)
            if result is None:
                continue
            resolved, payload = result
            if resolved in exported:
                continue
            _add(files, f"test-runs/unreferenced/{evidence_id}/{filename}", payload)
            exported.add(resolved)
            added.append(filename)
        if added:
            _add(files, f"test-runs/unreferenced/{evidence_id}/integrity.json", {
                "evidence_id": evidence_id,
                "unreferenced": True,
                "files": added,
                "reason": "actual evidence was not successfully exported through a current TestRun",
            })


def _index_html(
    objects: list[dict], queue: list[dict], baselines: list[dict], defects: list[dict],
    aspice: dict,
) -> bytes:
    esc = lambda value: html.escape(str(value if value is not None else ""), quote=True)
    process_rows = "".join(
        f"<tr><td>{esc(name)}</td><td>{esc(process.get('status'))}</td>"
        f"<td>{esc(process.get('total', ''))}</td></tr>"
        for name, process in aspice["processes"].items()
    )
    queue_rows = "".join(
        f"<tr><td>{esc(item.get('priority'))}</td><td>{esc(item.get('anomaly'))}</td>"
        f"<td>{esc(item.get('id'))}</td><td>{esc(item.get('title'))}</td>"
        f"<td>{esc(item.get('status'))}</td></tr>"
        for item in queue
    )
    object_details = "".join(
        f"<details><summary>{esc(item.get('id'))} — {esc(item.get('title'))}</summary>"
        f"<pre>{esc(json.dumps(item, ensure_ascii=False, indent=2, sort_keys=True))}</pre></details>"
        for item in objects
    )
    baseline_rows = "".join(
        f"<tr><td>{esc(item.get('id'))}</td><td>{esc(item.get('title'))}</td>"
        f"<td>{esc(item.get('manifest_sha256'))}</td><td>{esc(item.get('integrity_error'))}</td></tr>"
        for item in baselines
    )
    defect_rows = "".join(
        f"<tr><td>{esc(item.get('id'))}</td><td>{esc(item.get('title'))}</td>"
        f"<td>{esc(item.get('severity'))}</td><td>{esc(item.get('status'))}</td></tr>"
        for item in defects
    )
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ASPICE 证据审核包</title><style>
body{{font-family:system-ui,sans-serif;max-width:1200px;margin:2rem auto;padding:0 1rem;color:#17202a}}
.notice{{border-left:4px solid #b7791f;background:#fffaf0;padding:1rem}}table{{border-collapse:collapse;width:100%;margin-bottom:2rem}}
th,td{{border:1px solid #cbd5e0;text-align:left;padding:.5rem;vertical-align:top}}th{{background:#edf2f7}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f7fafc;padding:1rem}}details{{margin:.5rem 0}}
</style></head><body><h1>ASPICE 证据审核包</h1>
<p class="notice"><strong>{esc(DISCLAIMER)}</strong></p>
<h2>过程证据状态</h2><table><thead><tr><th>过程</th><th>状态</th><th>数量</th></tr></thead><tbody>{process_rows}</tbody></table>
<h2>异常队列</h2><table><thead><tr><th>优先级</th><th>异常</th><th>ID</th><th>标题</th><th>状态</th></tr></thead><tbody>{queue_rows}</tbody></table>
<h2>冻结基线</h2><table><thead><tr><th>ID</th><th>标题</th><th>Manifest SHA-256</th><th>完整性异常</th></tr></thead><tbody>{baseline_rows}</tbody></table>
<h2>缺陷</h2><table><thead><tr><th>ID</th><th>标题</th><th>严重度</th><th>状态</th></tr></thead><tbody>{defect_rows}</tbody></table>
<h2>当前对象</h2>{object_details}</body></html>"""
    return document.encode("utf-8")


def _output_path(service, output_path) -> Path:
    if output_path is None:
        root = Path(service.store.project_dir).resolve() / "evidence" / "audit-packs"
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        return root / f"audit-pack-{timestamp}-{uuid.uuid4().hex[:8]}.zip"
    return Path(output_path).expanduser().resolve()


def export_audit_pack(service, output_path=None) -> dict:
    """Export a white-listed evidence ZIP and return its verifiable manifest digest."""
    files: dict[str, bytes] = {}
    with service.store._write_lock():
        workproducts = service._list_with_integrity()
        objects = workproducts["objects"]
        objects.sort(key=lambda item: item["id"])
        desktop_defects = service._desktop_defects_with_integrity()
        defects = _complete_defects(service, objects, desktop_defects["issues"])
        integrity = {
            "status": (
                "ATTENTION"
                if workproducts["integrity_errors"] or desktop_defects["integrity_errors"]
                else "PASS"
            ),
            "workproduct": workproducts["integrity_errors"],
            "defect": desktop_defects["integrity_errors"],
        }
        queue = service.queue()
        aspice = service.aspice_view()
        traceability = {
            "disclaimer": DISCLAIMER,
            "objects": {item["id"]: service.trace(item["id"]) for item in objects},
        }
        _add(files, "integrity.json", integrity)
        _add(files, "aspice.json", aspice)
        _add(files, "traceability.json", traceability)
        _add(files, "queue.json", queue)
        _add(files, "defects.json", defects)

        for item in objects:
            object_id = _component(item["id"], "object ID")
            _add(files, f"objects/{object_id}.json", item)
        for item in objects:
            object_id = item["id"]
            revision_dir = service.store.revisions_dir / object_id
            if not revision_dir.is_dir():
                continue
            for path in sorted(revision_dir.glob("*.json"), key=lambda candidate: candidate.name):
                if re.fullmatch(r"[1-9][0-9]*", path.stem) is None:
                    continue
                revision = service.store.load_revision(object_id, int(path.stem))
                _add(files, f"revisions/{object_id}/{path.stem}.json", revision)
        for event in service.store.events():
            sequence = event.get("sequence")
            if type(sequence) is not int or sequence < 1:
                raise ValueError("invalid event sequence in audit-pack export")
            _add(files, f"events/{sequence:020d}.json", event)

        baselines = _add_baselines(files, service, objects)
        referenced_evidence: set[Path] = set()
        for run in objects:
            if run["type"] == "TestRun":
                referenced_evidence.update(_add_test_run_evidence(files, service, run))
        _add_unreferenced_test_run_evidence(files, service, referenced_evidence)
        for defect in defects:
            defect_id = _component(defect.get("id"), "defect ID")
            _add(files, f"defects/{defect_id}.json", defect)
        _add(files, "index.html", _index_html(objects, queue, baselines, defects, aspice))

    manifest_files = [
        {
            "path": path,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "size": len(payload),
        }
        for path, payload in sorted(files.items())
    ]
    digest_body = {"file_count": len(manifest_files), "files": manifest_files}
    manifest = {
        "algorithm": "SHA-256",
        "file_count": len(manifest_files),
        "files": manifest_files,
        "manifest_sha256_rule": MANIFEST_SHA256_RULE,
        "manifest_sha256": _canonical_sha256(digest_body),
        "disclaimer": DISCLAIMER,
    }
    manifest_sha256 = manifest["manifest_sha256"]
    _add(files, "manifest.json", manifest)

    destination = _output_path(service, output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path, payload in sorted(files.items()):
                info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | 0o444) << 16
                archive.writestr(info, payload)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "path": str(destination),
        "file_count": len(manifest_files),
        "manifest_sha256": manifest_sha256,
    }
