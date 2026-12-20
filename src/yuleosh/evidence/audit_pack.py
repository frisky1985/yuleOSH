# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Same-point, independently verifiable audit ZIP snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from .workproduct_service import WorkProductService


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_bytes(data: Any) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_audit_pack(project_id: str, baseline_id: str | None = None,
                     output_path: str | Path | None = None) -> dict[str, Any]:
    """Capture records/events/raw execution bytes at one store snapshot point."""
    service = WorkProductService(project_id)
    store = service.store
    frozen = service.get_baseline(baseline_id) if baseline_id else None
    payloads: dict[str, bytes] = {}
    run_integrity = []

    with store._locked():
        object_dir = store.root / "objects"
        records = [
            store._get_unlocked(path.parent.name, None)
            for path in sorted(object_dir.glob("*/current.json"))
        ] if object_dir.is_dir() else []
        events = store._read_events()
        events_bytes = (store.root / "events.json").read_bytes() if (store.root / "events.json").exists() else b"[]\n"
        current_bytes = {
            record["id"]: (store._object_dir(record["id"]) / "current.json").read_bytes()
            for record in records
        }
        for record in records:
            if record["kind"] != "TestRun":
                continue
            problems = service.verify_execution(record)
            run_integrity.append({"run_id": record["id"], "ok": not problems, "problems": problems})
            for kind, filename in (("stdout", "stdout.bin"), ("stderr", "stderr.bin"), ("execution", "execution.json")):
                path = service.execution_file(record, kind)
                payloads[f"executions/{record['id']}/{filename}"] = path.read_bytes()

    for record in records:
        payloads[f"workproducts/current/{record['id']}.json"] = current_bytes[record["id"]]
    payloads["workproducts/events.json"] = events_bytes
    if frozen:
        baseline = frozen["baseline"]
        payloads["baseline/baseline.json"] = _json_bytes(baseline)
        for member in frozen["members"]:
            payloads[f"baseline/members/{member['id']}.json"] = store._revision_path(
                member["id"], member["revision"]
            ).read_bytes()

    generated_at = _now()
    snapshot = {
        "project_id": project_id, "snapshot_at": generated_at,
        "baseline_id": baseline_id, "records": records, "events": events,
        "aspice": service.aspice_view(records=records),
        "judgment_owner": "HUMAN",
        "disclaimer": "审核包提供证据与机器完整性发现，最终合规性由人类评审者判断。",
    }
    payloads["snapshot.json"] = _json_bytes(snapshot)
    payloads["integrity.json"] = _json_bytes({
        "checked_at": generated_at, "runs": run_integrity,
        "ok": all(item["ok"] for item in run_integrity),
        "scope": "EXECUTION_EVIDENCE_INTEGRITY_ONLY",
    })
    manifest = {
        "version": 1, "project_id": project_id, "baseline_id": baseline_id,
        "generated_at": generated_at, "hash_algorithm": "SHA-256",
        "manifest_excludes": ["manifest.json"],
        "files": [
            {"path": path, "sha256": _sha256(data), "size": len(data)}
            for path, data in sorted(payloads.items())
        ],
    }
    manifest_bytes = _json_bytes(manifest)
    if output_path is None:
        output = store.root / "audit-packs" / f"audit-{uuid.uuid4().hex}.zip"
    else:
        output = Path(output_path).resolve()
        pack_root = (store.root / "audit-packs").resolve()
        if output.parent != pack_root:
            raise ValueError("Audit pack output must be inside the project audit-packs directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    os.close(fd)
    temp = Path(temp_name)
    try:
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path, data in sorted(payloads.items()):
                archive.writestr(path, data)
            archive.writestr("manifest.json", manifest_bytes)
        os.replace(temp, output)
    finally:
        if temp.exists():
            temp.unlink()
    return {
        "path": str(output), "manifest": manifest,
        "manifest_sha256": _sha256(manifest_bytes),
        "snapshot_at": generated_at,
        "integrity_ok": all(item["ok"] for item in run_integrity),
    }


def verify_audit_pack(path: str | Path) -> dict[str, Any]:
    """Recompute every payload digest and reject missing/extra/unsafe entries."""
    problems: list[str] = []
    manifest_sha256 = ""
    file_count = 0
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                problems.append("ZIP contains duplicate entries")
            for name in names:
                pure = PurePosixPath(name)
                if pure.is_absolute() or ".." in pure.parts or not name or name.endswith("/"):
                    problems.append(f"Unsafe ZIP entry: {name}")
            manifest_bytes = archive.read("manifest.json")
            manifest_sha256 = _sha256(manifest_bytes)
            manifest = json.loads(manifest_bytes)
            entries = manifest.get("files") or []
            file_count = len(entries)
            listed = [entry.get("path") for entry in entries]
            if len(listed) != len(set(listed)):
                problems.append("Manifest contains duplicate paths")
            expected = set(listed) | {"manifest.json"}
            if set(names) != expected:
                problems.append("ZIP entries do not exactly match manifest files")
            for entry in entries:
                name = entry.get("path")
                try:
                    data = archive.read(name)
                except (KeyError, TypeError):
                    problems.append(f"{name}: missing payload")
                    continue
                if _sha256(data) != entry.get("sha256"):
                    problems.append(f"{name}: sha256 mismatch")
                if len(data) != entry.get("size"):
                    problems.append(f"{name}: size mismatch")
    except (OSError, KeyError, ValueError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
        problems.append(f"Audit pack unreadable: {exc}")
    return {
        "ok": not problems, "problems": problems, "file_count": file_count,
        "manifest_sha256": manifest_sha256,
    }
