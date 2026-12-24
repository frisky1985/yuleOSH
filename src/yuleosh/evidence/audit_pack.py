# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Portable, independently verifiable work-product audit packs."""

from __future__ import annotations

import hashlib
import html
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


def _prd_status() -> dict:
    """PRD §20.3 前置义务：标注适用版本与未实现项。

    本清单与 ``docs/product/spec-workproduct-evidence.md`` §20.3 同步维护；
    完成度由文档状态表裁决，审核包只如实转述，不作合规或放行结论。
    """
    return {
        "document": "docs/product/spec-workproduct-evidence.md",
        "version": "v1.1.0",
        "complete": False,
        "statement": (
            "本包适用 PRD v1.1.0；该版本尚未全部通过验收。"
            "未实现项不得计入完成度，本包不构成合规、认证或放行结论。"
        ),
        "unimplemented": [
            {
                "requirement": "REQ-WP-205", "category": "待人工验收",
                "detail": "尚未由未参与实现的人完成独立模拟评审并归档记录",
            },
            {
                "requirement": "REQ-WP-186", "category": "本期暂缓",
                "detail": "SYS/HWE/MLE 等过程域证据模型未设计，仅登记声明文件是否存在",
            },
        ],
        "open_questions": ["Q-1", "Q-2", "Q-3", "Q-4", "Q-5", "Q-6", "Q-9", "Q-10", "Q-11"],
    }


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


def _sod_exemptions_from_snapshot(files: dict[str, bytes]) -> list[dict]:
    """从同一事件快照提取 SoD 豁免，避免审核包依赖另一份存储。"""
    exemptions = []
    for line in files.get("events.jsonl", b"").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("event_type") != "sod-exemption-registered":
            continue
        item = dict(event.get("details") or {})
        item.update({
            "event_id": event.get("event_id"),
            "event_sha256": event.get("event_sha256"),
            "registered_at": event.get("timestamp"),
        })
        exemptions.append(item)
    return exemptions


def _aspice_from_snapshot(objects: list[dict], project_dir: str | os.PathLike[str] | None = None) -> dict:
    # REQ-WP-139：BP 级覆盖与工作台同一实现，保证审核包与在线视图口径一致。
    from yuleosh.evidence.aspice_view import build_aspice_view
    return build_aspice_view(objects, project_dir=project_dir)


def _evidence_root(service) -> Path:
    """Backend-owned evidence root; PostgreSQL backends have no local root."""
    root = getattr(service.store, "root", None)
    if isinstance(root, (str, os.PathLike)):
        return Path(root)
    return Path(service.project_dir) / ".osh" / "workproducts"


def _unreferenced_artifacts(root: Path, files: dict[str, bytes]) -> dict[str, bytes]:
    """收集磁盘上存在但未被任何 TestRun 记录引用的原始证据。

    证据一旦写盘就应可被外部评审看到；引用关系缺失不能让它消失。
    仅收录 ``objects/<id>/artifacts/`` 下的普通文件，符号链接与目录一律跳过。
    """
    extra: dict[str, bytes] = {}
    objects_dir = root / "objects"
    if not objects_dir.is_dir():
        return extra
    for object_dir in sorted(objects_dir.iterdir()):
        artifacts = object_dir / "artifacts"
        if artifacts.is_symlink() or not artifacts.is_dir():
            continue
        for path in sorted(artifacts.iterdir()):
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if rel in files:
                continue
            try:
                extra[f"unreferenced/{rel}"] = path.read_bytes()
            except OSError:
                continue
    return extra


