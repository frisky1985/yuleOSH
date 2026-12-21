# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Portable, independently verifiable work-product audit packs."""

from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from yuleosh.evidence.workproduct_store import _canonical, _fsync_dir, _json_bytes, _now


class AuditPackError(ValueError):
    pass


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _safe_name(name: str) -> bool:
    path = PurePosixPath(name)
    return bool(
        name and not path.is_absolute() and "\\" not in name and ":" not in name
        and all(part not in ("", ".", "..") for part in path.parts)
    )


def _snapshot_objects(files: dict[str, bytes]) -> list[dict]:
    objects = []
    for name, raw in files.items():
        if not name.startswith("objects/") or not name.endswith("/current.json"):
            continue
        current = json.loads(raw)
        revision_name = f"objects/{current['id']}/revisions/{current['revision']}.json"
        record = json.loads(files[revision_name])
        merged = dict(record)
        merged.update({k: v for k, v in current.items() if k not in ("id", "revision", "sha256", "object_type")})
        merged["sha256"] = record["record_sha256"]
        objects.append(merged)
    return objects


def _aspice_from_snapshot(objects: list[dict]) -> dict:
    mapping = {
        "SWE.1": ("Requirement",), "SWE.2": ("DesignItem",),
        "SWE.3": ("DesignItem", "CodeChange"), "SWE.4": ("CodeChange", "TestCase"),
        "SWE.5": ("TestCase", "TestRun"), "SWE.6": ("Requirement", "TestCase", "TestRun"),
        "SUP.8": ("Baseline",), "SUP.9": ("Defect",), "SUP.10": ("Review", "Defect"),
    }
    processes = {}
    for process, types in mapping.items():
        processes[process] = {
            "evidence": [{"object_id": obj["id"], "revision": obj["revision"], "sha256": obj["sha256"],
                          "object_type": obj["object_type"]} for obj in objects if obj["object_type"] in types],
            "evidence_types": list(types), "certification": False, "compliant": None,
        }
    return {
        "processes": processes, "certification": False, "compliant": None,
        "statement": "仅为 ASPICE 证据映射；certification=False、compliant=None，最终合规性必须由人工判断。",
    }


def create_audit_pack(service, output_path: str | os.PathLike[str] | None = None,
                      baseline_id: str | None = None) -> Path:
    # snapshot_files holds the store's exclusive lock while reading current,
    # events and all raw execution files.  ASPICE/integrity are derived from
    # that same byte snapshot, not from a later store state.
    files = service.store.snapshot_files(baseline_id=baseline_id)
    objects = _snapshot_objects(files)
    files["aspice.json"] = _json_bytes(_aspice_from_snapshot(objects))
    files["integrity.json"] = _json_bytes({
        "ok": True, "verified_at": _now(),
        "snapshot": json.loads(files["snapshot-integrity.json"]),
        "statement": "记录/指针/事件哈希链及执行原始文件在快照前复核；审核包仍需独立 verify_audit_pack。",
    })
    # REQ-WP-195：审核包必须单列非真实执行项，供审核人员判断证据可用性。
    non_real = []
    for name, raw in sorted(files.items()):
        if "/revisions/" not in name or not name.endswith(".json"):
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict) or record.get("object_type") != "TestRun":
            continue
        mode = record.get("execution_mode")
        tool_status = record.get("tool_status")
        if mode != "REAL" or tool_status == "TOOL_UNAVAILABLE":
            non_real.append({
                "object_id": record.get("id"),
                "execution_mode": mode,
                "tool_status": tool_status,
                "execution_status": record.get("execution_status"),
                "source_reports": [
                    item.get("source_report")
                    for item in record.get("external_reports") or []
                    if isinstance(item, dict)
                ],
            })
    files["non-real-executions.json"] = _json_bytes({
        "statement": (
            "以下执行证据为模拟/桩/未执行或工具不可用，不得作为验证证据。"
            "清单仅供审核人员判断证据可用性，不构成质量或合规结论。"
        ),
        "count": len(non_real),
        "items": non_real,
    })
    manifest = {
        "format": "yuleosh-workproduct-audit-pack-v1", "created_at": _now(),
        "project_id": service.project_id, "baseline_id": baseline_id,
        "entries": {name: {"sha256": _sha(raw), "size": len(raw)} for name, raw in sorted(files.items())},
    }
    if output_path is None:
        output = service.store.root / "audit-packs" / f"audit-{os.getpid()}-{hashlib.sha256(_canonical(manifest)).hexdigest()[:16]}.zip"
    else:
        output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.parent / f".{output.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("wb") as fh:
            with zipfile.ZipFile(fh, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for name, raw in sorted(files.items()):
                    if not _safe_name(name):
                        raise AuditPackError(f"unsafe snapshot entry: {name}")
                    zf.writestr(name, raw)
                zf.writestr("manifest.json", _json_bytes(manifest))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, output)
        _fsync_dir(output.parent)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    return output


def _record_sha(record: dict) -> str:
    return _sha(_canonical({k: v for k, v in record.items() if k != "record_sha256"}))


def _event_sha(event: dict) -> str:
    return _sha(_canonical({k: v for k, v in event.items() if k != "event_sha256"}))


def _current_sha(current: dict) -> str:
    return _sha(_canonical({k: v for k, v in current.items() if k != "current_sha256"}))


