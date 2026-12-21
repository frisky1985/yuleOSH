# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Read-only Markdown / Excel / graph projections of the work-product store.

The object store is the only authority for status and trace links.  Projection
files are generated from it and carry both the source digest and their own
SHA-256.  A later store change or direct projection edit therefore makes the
projection stale; no code in this module reads a projection back into the store.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from yuleosh.evidence.workproduct_store import _canonical, _sha


PROJECTION_DIR = Path(".osh/projections")
MARKDOWN_PATH = PROJECTION_DIR / "workproduct-traceability.md"
EXCEL_PATH = PROJECTION_DIR / "workproduct-traceability.xlsx"
GRAPH_PATH = PROJECTION_DIR / "workproduct-graph.json"
MANIFEST_PATH = PROJECTION_DIR / "manifest.json"

STATEMENT = (
    "追溯与状态仅以 .osh/workproducts 对象存储为权威来源；"
    "Markdown、Excel、知识图谱均为只读投影，不一致时标记过期，绝不回写对象存储。"
)

ASSET_ROLES = (
    {
        "id": "workproduct-store", "role": "authority", "role_label": "权威",
        "name": "工作产品对象存储", "path": ".osh/workproducts", "read_only": False,
        "description": "状态、修订与追溯关系的唯一真相源",
    },
    {
        "id": "markdown-projection", "role": "projection", "role_label": "投影",
        "name": "Markdown 追溯矩阵", "path": MARKDOWN_PATH.as_posix(), "read_only": True,
        "description": "由对象存储生成的只读派生视图",
    },
    {
        "id": "excel-projection", "role": "projection", "role_label": "投影",
        "name": "Excel 追溯矩阵", "path": EXCEL_PATH.as_posix(), "read_only": True,
        "description": "由对象存储生成的只读表格，不接受表格回写",
    },
    {
        "id": "knowledge-graph", "role": "projection", "role_label": "投影",
        "name": "知识图谱索引", "path": GRAPH_PATH.as_posix(), "read_only": True,
        "description": "用于检索与可视化的只读关系索引",
    },
    {
        "id": "trace-checker", "role": "checker", "role_label": "校验器",
        "name": "追溯一致性校验器", "path": "aspice/tools/trace_check.py", "read_only": True,
        "description": "机械检查投影并报告断链，不定义权威关系",
    },
    {
        "id": "evidence-collector", "role": "collector", "role_label": "采集器",
        "name": "证据采集与打包器", "path": "evidence/compliance.py", "read_only": True,
        "description": "按审核包要求采集既有证据，不生成新的治理事实",
    },
)


def _records(objects: list[dict]) -> list[dict]:
    records = []
    for item in sorted(objects, key=lambda value: str(value.get("id") or "")):
        links = []
        for link in item.get("links", []) or []:
            links.append({
                key: link.get(key) for key in (
                    "id", "source_id", "target_id", "source_revision", "target_revision",
                    "source_sha256", "target_sha256",
                )
            })
        records.append({
            "id": item.get("id"),
            "object_type": item.get("object_type"),
            "title": item.get("title"),
            "revision": item.get("revision"),
            "status": item.get("status"),
            "sha256": item.get("sha256"),
            "process_area": item.get("process_area"),
            "bp": item.get("bp"),
            "links": sorted(links, key=lambda value: str(value.get("id") or "")),
        })
    return records


def _source_digest(objects: list[dict]) -> str:
    return _sha(_canonical(_records(objects)))


def _markdown(records: list[dict], source_digest: str) -> bytes:
    lines = [
        "# 工作产品追溯矩阵（只读投影）",
        "",
        "> 权威来源：`.osh/workproducts`。本文件由对象存储生成，不可作为状态或关系的权威来源。",
        "> 与对象存储不一致时应重新生成；禁止以本文件回写对象存储。",
        "",
        f"源摘要：`{source_digest}`",
        "",
        "| 对象 | 类型 | 标题 | 修订 | 状态 | 过程域 / BP | 对象 SHA-256 | 链接目标 |",
        "|:--|:--|:--|--:|:--|:--|:--|:--|",
    ]
    for item in records:
        targets = "<br>".join(
            f"{link.get('target_id')}@rev{link.get('target_revision')}"
            for link in item["links"] if link.get("target_id")
        ) or "—"
        mapping = f"{item.get('process_area') or '—'} / {item.get('bp') or '—'}"
        lines.append(
            f"| {item['id']} | {item['object_type']} | {item['title']} | {item['revision']} | {item['status']} "
            f"| {mapping} | `{item['sha256']}` | {targets} |"
        )
    return ("\n".join(lines) + "\n").encode("utf-8")