def _index_html(objects: list[dict], aspice: dict, non_real: list[dict],
                sod_exemptions: list[dict], prd_status: dict) -> bytes:
    """生成人类可读的审核索引；只陈述快照事实，不作任何合规结论。"""
    esc = lambda value: html.escape(str(value if value is not None else ""), quote=True)

    def rows(values: list[str]) -> str:
        return "".join(values) or '<tr><td colspan="6">（无条目）</td></tr>'

    object_rows = rows([
        "<tr>"
        f"<td>{esc(item.get('id'))}</td><td>{esc(item.get('object_type'))}</td>"
        f"<td>{esc(item.get('title'))}</td><td>{esc(item.get('status'))}</td>"
        f"<td>{esc(item.get('revision'))}</td><td><code>{esc(item.get('sha256'))}</code></td>"
        "</tr>"
        for item in objects
    ])
    process_rows = rows([
        "<tr>"
        f"<td>{esc(name)}</td><td>{esc(process.get('evidence_count', len(process.get('evidence') or [])))}</td>"
        f"<td>{esc('未测量' if process.get('coverage_pct') is None or process.get('coverage_pct') == '' else process.get('coverage_pct'))}</td>"
        f"<td>{esc(process.get('certification'))}</td>"
        "</tr>"
        for name, process in (aspice.get("processes") or {}).items()
    ])
    non_real_rows = rows([
        "<tr>"
        f"<td>{esc(item.get('object_id'))}</td><td>{esc(item.get('execution_mode'))}</td>"
        f"<td>{esc(item.get('tool_status'))}</td><td>{esc(item.get('execution_status'))}</td>"
        "</tr>"
        for item in non_real
    ])
    sod_rows = rows([
        "<tr>"
        f"<td>{esc((item.get('scope') or {}).get('object_id'))}@rev {esc((item.get('scope') or {}).get('revision'))}</td>"
        f"<td>{esc((item.get('scope') or {}).get('author_id'))}</td>"
        f"<td>{esc(item.get('reason'))}</td>"
        f"<td>{esc(item.get('valid_from'))} → {esc(item.get('expires_at'))}</td>"
        f"<td>{esc(item.get('approved_by'))}</td><td><code>{esc(item.get('event_sha256'))}</code></td>"
        "</tr>"
        for item in sod_exemptions
    ])
    unsigned_decisions = []
    for item in objects:
        for review in item.get("reviews") or []:
            signature = review.get("decision_signature") or {}
            if signature.get("signature"):
                continue
            unsigned_decisions.append({
                "object_id": item.get("id"), "review_id": review.get("id"),
                "decision": review.get("decision"), "revision": review.get("revision"),
                "reason": signature.get("reason") or "未记录决策签名",
            })
    unsigned_rows = rows([
        "<tr>"
        f"<td>{esc(item['object_id'])}</td><td>{esc(item['review_id'])}</td>"
        f"<td>{esc(item['decision'])}</td><td>{esc(item['revision'])}</td>"
        "<td>unsigned</td>"
        f"<td>{esc(item['reason'])}</td>"
        "</tr>"
        for item in unsigned_decisions
    ])
    prd_rows = rows([
        "<tr>"
        f"<td>{esc(item.get('requirement'))}</td><td>{esc(item.get('category'))}</td>"
        f"<td>{esc(item.get('detail'))}</td>"
        "</tr>"
        for item in prd_status.get("unimplemented") or []
    ])
    body = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>审核包索引 — 仅供人工评审</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:24px;color:#111}}
