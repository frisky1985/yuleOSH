# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""ASPICE 证据视图：过程域 → BP（Base Practice）→ 证据对象的三层下钻。

本模块只做**证据映射与缺口陈述**，不产生任何合规、认证或放行判定
（REQ-WP-132/133）。BP 清单来自版本化的过程域定义文件
（``compliance/profiles/*.yaml``），不在服务端或前端硬编码（REQ-WP-137）。

MAN.3 复用既有的项目计划、里程碑、风险与问题记录（Defect 对象），
不为其另造一套项目管理对象（REQ-WP-136）。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable

import yaml

# REQ-WP-130：核心视图范围固定覆盖 SWE.1–SWE.6、SUP.8–SUP.10 与 MAN.3。
VIEW_PROCESSES = (
    "SWE.1", "SWE.2", "SWE.3", "SWE.4", "SWE.5", "SWE.6",
    "SUP.8", "SUP.9", "SUP.10", "MAN.3",
)

# REQ-WP-186：系统/硬件/机器学习过程域的证据模型尚未设计，只做文件存在性登记。
DEFERRED_PREFIXES = ("SYS.", "HWE.", "MLE.")

EVIDENCE_MODELS = {
    "workproduct": "受治理对象 + profile 声明文件",
    "risk_reuse": "既有风险记录 + profile 声明文件",
    "file_only": "仅登记 profile 声明文件是否存在",
    "deferred": "证据模型未设计（PRD §1.6.2 暂缓）",
}


def _evidence_model(area_id: str) -> str:
    if area_id in VIEW_PROCESSES:
        return "workproduct"
    if area_id == "MAN.5":
        return "risk_reuse"
    if area_id.startswith(DEFERRED_PREFIXES):
        return "deferred"
    return "file_only"

PROFILE_DIR = Path(__file__).resolve().parents[1] / "compliance" / "profiles"

MAN3_PROJECT_PLAN = Path("docs") / "project-plan.md"
MAN3_MILESTONES = Path(".osh") / "project" / "milestones.json"
MAN3_RISK_DIR = Path(".osh") / "risks"

STATEMENT = (
    "本视图只呈现「过程域—BP—证据」的映射、覆盖计数与缺口；"
    "certification=false、compliant=null，"
    "最终合规性与放行判断必须由具备资质的人员作出人工判断。"
    "覆盖计数仅用于示范链路，不表示 ASPICE 176 个 BP 已全覆盖。"
)

NO_EVIDENCE_GAP = (
    "无证据：未在对象存储或项目记录中找到该 BP 的证据（如实显示，不隐藏、不视为通过）。"
)
DEFERRED_GAP = (
    "无证据：该过程域的证据模型尚未设计（PRD §1.6.2 暂缓），"
    "当前只登记 profile 声明的文件是否存在；不得据此认为该 BP 已达成。"
)


def _bp_sort_key(bp_id: str) -> tuple[str, int]:
    match = re.match(r"^(.*?)(\d+)$", bp_id)
    if not match:
        return (bp_id, 0)
    return (match.group(1), int(match.group(2)))


def load_bp_catalog(profile_dir: str | Path | None = None) -> dict[str, dict]:
    """从版本化 profile 读取视图范围内的 BP 清单（REQ-WP-137）。

    多个文件可能重复定义同一过程域（如 ``sup.8``）；按文件名排序合并，
    BP 以 id 去重，过程域标题取首个文件，来源文件全部保留以便追溯。
    """
    directory = Path(profile_dir) if profile_dir is not None else PROFILE_DIR
    catalog: dict[str, dict] = {}
    if not directory.is_dir():
        return catalog
    for path in sorted(directory.glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(data, dict):
            continue
        for key, area in data.items():
            if key == "meta" or not isinstance(area, dict):
                continue
            area_id = str(area.get("id") or "").strip().upper()
            if not area_id:
                continue
            entry = catalog.setdefault(
                area_id,
                {"id": area_id, "title": "", "sources": [], "bps": {}},
            )
            if not entry["title"]:
                entry["title"] = str(area.get("title") or "").strip()
            if path.name not in entry["sources"]:
                entry["sources"].append(path.name)
            for bp in area.get("base_practices") or []:
                if not isinstance(bp, dict):
                    continue
                bp_id = str(bp.get("id") or "").strip().upper()
                if not bp_id:
                    continue
                entry["bps"].setdefault(bp_id, {
                    "id": bp_id,
                    "title": str(bp.get("title") or "").strip(),
                    "expected_files": [
                        str(ev.get("path"))
                        for ev in bp.get("output_evidence") or []
                        if isinstance(ev, dict) and ev.get("path")
                    ],
                    "checks": [str(item) for item in bp.get("check") or []],
                })
    for entry in catalog.values():
        entry["sources"] = sorted(entry["sources"])
        entry["bps"] = [entry["bps"][bp_id] for bp_id in sorted(entry["bps"], key=_bp_sort_key)]
    return catalog


def _mapping_of(item: dict) -> tuple[str, str]:
    """读取对象的 process_area / bp 映射（REQ-WP-019），兼容 metadata 写法。"""
    metadata = item.get("metadata") or {}
    area = str(item.get("process_area") or metadata.get("process_area") or "").strip().upper()
    bp = str(item.get("bp") or metadata.get("bp") or "").strip().upper()
    return area, bp


def _latest_review(item: dict) -> dict | None:
    reviews = [r for r in item.get("reviews") or [] if isinstance(r, dict)]
    decisions = [r for r in reviews if r.get("decision")]
    if not decisions:
        return None
    return max(decisions, key=lambda r: str(r.get("decided_at") or ""))


def _work_product_evidence(item: dict) -> dict:
    latest = _latest_review(item)
    artifacts = [
        {
            "name": name,
            "path": meta.get("path"),
            "sha256": meta.get("sha256"),
            "size": meta.get("size"),
            # 前端可据此跳原始字节；summary/解析结果不能替代原件。
            "api_path": f"test-runs/{item['id']}/raw/{name}",
        }
        for name, meta in sorted((item.get("artifacts") or {}).items())
        if isinstance(meta, dict)
    ]
    return {
        "kind": "work_product",
        "object_id": item["id"],
        "object_type": item["object_type"],
        "revision": item["revision"],
        "sha256": item.get("sha256"),
        "status": item.get("status"),
        "evidence_ref": {
            "object_id": item["id"], "revision": item["revision"], "sha256": item.get("sha256"),
        },
        "artifacts": artifacts,
        "latest_review": None if latest is None else {
            "decision": latest.get("decision"),
            "decided_at": latest.get("decided_at"),
            "actor_id": latest.get("actor_id"),
            "valid": latest.get("valid"),
        },
    }


def _file_evidence(project_dir: Path | None, relative: Path) -> dict | None:
    if project_dir is None:
        return None
    path = Path(project_dir) / relative
    if not path.is_file():
        return None
    raw = path.read_bytes()
    return {
        "kind": "project_file",
        "path": relative.as_posix(),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
    }


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _load_milestones(project_dir: Path | None) -> list[dict]:
    if project_dir is None:
        return []
    data = _read_json(Path(project_dir) / MAN3_MILESTONES)
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _load_risks(project_dir: Path | None) -> list[dict]:
    if project_dir is None:
        return []
    directory = Path(project_dir) / MAN3_RISK_DIR
    if not directory.is_dir():
        return []
    risks = []
    for path in sorted(directory.glob("*.json")):
        data = _read_json(path)
        if isinstance(data, dict):
            risks.append(data)
    return risks


def _bp_file_evidence(project_dir: Path | None, bp: dict) -> list[dict]:
    """BP 定义里声明的产出文件若真实存在，则作为证据纳入（REQ-WP-134/138）。

    只登记"文件存在且可复算 SHA"这一事实，不据此判断 BP 的 check 是否满足。
    """
    evidence = []
    for relative in bp.get("expected_files") or []:
        item = _file_evidence(project_dir, Path(str(relative)))
        if item is None:
            continue
        item["declared_by"] = "bp_expected_file"
        evidence.append(item)
    return evidence


def _man3_evidence(bp_id: str, objects: list[dict],
                   project_dir: Path | None) -> list[dict]:
    """MAN.3 复用既有项目计划/里程碑/风险/问题记录（REQ-WP-136）。"""
    evidence: list[dict] = []
    if bp_id == "MAN.3.BP1":
        plan = _file_evidence(project_dir, MAN3_PROJECT_PLAN)
        if plan:
            evidence.append(plan)
    elif bp_id == "MAN.3.BP2":
        # 计划文件本身不能证明进度被跟踪：只认真实的里程碑进度记录。
        for milestone in _load_milestones(project_dir):
            status = str(milestone.get("status") or "").strip().lower()
            if status in ("in_progress", "completed"):
                evidence.append({
                    "kind": "milestone_progress",
                    "id": milestone.get("id"),
                    "title": milestone.get("title"),
                    "status": status,
                    "path": MAN3_MILESTONES.as_posix(),
                })
    elif bp_id == "MAN.3.BP3":
        for milestone in _load_milestones(project_dir):
            evidence.append({
                "kind": "milestone",
                "id": milestone.get("id"),
                "title": milestone.get("title"),
                "status": milestone.get("status"),
                "target_date": milestone.get("target_date"),
                "path": MAN3_MILESTONES.as_posix(),
            })
    elif bp_id == "MAN.3.BP4":
        for risk in _load_risks(project_dir):
            evidence.append({
                "kind": "risk",
                "id": risk.get("id"),
                "description": risk.get("description"),
                "status": risk.get("status"),
                "level": risk.get("level"),
                "mitigation": risk.get("mitigation"),
                "path": (MAN3_RISK_DIR / f"{risk.get('id')}.json").as_posix(),
            })
        for item in objects:
            if item.get("object_type") != "Defect":
                continue
            latest = _latest_review(item)
            evidence.append({
                "kind": "issue_record",
                "object_id": item["id"],
                "object_type": "Defect",
                "revision": item["revision"],
                "sha256": item.get("sha256"),
                "status": item.get("status"),
                "latest_review": None if latest is None else {
                    "decision": latest.get("decision"),
                    "decided_at": latest.get("decided_at"),
                    "actor_id": latest.get("actor_id"),
                    "valid": latest.get("valid"),
                },
            })
    return evidence


def _man5_evidence(bp_id: str, project_dir: Path | None) -> list[dict]:
    """MAN.5 复用既有风险登记，不另造一套风险对象（与 REQ-WP-136 同口径）。"""
    evidence: list[dict] = []
    for risk in _load_risks(project_dir):
        path = (MAN3_RISK_DIR / f"{risk.get('id')}.json").as_posix()
        if bp_id == "MAN.5.BP2":
            evidence.append({
                "kind": "risk_analysis", "id": risk.get("id"),
                "description": risk.get("description"), "level": risk.get("level"),
                "path": path,
            })
        elif bp_id == "MAN.5.BP3":
            mitigation = str(risk.get("mitigation") or "").strip()
            if not mitigation:
                continue
            evidence.append({
                "kind": "risk_response", "id": risk.get("id"),
                "mitigation": mitigation, "level": risk.get("level"), "path": path,
            })
        elif bp_id == "MAN.5.BP4":
            evidence.append({
                "kind": "risk_status", "id": risk.get("id"),
                "status": risk.get("status"), "level": risk.get("level"), "path": path,
            })
    return evidence


def _dedupe(evidence: Iterable[dict]) -> list[dict]:
    seen: set[tuple] = set()
    result = []
    for entry in evidence:
        key = (
            entry.get("kind"),
            entry.get("object_id") or entry.get("id") or entry.get("path"),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(entry)
    return result


def _bp_review_status(evidence: list[dict]) -> str:
    """BP 下已映射对象的最新人工评审状态（REQ-WP-135）。"""
    if not evidence:
        return "NO_EVIDENCE"
    decisions = [
        (entry["latest_review"].get("decided_at") or "", entry["latest_review"].get("decision"))
        for entry in evidence
        if entry.get("latest_review")
    ]
    if decisions:
        return str(max(decisions, key=lambda pair: pair[0])[1])
    if any(entry.get("kind") in ("work_product", "issue_record") for entry in evidence):
        return "AWAITING_REVIEW"
    # 项目文件/里程碑/风险/问题记录不是受治理的工作产品修订，无评审记录可引用。
    return "NO_REVIEW_RECORD"


def build_aspice_view(objects: list[dict], project_dir: str | Path | None = None,
                      profile_dir: str | Path | None = None,
                      scope: Iterable[str] | None = None) -> dict:
    """构建过程域 → BP → 证据的三层视图（REQ-WP-130/134/135/138）。

    默认范围为 profile 内全部过程域（并保证核心 10 个过程域始终出现）；
    证据模型不同的过程域会显式标注，而不是用同一口径伪造覆盖率。
    """
    catalog = load_bp_catalog(profile_dir)
    project_path = Path(project_dir) if project_dir is not None else None
    areas = list(scope) if scope is not None else (
        list(VIEW_PROCESSES) + sorted(set(catalog) - set(VIEW_PROCESSES))
    )

    mapped: dict[str, list[dict]] = {}
    for item in objects:
        _, bp = _mapping_of(item)
        if bp:
            mapped.setdefault(bp, []).append(_work_product_evidence(item))

    processes: dict[str, dict] = {}
    gaps: list[dict] = []
    for area_id in areas:
        model = _evidence_model(area_id)
        definition = catalog.get(area_id)
        if definition is None:
            # 定义文件缺失时如实暴露，不伪造 BP 清单。
            processes[area_id] = {
                "process": area_id, "title": "", "sources": [], "bps": [],
                "bp_count": 0, "bp_with_evidence": 0, "coverage_pct": None,
                "evidence": [], "evidence_count": 0, "evidence_types": [],
                "gaps": [{"bp": None, "message": "未找到该过程域的 BP 定义文件（compliance/profiles/*.yaml）"}],
                "certification": False, "compliant": None,
                "evidence_model": model, "evidence_model_label": EVIDENCE_MODELS[model],
                "deferred": model == "deferred",
            }
            gaps.append({
                "process": area_id, "bp": None,
                "message": "未找到该过程域的 BP 定义文件（compliance/profiles/*.yaml）",
            })
            continue

        bp_entries = []
        area_evidence: list[dict] = []
        area_gaps: list[dict] = []
        for bp in definition["bps"]:
            evidence = list(mapped.get(bp["id"], []))
            if area_id == "MAN.3":
                # MAN.3 有更精确的专用映射（计划/里程碑进度/风险/问题），
                # 不能把"计划文件存在"当作进度被跟踪的证据。
                evidence = _dedupe(evidence + _man3_evidence(bp["id"], objects, project_path))
            else:
                # 其余过程域统一复用「BP 声明的产出文件」，只登记文件存在与 SHA。
                evidence = _dedupe(evidence + _bp_file_evidence(project_path, bp))
                if model == "risk_reuse":
                    evidence = _dedupe(evidence + _man5_evidence(bp["id"], project_path))
            missing = not evidence
            gap_text = DEFERRED_GAP if (missing and model == "deferred") else NO_EVIDENCE_GAP
            if missing:
                area_gaps.append({"bp": bp["id"], "message": gap_text})
            bp_entries.append({
                "id": bp["id"],
                "title": bp["title"],
                "expected_files": bp["expected_files"],
                "checks": bp["checks"],
                # check 是自然语言能力陈述，机器无法判定；覆盖只表示"找到证据"。
                "checks_evaluated": False,
                "evidence_count": len(evidence),
                "evidence": evidence,
                "latest_review_status": _bp_review_status(evidence),
                "missing": missing,
                "gap": gap_text if missing else None,
            })
            area_evidence.extend(evidence)

        covered = sum(1 for bp in bp_entries if not bp["missing"])
        total = len(bp_entries)
        work_types = sorted({
            entry["object_type"] for entry in area_evidence
            if entry.get("kind") == "work_product"
        })
        processes[area_id] = {
            "process": area_id,
            "title": definition["title"],
            "sources": definition["sources"],
            "bps": bp_entries,
            "bp_count": total,
            "bp_with_evidence": covered,
            "coverage_pct": round(100 * covered / total) if total else None,
            "evidence": area_evidence,
            "evidence_count": len(area_evidence),
            "evidence_types": work_types,
            "gaps": area_gaps,
            "certification": False,
            "compliant": None,
            "evidence_model": model,
            "evidence_model_label": EVIDENCE_MODELS[model],
            "deferred": model == "deferred",
        }
        if area_gaps:
            missing_ids = [gap["bp"] for gap in area_gaps]
            gaps.append({
                "process": area_id,
                "bp": None,
                "message": (
                    f"{area_id} 有 {len(missing_ids)} 个 BP 无证据："
                    + "、".join(str(item) for item in missing_ids)
                ),
            })

    total_bps = sum(entry["bp_count"] for entry in processes.values())
    covered_bps = sum(entry["bp_with_evidence"] for entry in processes.values())
    return {
        "processes": processes,
        "scope": areas,
        "core_scope": list(VIEW_PROCESSES),
        "process_area_count": len(areas),
        "bp_total": total_bps,
        "bp_with_evidence_total": covered_bps,
        "gaps": gaps,
        # REQ-WP-134：BP 的 check 条目属于人工判断，机器只呈现证据存在性。
        "checks_evaluated": False,
        "coverage_scope": "demo_slice_only",
        "bp_catalog": {
            "source_files": sorted({
                name for entry in catalog.values() for name in entry["sources"]
            }),
            "processes": len(catalog),
        },
        "certification": False,
        "compliant": None,
        "statement": STATEMENT,
    }