def _graph(records: list[dict], source_digest: str) -> bytes:
    edges = []
    seen = set()
    for item in records:
        for link in item["links"]:
            if not link.get("target_id"):
                continue
            key = (item["id"], link["target_id"], link.get("id"))
            if key in seen:
                continue
            seen.add(key)
            edges.append({
                "id": link.get("id"), "source_id": item["id"], "target_id": link["target_id"],
                "source_revision": item["revision"], "target_revision": link.get("target_revision"),
                "target_sha256": link.get("target_sha256"),
            })
    payload = {
        "schema": "yuleosh-workproduct-projection-v1",
        "role": "projection", "read_only": True,
        "authority": ".osh/workproducts", "source_digest": source_digest,
        "nodes": [{key: value for key, value in item.items() if key != "links"} for item in records],
        "edges": edges,
        "statement": STATEMENT,
    }
    return (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _excel(records: list[dict], source_digest: str, output: Path) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Readonly Traceability"
    sheet.append(["角色", "投影（只读）", "权威来源", ".osh/workproducts", "源摘要", source_digest])
    sheet.append([
        "对象", "类型", "标题", "修订", "状态", "过程域", "BP", "对象 SHA-256",
        "链接目标", "目标修订", "目标 SHA-256",
    ])
    for item in records:
        outgoing = [link for link in item["links"] if link.get("target_id")] or [None]
        for link in outgoing:
            sheet.append([
                item["id"], item["object_type"], item["title"], item["revision"], item["status"],
                item["process_area"], item["bp"], item["sha256"],
                (link or {}).get("target_id"), (link or {}).get("target_revision"),
                (link or {}).get("target_sha256"),
            ])
    sheet.freeze_panes = "A3"
    workbook.save(output)
    return output.read_bytes()


def _atomic_write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(raw)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def projection_status(objects: list[dict], project_dir: str | os.PathLike[str]) -> dict:
    """Compare current authority and projection files without mutating either."""
    root = Path(project_dir)
    current_digest = _source_digest(objects)
    manifest: dict[str, Any] = {}
    manifest_error = None
    try:
        manifest = json.loads((root / MANIFEST_PATH).read_text(encoding="utf-8"))
    except FileNotFoundError:
        manifest_error = "PROJECTION_NOT_GENERATED"
    except (OSError, json.JSONDecodeError) as exc:
        manifest_error = f"INVALID_MANIFEST: {exc}"
    recorded_digest = manifest.get("source_digest")
    source_changed = recorded_digest != current_digest
    artifacts = []
    for relative in (MARKDOWN_PATH, EXCEL_PATH, GRAPH_PATH):
        key = relative.as_posix()
        expected = (manifest.get("artifacts") or {}).get(key) or {}
        reasons = []
        if source_changed:
            reasons.append("SOURCE_CHANGED")
        if manifest_error:
            reasons.append(manifest_error)
        path = root / relative
        try:
            raw = path.read_bytes()
            actual_sha = _sha(raw)
            if not expected or actual_sha != expected.get("sha256"):
                reasons.append("PROJECTION_CONTENT_CHANGED")
        except OSError:
            actual_sha = None
            reasons.append("PROJECTION_MISSING")
        artifacts.append({
            "path": key, "role": "projection", "read_only": True,
            "stale": bool(reasons), "reasons": list(dict.fromkeys(reasons)),
            "expected_sha256": expected.get("sha256"), "actual_sha256": actual_sha,
        })
    return {
        "authority": ".osh/workproducts",
        "source_digest": current_digest,
        "recorded_source_digest": recorded_digest,
        "source_changed": source_changed,
        "stale": source_changed or any(item["stale"] for item in artifacts),
        "write_back": False,
        "artifacts": artifacts,
        "roles": [dict(item) for item in ASSET_ROLES],
        "statement": STATEMENT,
    }


def refresh_projections(objects: list[dict], project_dir: str | os.PathLike[str]) -> dict:
    """Regenerate all projections from the authority; never the reverse."""
    root = Path(project_dir)
    records = _records(objects)
    digest = _source_digest(objects)
    payloads = {
        MARKDOWN_PATH.as_posix(): _markdown(records, digest),
        GRAPH_PATH.as_posix(): _graph(records, digest),
    }
    excel_path = root / EXCEL_PATH
    excel_path.parent.mkdir(parents=True, exist_ok=True)
    payloads[EXCEL_PATH.as_posix()] = _excel(records, digest, excel_path)
    artifacts = {}
    for relative, raw in payloads.items():
        path = root / relative
        _atomic_write(path, raw)
        artifacts[relative] = {
            "sha256": _sha(raw), "size": len(raw), "role": "projection", "read_only": True,
        }
    manifest = {
        "schema": "yuleosh-workproduct-projection-manifest-v1",
        "authority": ".osh/workproducts", "source_digest": digest,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "write_back": False, "artifacts": artifacts, "statement": STATEMENT,
    }
    _atomic_write(
        root / MANIFEST_PATH,
        (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"),
    )
    return projection_status(objects, root)