table{{border-collapse:collapse;width:100%;margin:8px 0 24px}}
th,td{{border:1px solid #ccc;padding:6px 8px;font-size:13px;text-align:left}}
th{{background:#f3f4f6}}code{{font-size:12px}}
.notice{{border-left:4px solid #b45309;background:#fffbeb;padding:8px 12px;margin:12px 0}}
</style></head><body>
<h1>审核包索引</h1>
<p>本索引由 yuleosh 在单一快照点生成；包内 <code>manifest.json</code> 记录每个条目的 SHA-256 与字节数，可独立复算。</p>
<div class="notice">完整性不等于人工批准。本索引不构成 ASPICE 认证或合规结论，最终判断必须由具备资质的人员作出。</div>
<h2>适用 PRD 与未实现项</h2>
<p>适用 PRD <code>{esc(prd_status.get('version'))}</code>（<code>{esc(prd_status.get('document'))}</code>）。</p>
<p>{esc(prd_status.get('statement'))}</p>
<table><thead><tr><th>需求</th><th>类别</th><th>说明</th></tr></thead>
<tbody>{prd_rows}</tbody></table>
<p>未决开放问题：{esc(', '.join(prd_status.get('open_questions') or []) or '无')}。</p>
<h2>工作产品（{len(objects)}）</h2>
<table><thead><tr><th>ID</th><th>类型</th><th>标题</th><th>状态</th><th>修订</th><th>SHA-256</th></tr></thead>
<tbody>{object_rows}</tbody></table>
<h2>ASPICE 证据映射（certification=false）</h2>
<table><thead><tr><th>过程域</th><th>证据数</th><th>覆盖率(%)</th><th>certification</th></tr></thead>
<tbody>{process_rows}</tbody></table>
<h2>非真实执行项（{len(non_real)}）</h2>
<p>以下执行证据为模拟/桩/未执行或工具不可用，不得作为验证证据。</p>
<table><thead><tr><th>对象</th><th>execution_mode</th><th>tool_status</th><th>执行状态</th></tr></thead>
<tbody>{non_real_rows}</tbody></table>
<h2>未签名决策（{len(unsigned_decisions)}）</h2>
<p>以下人工决定未记录签名；unsigned 不代表已签名，且缺少有效签名的批准不得进入基线。</p>
<table><thead><tr><th>对象</th><th>评审</th><th>决定</th><th>修订</th><th>状态</th><th>原因</th></tr></thead>
<tbody>{unsigned_rows}</tbody></table>
<h2>SoD 豁免（{len(sod_exemptions)}）</h2>
<p>以下豁免只允许登记范围内的作者批准指定修订，不表示其他门禁被绕过，也不构成自动放行。</p>
<table><thead><tr><th>对象与修订</th><th>作者</th><th>理由</th><th>有效期</th><th>批准人</th><th>事件 SHA-256</th></tr></thead>
<tbody>{sod_rows}</tbody></table>
<p>完整性校验方式：解压后按 <code>manifest.json</code> 逐项复算 SHA-256，或使用 <code>verify_audit_pack</code> 独立复算。</p>
</body></html>
"""
    return body.encode("utf-8")


def create_audit_pack(service, output_path: str | os.PathLike[str] | None = None,
                      baseline_id: str | None = None) -> Path:
    # snapshot_files holds the store's exclusive lock while reading current,
    # events and all raw execution files.  ASPICE/integrity are derived from
    # that same byte snapshot, not from a later store state.
    files = service.store.snapshot_files(baseline_id=baseline_id)
    objects = _snapshot_objects(files)
    aspice = _aspice_from_snapshot(objects, service.project_dir)
    files["aspice.json"] = _json_bytes(aspice)
    files["integrity.json"] = _json_bytes({
        "ok": True, "verified_at": _now(),
        "snapshot": json.loads(files["snapshot-integrity.json"]),
        "statement": "记录/指针/事件哈希链及执行原始文件在快照前复核；审核包仍需独立 verify_audit_pack。",
    })
    # PRD §20.3：审核包标注适用 PRD 版本与未实现项，供外部评审判断完成度。
    prd_status = _prd_status()
    files["prd-status.json"] = _json_bytes(prd_status)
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
    # REQ-WP-008：豁免与事件 SHA 单独列出，便于外部分工复核。
    sod_exemptions = _sod_exemptions_from_snapshot(files)
    files["sod-exemptions.json"] = _json_bytes({
        "statement": "SoD 豁免仅限登记对象、修订、作者与有效期，不构成自动放行。",
        "count": len(sod_exemptions),
        "items": sod_exemptions,
    })
    unreferenced = _unreferenced_artifacts(_evidence_root(service), files)
    if unreferenced:
        files.update(unreferenced)
        files["unreferenced-evidence.json"] = _json_bytes({
            "statement": (
                "以下原始证据存在于磁盘但未被任何 TestRun 记录引用；"
                "如实打包供审核人员判断，不推断其有效性，也不据此判定通过。"
            ),
            "count": len(unreferenced),
            "entries": sorted(unreferenced),
        })
    files["index.html"] = _index_html(objects, aspice, non_real, sod_exemptions, prd_status)
    manifest = {
        "format": "yuleosh-workproduct-audit-pack-v1", "created_at": _now(),
        "project_id": service.project_id, "baseline_id": baseline_id,
        "prd": {
            "document": prd_status["document"], "version": prd_status["version"],
            "complete": prd_status["complete"],
        },
        "entries": {name: {"sha256": _sha(raw), "size": len(raw)} for name, raw in sorted(files.items())},
    }
    if output_path is None:
        output = _evidence_root(service) / "audit-packs" / f"audit-{os.getpid()}-{hashlib.sha256(_canonical(manifest)).hexdigest()[:16]}.zip"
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