def _verify_structure(files: dict[str, bytes]) -> None:
    try:
        events = [json.loads(line) for line in files["events.jsonl"].splitlines() if line.strip()]
        head = json.loads(files["event-head.json"])
    except (KeyError, json.JSONDecodeError, UnicodeError) as exc:
        raise AuditPackError(f"invalid event snapshot: {exc}") from exc
    previous = ""
    for index, event in enumerate(events, 1):
        if event.get("sequence") != index or event.get("previous_event_sha256", "") != previous:
            raise AuditPackError("event chain sequence/previous hash mismatch")
        if event.get("event_sha256") != _event_sha(event):
            raise AuditPackError("event SHA mismatch")
        previous = event["event_sha256"]
    if head.get("sequence") != len(events) or head.get("event_sha256", "") != previous:
        raise AuditPackError("event head/truncation mismatch")

    records: dict[tuple[str, int], dict] = {}
    for name, raw in files.items():
        parts = PurePosixPath(name).parts
        if len(parts) == 4 and parts[0] == "objects" and parts[2] == "revisions" and parts[3].endswith(".json"):
            try:
                record = json.loads(raw)
                revision = int(parts[3][:-5])
            except (ValueError, json.JSONDecodeError) as exc:
                raise AuditPackError(f"invalid record {name}") from exc
            if record.get("id") != parts[1] or record.get("revision") != revision:
                raise AuditPackError("record path identity mismatch")
            if record.get("record_sha256") != _record_sha(record):
                raise AuditPackError("record SHA mismatch")
            records[(parts[1], revision)] = record
    for name, raw in files.items():
        parts = PurePosixPath(name).parts
        if len(parts) == 3 and parts[0] == "objects" and parts[2] == "current.json":
            current = json.loads(raw)
            object_id = parts[1]
            if current.get("id") != object_id:
                raise AuditPackError("current path identity mismatch")
            if current.get("current_sha256") != _current_sha(current):
                raise AuditPackError("current pointer SHA mismatch")
            record = records.get((object_id, current.get("revision")))
            if record is None or current.get("sha256") != record.get("record_sha256"):
                raise AuditPackError("current/record SHA mismatch")
    for record in records.values():
        for stream, meta in (record.get("artifacts") or {}).items():
            # REQ-WP-094：除 stdout/stderr/execution 外还允许外部报告原件，
            # 因此不再按固定流名白名单，改为严格校验"路径必须落在本对象 artifacts/ 单层之下"。
            prefix = f"objects/{record['id']}/artifacts/"
            path = meta.get("path")
            if not isinstance(path, str) or not path.startswith(prefix):
                raise AuditPackError("execution raw path identity/missing entry")
            suffix = path[len(prefix):]
            if (
                not suffix or "/" in suffix or "\\" in suffix
                or suffix in (".", "..") or ".." in suffix
            ):
                raise AuditPackError("execution raw path identity/missing entry")
            if path not in files:
                raise AuditPackError("execution raw path identity/missing entry")
            raw = files[path]
            if meta.get("sha256") != _sha(raw) or meta.get("size") != len(raw):
                raise AuditPackError("execution raw SHA/size mismatch")
            if stream == "execution":
                try:
                    execution = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise AuditPackError("invalid execution JSON") from exc
                if execution.get("status") != record.get("execution_status") or execution.get("shell") is not False:
                    raise AuditPackError("execution JSON identity/status mismatch")


def verify_audit_pack(source: str | os.PathLike[str] | bytes) -> dict:
    pack_path = None if isinstance(source, bytes) else Path(source)
    raw_pack = source if isinstance(source, bytes) else pack_path.read_bytes()
    try:
        with zipfile.ZipFile(io.BytesIO(raw_pack)) as zf:
            names = [info.filename for info in zf.infolist()]
            if len(names) != len(set(names)):
                raise AuditPackError("duplicate ZIP entries")
            if any(not _safe_name(name) for name in names):
                raise AuditPackError("unsafe ZIP entry path")
            if "manifest.json" not in names:
                raise AuditPackError("missing manifest.json")
            manifest = json.loads(zf.read("manifest.json"))
            entries = manifest.get("entries")
            if not isinstance(entries, dict):
                raise AuditPackError("manifest entries must be an object")
            expected = set(entries)
            actual = set(names) - {"manifest.json"}
            missing = expected - actual
            extra = actual - expected
            if missing:
                raise AuditPackError(f"missing entries: {sorted(missing)}")
            if extra:
                raise AuditPackError(f"extra entries: {sorted(extra)}")
            files = {}
            for name in sorted(actual):
                if zf.getinfo(name).is_dir():
                    raise AuditPackError("directory entries are not allowed")
                raw = zf.read(name)
                meta = entries[name]
                if not isinstance(meta, dict) or meta.get("sha256") != _sha(raw) or meta.get("size") != len(raw):
                    raise AuditPackError(f"entry SHA/size mismatch: {name}")
                files[name] = raw
    except AuditPackError:
        raise
    except (OSError, zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
        raise AuditPackError(f"invalid audit pack: {exc}") from exc
    _verify_structure(files)
    return {
        "ok": True, "entries": len(files), "sha256": _sha(raw_pack), "size": len(raw_pack),
        "format": manifest.get("format"), "project_id": manifest.get("project_id"),
        "baseline_id": manifest.get("baseline_id"),
    }

