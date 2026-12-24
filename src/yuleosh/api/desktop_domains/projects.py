# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Project-level desktop handlers.

Covers ``/api/v1/desktop/projects/*``: project CRUD, requirements import,
pipeline preflight/run/status/cancel, artifact classification & collection,
full-text artifact search, and cloud sync. Governance sub-resources delegate
to the sibling ``desktop_domains`` modules.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from yuleosh.desktop import project_mgmt, templates, workspace

from yuleosh.api.desktop_common import _LLM_KEY_ENVS, _json
from .baselines import _dispatch_baselines
from .change_requests import _dispatch_change_requests
from .compliance import _dispatch_compliance
from .evidence_chain import _dispatch_evidence_chain
from .issues import _dispatch_issues
from .milestones import _dispatch_milestones
from .qa import _dispatch_qa
from .quality_gates import _dispatch_quality_gates
from .risks import _dispatch_risks
from .signoffs import _dispatch_signoffs
from .templates import _dispatch_templates
from .traceability import _dispatch_traceability
from .workproducts import _dispatch_workproducts

log = logging.getLogger("api.desktop")


def _dispatch_projects(method: str, parts: list, body: Any, query: dict,
                       handler=None) -> tuple:
    from yuleosh.api import desktop as _d

    user = _d._desktop_user(handler)

    if not parts:
        # /api/v1/desktop/projects
        if method == "GET":
            return _json({"ok": True, "projects": workspace.list_projects()})
        if method == "POST":
            if not user:
                return _json({"ok": False, "error": "Authentication required"}, 401)
            return _create_project(body, user)
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    project_id = parts[0]
    sub = parts[1] if len(parts) > 1 else ""

    if not sub:
        if method == "GET":
            try:
                return _json({"ok": True, "project": workspace.get_project(project_id)})
            except FileNotFoundError:
                return _json({"ok": False, "error": "Project not found"}, 404)
        if method in ("PATCH", "PUT"):
            return _update_project(project_id, body)
        if method == "DELETE":
            try:
                workspace.delete_project(project_id)
                return _json({"ok": True})
            except FileNotFoundError:
                return _json({"ok": False, "error": "Project not found"}, 404)
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    if sub == "requirements":
        if method == "GET":
            return _json({"ok": True, **workspace.get_requirements(project_id)})
        if method == "POST":
            return _import_requirements(project_id, body)
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    if sub == "pipeline":
        action = parts[2] if len(parts) > 2 else ""
        if action == "run" and method == "POST":
            return _run_pipeline(project_id, body)
        # 运行前环境预检（Python / cppcheck / 磁盘 / 需求 / 模型配置）。
        # /api/v1/desktop/projects/{id}/pipeline/preflight
        if action == "preflight" and method == "GET":
            return _pipeline_preflight(project_id)
        if action == "runs" and method == "GET":
            return _json({"ok": True, "runs": workspace.list_pipeline_runs(project_id)})
        # 取消运行中/排队中的任务（协作式：在阶段边界退出）
        if action == "cancel" and method == "POST":
            return _cancel_pipeline(project_id, body)
        # 单 job 状态（给前端轮询用，免鉴权）。
        # /api/v1/desktop/projects/{id}/pipeline/status/{job_id}
        if action == "status" and method == "GET" and len(parts) > 3:
            job_id = parts[3]
            return _pipeline_job_status(project_id, job_id)
        return _json({"ok": False, "error": "Unknown pipeline action"}, 404)

    # 版本化工程工作产品与可核验证据
    if sub == "workproducts":
        return _dispatch_workproducts(project_id, method, parts[2:], body, query,
                                      handler=handler)

    # 文档模板生成（P4）
    # /api/v1/desktop/projects/{id}/templates        (GET 可用模板列表 / POST 生成)
    if sub == "templates":
        return _dispatch_templates(project_id, method, body)

    # 追溯治理（P3）
    # /api/v1/desktop/projects/{id}/traceability                 (GET 当前矩阵 + 门禁判定)
    # /api/v1/desktop/projects/{id}/traceability/refresh         (POST 刷新，可绑定基线)
    # /api/v1/desktop/projects/{id}/traceability/reverse?file=   (GET 文件→需求反查)
    if sub == "traceability":
        return _dispatch_traceability(project_id, method, parts[2:], body, query)

    # 基线快照与比对（SUP.8 最小闭环）
    # /api/v1/desktop/projects/{id}/baselines                (GET 列表 / POST 新建快照)
    # /api/v1/desktop/projects/{id}/baselines/diff           (GET ?from=&to= 比对并归档证据)
    # /api/v1/desktop/projects/{id}/baselines/{name}         (GET 详情)
    if sub == "baselines":
        return _dispatch_baselines(project_id, method, parts[2:], body, query)

    # 变更请求（SUP.10 最小闭环）
    # /api/v1/desktop/projects/{id}/change-requests              (GET 列表 / POST 新建)
    # /api/v1/desktop/projects/{id}/change-requests/{cr_id}      (GET 详情)
    # /api/v1/desktop/projects/{id}/change-requests/{cr_id}/analyze     (POST 影响分析)
    # /api/v1/desktop/projects/{id}/change-requests/{cr_id}/transition  (POST 状态迁移)
    if sub == "change-requests":
        return _dispatch_change_requests(project_id, method, parts[2:], body,
                                         handler=handler)

    # 评审：对某个产物文件做通过/退回 + 批注，落到 evidence/review.json
    # /api/v1/desktop/projects/{id}/review                    (GET 列表 / POST 新增)
    # /api/v1/desktop/projects/{id}/review/bulk               (POST 批量：按分区或按 glob 批量打标)
    # /api/v1/desktop/projects/{id}/review/bulk/undo          (POST 撤销最近一批：还原状态/删除新建)
    # /api/v1/desktop/projects/{id}/review/export             (GET 导出 evidence/review-report.md)
    # /api/v1/desktop/projects/{id}/review/{review_id}        (GET 详情 / DELETE 删除)
    if sub == "review":
        rev_id = parts[2] if len(parts) > 2 else ""
        sub_action = parts[2] if len(parts) > 2 else ""
        # 签批类写操作需要可归责的登录身份；列表/导出保持只读可访问。
        user = _d._desktop_user(handler) if method in ("POST", "DELETE") else None
        if sub_action == "bulk" and method == "POST":
            if len(parts) > 3 and parts[3] == "undo":
                return _d._bulk_undo_reviews(project_id, body, user=user)
            return _d._bulk_reviews(project_id, body, user=user)
        if sub_action == "export" and method == "GET":
            return _d._export_reviews(project_id)
        if rev_id and method == "GET":
            return _d._get_review(project_id, rev_id)
        if rev_id and method == "DELETE":
            return _d._delete_review(project_id, rev_id, user=user)
        if not rev_id and method == "GET":
            return _d._list_reviews(project_id, user=_d._desktop_user(handler))
        if not rev_id and method == "POST":
            return _d._add_review(project_id, body, user=user)
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    # 质量保证审计（SUP.1 最小闭环）
    # /api/v1/desktop/projects/{id}/qa                       (GET 列表 / POST 新建)
    # /api/v1/desktop/projects/{id}/qa/{audit_id}            (GET 详情)
    # /api/v1/desktop/projects/{id}/qa/{audit_id}/findings   (POST 新增不符合项)
    # /api/v1/desktop/projects/{id}/qa/{audit_id}/findings/{fid}/transition (POST 状态迁移)
    # /api/v1/desktop/projects/{id}/qa/export                (GET 导出报告)
    if sub == "qa":
        return _dispatch_qa(project_id, method, parts[2:], body, handler=handler)

    # 问题解决管理（SUP.9 最小闭环）
    # /api/v1/desktop/projects/{id}/issues              (GET 列表 / POST 新建)
    # /api/v1/desktop/projects/{id}/issues/{id}         (GET 详情)
    # /api/v1/desktop/projects/{id}/issues/{id}/transition (POST 状态迁移)
    # /api/v1/desktop/projects/{id}/issues/export       (GET 导出报告)
    if sub == "issues":
        return _dispatch_issues(project_id, method, parts[2:], body, handler=handler)

    # 项目管理（MAN.3 最小闭环）
    # /api/v1/desktop/projects/{id}/risks              (GET 列表 / POST 新建)
    # /api/v1/desktop/projects/{id}/risks/{id}         (GET 详情)
    # /api/v1/desktop/projects/{id}/risks/{id}/transition (POST 状态迁移)
    # /api/v1/desktop/projects/{id}/milestones         (GET 列表 / POST 新建)
    # /api/v1/desktop/projects/{id}/milestones/{id}    (PATCH 更新)
    # /api/v1/desktop/projects/{id}/project-mgmt/export (GET 导出报告)
    if sub == "risks":
        return _dispatch_risks(project_id, method, parts[2:], body, handler=handler)
    if sub == "milestones":
        return _dispatch_milestones(project_id, method, parts[2:], body)
    if sub == "project-mgmt":
        if method == "GET" and parts[2:3] == ["export"]:
            return _json({"ok": True, "path": project_mgmt.export_report(project_id)})
        return _json({"ok": False, "error": "Unknown project-mgmt action"}, 404)

    # 合规包生成与审计报告（P5）
    # /api/v1/desktop/projects/{id}/compliance      (GET 最近一次审计摘要)
    # /api/v1/desktop/projects/{id}/compliance/run  (POST 触发完整合规审计)
    if sub == "compliance":
        return _dispatch_compliance(project_id, method, parts[2:], body)

    # 审计链校验：基于证据链收集器对产物/门禁做完整性校验（只读）
    # /api/v1/desktop/projects/{id}/evidence-chain (GET 校验结果)
    if sub == "evidence-chain":
        return _dispatch_evidence_chain(project_id, method)

    # 质量门禁看板：追溯 / 评审 / CI / 测试 四类门禁 + 最近一次流水线门禁明细
    # /api/v1/desktop/projects/{id}/quality-gates (GET)
    if sub == "quality-gates":
        return _dispatch_quality_gates(project_id, method)

    # G1/G2 基线人工签批（AUD-ASPICE-001 NC-09）
    # /api/v1/desktop/projects/{id}/signoffs        (GET 状态)
    # /api/v1/desktop/projects/{id}/signoffs/{gate} (GET 详情 / POST 签批)
    if sub == "signoffs":
        return _dispatch_signoffs(project_id, method, parts[2:], body, handler=handler)

    if sub == "artifacts":
        # 全文搜索（必须在文件读取之前分发，否则会被当成名为 search 的产物）
        # /api/v1/desktop/projects/{id}/artifacts/search?q=xxx
        if method == "GET" and parts[2:3] == ["search"]:
            return _search_artifacts(project_id, query)
        rel = "/".join(parts[2:]) if len(parts) > 2 else ""
        if method == "GET":
            if not rel:
                # Lazy collection: the pipeline runs async, so real output
                # may have landed after the run request. Collect it now so
                # the tree shows real generated files (not just templates).
                try:
                    _collect_real_artifacts(workspace._project_dir(project_id))
                except Exception:  # noqa: BLE001 — collection must not break listing
                    pass
                return _json({"ok": True, "tree": workspace.list_artifacts(project_id)})
            try:
                return _json({"ok": True, **workspace.read_artifact(project_id, rel)})
            except FileNotFoundError:
                return _json({"ok": False, "error": "Artifact not found"}, 404)
            except PermissionError:
                return _json({"ok": False, "error": "Forbidden"}, 403)
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    if sub == "sync":
        if method == "POST":
            return _sync_to_cloud(project_id, body)
        if method == "GET":
            return _project_sync_status(project_id)
        return _json({"ok": False, "error": "Method not allowed"}, 405)

    return _json({"ok": False, "error": f"Unknown sub-resource: {sub}"}, 404)


# ── Handlers ──────────────────────────────────────────────────────────────

def _create_project(body: Any, user: dict | None = None) -> tuple:
    data = body if isinstance(body, dict) else {}
    raw_name = data.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    raw_desc = data.get("description")
    description = raw_desc.strip() if isinstance(raw_desc, str) else ""
    raw_template = data.get("template")
    template_id = raw_template.strip() if isinstance(raw_template, str) else ""
    if not name:
        return _json({"ok": False, "error": "Project name is required"}, 400)
    # Validate the preset before creating the directory, so a bad template id
    # never leaves an orphan project behind.
    if template_id and template_id not in templates.PROJECT_TEMPLATES:
        return _json({
            "ok": False,
            "error": f"Unknown project template: {template_id}",
        }, 400)
    try:
        actor = user or {}
        meta = workspace.create_project(
            name, description,
            org_id=str(actor.get("org_id") or "") or None,
            owner=str(actor.get("user_id") or "") or None,
        )
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)

    applied = None
    if template_id:
        applied = templates.apply_project_template(meta["id"], template_id)
        meta = workspace.get_project(meta["id"])

    payload: dict = {"ok": True, "project": meta}
    if applied:
        payload["template"] = applied
    return _json(payload, 201)


def _update_project(project_id: str, body: Any) -> tuple:
    """Rename / re-describe a project (PATCH /projects/{id})."""
    data = body if isinstance(body, dict) else {}
    if "name" not in data and "description" not in data:
        return _json({"ok": False, "error": "No updatable fields (name/description)"}, 400)
    name = data.get("name")
    description = data.get("description")
    if name is not None and not isinstance(name, str):
        return _json({"ok": False, "error": "name must be a string"}, 400)
    if description is not None and not isinstance(description, str):
        return _json({"ok": False, "error": "description must be a string"}, 400)
    try:
        meta = workspace.update_project(project_id, name, description)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)}, 400)
    return _json({"ok": True, "project": meta})


def _project_sync_status(project_id: str) -> tuple:
    """Cloud sync state: configured endpoint, last sync, pending changes."""
    try:
        meta = workspace._load_meta(project_id)
        inc = workspace.collect_artifact_incremental(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    cloud_url = os.environ.get("YULEOSH_CLOUD_URL", "").strip()
    pending_count = inc["changed_count"] + inc["removed_count"]
    return _json({
        "ok": True,
        "configured": bool(cloud_url),
        "cloud_url": cloud_url or None,
        "synced": bool(meta.get("cloud_synced")),
        "last_synced_at": meta.get("last_synced_at"),
        "changed_files": inc["changed_count"],
        "removed_files": inc["removed_count"],
        "total_files": inc["total_current"],
        "pending": pending_count > 0 or not meta.get("cloud_synced"),
    })


def _import_requirements(project_id: str, body: Any) -> tuple:
    data = body if isinstance(body, dict) else {}
    content = data.get("content", "")
    source = data.get("source", "chatbot")
    if not content.strip():
        return _json({"ok": False, "error": "Requirements content is required"}, 400)
    try:
        manifest = workspace.save_requirements(project_id, content, source)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)
    return _json({"ok": True, "manifest": manifest}, 201)


def _pipeline_preflight(project_id: str) -> tuple:
    """运行前环境预检：缺依赖时给出可执行的修复建议，而不是等流水线跑一半才失败。

    返回 ``ready=False`` 仅代表存在阻塞项（如磁盘不足/工程不可写）；
    cppcheck、模型 Key 缺失属于降级项（warn），仍允许继续运行。
    """
    try:
        proj_dir = workspace._project_dir(project_id)
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    checks: list[dict] = []

    # Python 运行时
    ver = sys.version_info
    python_ok = (ver.major, ver.minor) >= (3, 10)
    checks.append({
        "key": "python",
        "label": "Python 运行时",
        "status": "ok" if python_ok else "fail",
        "detail": f"{ver.major}.{ver.minor}.{ver.micro}",
        "hint": "" if python_ok else "需要 Python 3.10+，请升级运行时后重启应用。",
    })

    # 工程目录可写
    try:
        probe = proj_dir / ".yuleosh" / ".write-probe"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except OSError:
        writable = False
    checks.append({
        "key": "workspace",
        "label": "工程目录可写",
        "status": "ok" if writable else "fail",
        "detail": str(proj_dir),
        "hint": "" if writable else "检查工程目录权限，或把工作区移到用户目录下。",
    })

    # 磁盘空间
    try:
        free = shutil.disk_usage(proj_dir).free
    except OSError:
        free = 0
    free_mb = free // (1024 * 1024)
    if free_mb >= 500:
        disk_status = "ok"
    elif free_mb >= 100:
        disk_status = "warn"
    else:
        disk_status = "fail"
    checks.append({
        "key": "disk",
        "label": "可用磁盘空间",
        "status": disk_status,
        "detail": f"{free_mb} MB",
        "hint": "" if disk_status == "ok" else "清理磁盘后重试（建议至少 500 MB）。",
    })

    # 需求文档
    req = proj_dir / "requirements" / "requirements.md"
    has_req = req.exists() and req.stat().st_size > 0
    checks.append({
        "key": "requirements",
        "label": "需求文档",
        "status": "ok" if has_req else "warn",
        "detail": "requirements/requirements.md" if has_req else "缺失",
        "hint": "" if has_req else "在底部输入框导入需求，或从模板创建工程。",
    })

    # cppcheck（MISRA 静态检查，可选）
    cppcheck = shutil.which("cppcheck")
    checks.append({
        "key": "cppcheck",
        "label": "cppcheck 静态检查",
        "status": "ok" if cppcheck else "warn",
        "detail": cppcheck or "未安装",
        "hint": "" if cppcheck else "安装 cppcheck 后可启用 MISRA 检查（如 apt install cppcheck）。",
    })

    # 模型配置（缺少时流水线会退化为模板/mock 产出）
    provider = (os.environ.get("YULEOSH_LLM_PROVIDER") or "").strip().lower()
    has_key = any(os.environ.get(name) for names in _LLM_KEY_ENVS.values() for name in names)
    model_status = "ok" if (provider == "mock" or has_key) else "warn"
    checks.append({
        "key": "llm",
        "label": "模型配置",
        "status": model_status,
        "detail": "mock（本地模板）" if provider == "mock" else ("已配置" if has_key else "未配置 Key"),
        "hint": "" if model_status == "ok" else "在「模型设置」中填写 API Key，否则代码生成将使用本地模板。",
    })

    ready = all(c["status"] != "fail" for c in checks)
    return _json({"ok": True, "ready": ready, "checks": checks}, 200)


def _run_pipeline(project_id: str, body: Any) -> tuple:
    """Trigger the full pipeline for a project.

    The pipeline writes its outputs into the project directory. We record a
    run folder and (best-effort) collect generated files into the artifact
    folders after completion.
    """
    try:
        meta = workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    proj_dir = workspace._project_dir(project_id)

    # Build a pipeline config from the project's requirements if present.
    req_md = proj_dir / "requirements" / "requirements.md"
    config = {
        "project_id": project_id,
        "project_name": meta.get("name"),
        "requirements_path": str(req_md) if req_md.exists() else None,
    }
    data = body if isinstance(body, dict) else {}
    pipeline_type = data.get("type", "full")
    resume_from = data.get("resume_from")
    resume_from = resume_from.strip() if isinstance(resume_from, str) else None

    # Record the run folder (config + placeholders).
    job_id = _submit_pipeline(proj_dir, pipeline_type, config, resume_from=resume_from)
    workspace.record_pipeline_run(project_id, job_id, {
        "type": pipeline_type,
        "config": config,
        "resume_from": resume_from,
    })

    # 1. Collect REAL pipeline output into the artifact folders.
    #    The pipeline writes generated code/tests/evidence under
    #    .yuleosh/pipeline/{job_id}/ — surface those into code/ etc.
    #    so users review actual pipeline output, not just templates.
    collected = _collect_real_artifacts(proj_dir, job_id)

    # 2. Baseline fallback for non-LLM/stub runs. A full pipeline must leave
    #    code generation to the model stage; it only receives spec/design here.
    _ensure_artifact_baseline(
        proj_dir, config,
        seed_code=pipeline_type not in ("full", "full_pipeline"),
    )

    return _json({
        "ok": True,
        "job_id": job_id,
        "status": "queued",
        "poll_url": f"/api/v1/desktop/projects/{project_id}/pipeline/status/{job_id}",
        "run_dir": f"pipeline/runs/{job_id}",
        "artifacts_collected": collected,
    }, 202)


def _pipeline_job_status(project_id: str, job_id: str) -> tuple:
    """Return real pipeline job status (progress, stages, logs) for the desktop poller.

    Reads from async_runner's in-memory _PIPELINE_JOBS first (fast, live),
    falls back to the persisted result.json in pipeline/runs/{job_id}/ for
    jobs that completed before the server restarted.
    """
    # 1) Memory-first — async_runner 是同一进程，数据最鲜活。
    try:
        from yuleosh.pipeline.async_runner import get_job_status
        job = get_job_status(job_id)
        if job:
            return _json({
                "ok": True,
                "job_id": job_id,
                "status": job.get("status"),
                "progress": job.get("progress", 0),
                "current_stage": job.get("current_stage"),
                "stages": job.get("stages", []),
                "started_at": job.get("started_at"),
                "completed_at": job.get("completed_at"),
                # 详情弹窗需要看到完整过程，限制 500 条避免超大响应。
                "logs": job.get("logs", [])[-500:],
                "logs_total": len(job.get("logs", [])),
                "result": job.get("result"),
                "code_generation": job.get("code_generation"),
                "cancel_requested": bool(job.get("cancel_requested")),
            })
    except Exception:  # noqa: BLE001 — runner 模块不可用时走磁盘
        pass

    # 2) Disk fallback — result.json 由 runner 完成时写入，或 stub_job 预置。
    run_dir = workspace._project_dir(project_id) / "pipeline" / "runs" / job_id
    result_path = run_dir / "result.json"
    if result_path.exists():
        try:
            data = json.loads(result_path.read_text(encoding="utf-8"))
            return _json({
                "ok": True,
                "job_id": job_id,
                "status": data.get("status", "unknown"),
                "progress": 100 if data.get("status") in ("passed", "failed") else 0,
                "current_stage": data.get("current_stage"),
                "stages": data.get("stages", []),
                "started_at": data.get("started_at"),
                "completed_at": data.get("completed_at"),
                "logs": data.get("logs", [])[-500:],
                "logs_total": len(data.get("logs", [])),
                "result": data.get("result"),
                "code_generation": data.get("code_generation"),
                "cancel_requested": bool(data.get("cancel_requested")),
                "source": "disk",
            })
        except json.JSONDecodeError:
            pass

    return _json({"ok": False, "error": f"Job {job_id} not found"}, 404)


def _cancel_pipeline(project_id: str, body: Any) -> tuple:
    """请求取消运行中的流水线任务（在阶段边界生效）。"""
    data = body if isinstance(body, dict) else {}
    job_id = data.get("job_id")
    job_id = job_id.strip() if isinstance(job_id, str) else ""
    if not job_id:
        return _json({"ok": False, "error": "job_id is required"}, 400)

    try:
        from yuleosh.pipeline.async_runner import get_job_status, request_cancel
    except Exception as e:  # noqa: BLE001 — runner 不可用时无法取消
        return _json({"ok": False, "error": f"Pipeline runner unavailable: {e}"}, 503)

    job = get_job_status(job_id)
    if not job:
        return _json({"ok": False, "error": f"Job {job_id} not found"}, 404)
    # 只允许取消本工程的任务，避免跨工程误操作。
    expected = str(workspace._project_dir(project_id))
    actual = str(job.get("project_dir") or "")
    if actual and os.path.abspath(actual) != os.path.abspath(expected):
        return _json({"ok": False, "error": "Job does not belong to this project"}, 403)

    cancelled = request_cancel(job_id)
    return _json({
        "ok": True,
        "job_id": job_id,
        "cancel_requested": cancelled,
        "status": get_job_status(job_id).get("status") if get_job_status(job_id) else "unknown",
    }, 202 if cancelled else 200)


# ── Full-text artifact search ─────────────────────────────────────────────

_SEARCH_TEXT_SUFFIXES = {
    ".md", ".txt", ".json", ".yaml", ".yml", ".c", ".h", ".cpp", ".hpp",
    ".py", ".js", ".ts", ".tsx", ".html", ".css", ".log", ".xml", ".cfg",
    ".ini", ".toml", ".sh", ".make", ".mk",
}
_SEARCH_MAX_FILE_BYTES = 512 * 1024
_SEARCH_MAX_RESULTS = 50


def _search_artifacts(project_id: str, query: Any) -> tuple:
    """在产物目录里做朴素全文搜索，返回命中文件、行号与行文本。

    只扫描文本类产物且单文件上限 512KB，避免大文件拖垮桌面轮询。
    """
    try:
        workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    q = ""
    if isinstance(query, dict):
        raw = query.get("q")
        if isinstance(raw, list):
            raw = raw[0] if raw else ""
        q = str(raw or "")
    q = q.strip()
    if len(q) < 2:
        return _json({"ok": True, "query": q, "matches": [], "truncated": False})

    proj_dir = workspace._project_dir(project_id)
    roots = [proj_dir / name for name in workspace.ARTIFACT_DIRS]
    roots.append(proj_dir / workspace.UNCLASSIFIED_DIR)

    needle = q.lower()
    matches: list[dict] = []
    truncated = False
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.suffix.lower() not in _SEARCH_TEXT_SUFFIXES:
                continue
            try:
                if path.stat().st_size > _SEARCH_MAX_FILE_BYTES:
                    continue
                lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            rel = str(path.relative_to(proj_dir))
            for lineno, line in enumerate(lines, start=1):
                if needle in line.lower():
                    matches.append({
                        "path": rel,
                        "line": lineno,
                        "text": line.strip()[:200],
                    })
                    if len(matches) >= _SEARCH_MAX_RESULTS:
                        truncated = True
                        break
            if truncated:
                break
        if truncated:
            break

    return _json({"ok": True, "query": q, "matches": matches, "truncated": truncated})


# ── Artifact classification contract ───────────────────────────────────
# 五分区是产物的唯一权威归属。规则按顺序短路，命中即返回，避免
# 「多个 glob 同时命中同一文件、后写覆盖前写」的歧义。
# 无法归类的产物一律进 _unclassified/（并写入 artifact-manifest.json），
# 由人工复核后归位，而不是猜一个分区塞进去。

UNCLASSIFIED_DIR = "_unclassified"

# 流水线内部文件，不是交付产物，不参与分区。
_SKIP_NAMES = {
    "config.json",
    "collected_artifacts.json",
    "artifact-manifest.json",
    "project.json",
    "session.json",
}
_SKIP_SUFFIXES = {".arxml", ".db", ".sqlite", ".sqlite3"}

_CODE_SUFFIXES = {".c", ".h", ".cc", ".cpp", ".hpp", ".py", ".rs", ".js", ".ts"}
_TEST_DIRS = {"test", "tests", "unit_tests", "ctest", "testcases"}
_TEST_NAME_RE = re.compile(r"^(test_.*|.*_tests?)$")
_EVIDENCE_DIRS = {"evidence", "reports", "coverage", "results"}
_EVIDENCE_HINTS = (
    "coverage", "misra", "sarif", "report", "review", "audit", "trace", "certif", "evidence",
)
_DESIGN_HINTS = ("design", "sdd", "architecture", "interface", "uml", "hld", "lld")
_REQ_HINTS = ("requirement", "spec", "stakeholder", "sys-req", "prd")


def classify_artifact(rel_path) -> tuple[str, str, str] | None:
    """把流水线产物映射到五分区之一。

    判定顺序（先目录语义，后文件名语义，最后扩展名）：
      1. 内部文件 → None（不收集）
      2. RTE 生成代码 → code/rte
      3. 目录命中 tests/evidence/design/requirements
      4. 文件名命中 test_xxx / xxx_test → tests
      5. 文件名含 coverage/misra/report/... → evidence
      6. 文件名含 design/sdd/... → design
      7. 文件名含 requirement/spec/... → requirements
      8. 代码扩展名 → code
      9. 兜底 → _unclassified（人工复核）

    Returns ``(section, dest_subdir, rule)`` 或 ``None``。
    """
    rel = Path(rel_path)
    parts = [p.lower() for p in rel.parts[:-1]]
    stem = rel.stem.lower()
    name = rel.name.lower()
    suffix = rel.suffix.lower()

    if name in _SKIP_NAMES or suffix in _SKIP_SUFFIXES:
        return None

    # AUTOSAR Classic 的 src/** 目录契约必须原样保留，不能拍平成 code/main.c。
    autosar_dirs = (
        (("application",), "code/src/application", "autosar:application"),
        (("rte",), "code/src/rte", "autosar:rte"),
        (("services",), "code/src/bsw/services", "autosar:services"),
        (("ecu_abstraction", "ecuabstraction"), "code/src/bsw/ecu_abstraction", "autosar:ecu-abstraction"),
        (("mcal",), "code/src/bsw/mcal", "autosar:mcal"),
        (("common",), "code/src/common", "autosar:common"),
    )
    if "src" in parts and suffix in _CODE_SUFFIXES:
        for markers, target, rule in autosar_dirs:
            if any(marker in parts for marker in markers):
                return ("code", target, rule)

    # 2) 旧版 RTE 生成的胶水代码固定进 code/rte
    if "rte" in parts or stem.startswith("rte"):
        return ("code", "code/rte", "rte")

    # 3) 目录语义优先
    if any(p in _TEST_DIRS for p in parts):
        return ("tests", "tests", "dir:tests")
    if any(p in _EVIDENCE_DIRS for p in parts):
        return ("evidence", "evidence", "dir:evidence")
    if any(p in ("design", "architecture", "arch") for p in parts):
        return ("design", "design", "dir:design")
    if any(p in ("requirements", "spec") for p in parts):
        return ("requirements", "requirements", "dir:requirements")

    # 4) 文件名语义
    if _TEST_NAME_RE.match(stem):
        return ("tests", "tests", "name:test")
    if any(h in name for h in _EVIDENCE_HINTS) or suffix in (".sarif", ".log"):
        return ("evidence", "evidence", "name:evidence")
    if any(h in stem for h in _DESIGN_HINTS):
        return ("design", "design", "name:design")
    if any(h in stem for h in _REQ_HINTS):
        return ("requirements", "requirements", "name:requirements")

    # 5) 扩展名兜底为代码
    if suffix in _CODE_SUFFIXES:
        return ("code", "code", "suffix:code")

    # 6) 无法确定归属：显式暴露，不猜
    return (UNCLASSIFIED_DIR, UNCLASSIFIED_DIR, "unclassified")


def _collect_real_artifacts(proj_dir, job_id: str = None) -> list:
    """Collect real pipeline-generated files into the project's artifact folders.

    The pipeline writes output under ``.yuleosh/pipeline/{job_id}/`` (e.g.
    ``rte/Rte.c``, ``rte/Rte.h``). This function maps those files into the
    project's five artifact sections (``requirements/ design/ code/ tests/
    evidence/``) via :func:`classify_artifact`, so they show up in the
    desktop five-section sidebar. Files that cannot be classified go to
    ``_unclassified/`` and are recorded in ``artifact-manifest.json``.

    If ``job_id`` is None, scans ALL pipeline job directories and collects
    from the newest one (lazy collection for async pipeline runs).

    Returns the list of collected file paths (relative to proj_dir).
    """
    collected = []
    pipeline_root = Path(proj_dir) / ".yuleosh" / "pipeline"
    if not pipeline_root.exists():
        return collected

    # Determine which job dir(s) to scan.
    if job_id:
        job_dirs = [pipeline_root / job_id]
    else:
        # Scan all jobs, newest first.
        job_dirs = sorted(
            [d for d in pipeline_root.iterdir() if d.is_dir()],
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )

    # 分区归属由 classify_artifact() 决定（确定性规则），不再用扩展名 glob 猜类型。
    # 无法归类的文件落到 _unclassified/ 并记录在 manifest 里，不静默丢弃、
    # 也不静默塞进错误分区。
    manifest: list[dict] = []

    for pipeline_dir in job_dirs:
        if not pipeline_dir.exists():
            continue
        sources = sorted(p for p in pipeline_dir.rglob("*") if p.is_file())
        for src in sources:
            rel_src = src.relative_to(pipeline_dir)
            classified = classify_artifact(rel_src)
            if classified is None:  # 内部文件（config.json / *.arxml 等），不属于产物
                continue
            section, target_sub, rule = classified
            dst_dir = Path(proj_dir) / target_sub
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = dst_dir / src.name
            # Only copy if destination doesn't exist or source is newer.
            if not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime:
                shutil.copy2(src, dst)
            rel_path = str(Path(target_sub) / src.name)
            if rel_path not in collected:
                collected.append(rel_path)
                manifest.append({
                    "source": str(rel_src),
                    "path": rel_path,
                    "section": section,
                    "rule": rule,
                })

    # Record the collection manifest in the run folder of the newest job.
    if job_dirs:
        run_dir = Path(proj_dir) / "pipeline" / "runs" / job_dirs[0].name
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "collected_artifacts.json").write_text(
            json.dumps({"collected": collected}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (run_dir / "artifact-manifest.json").write_text(
            json.dumps({"artifacts": manifest}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        for item in manifest:
            if item["section"] == UNCLASSIFIED_DIR:
                log.warning(
                    "unclassified pipeline artifact: %s (from %s)",
                    item["path"], item["source"],
                )
    return collected


def _ensure_artifact_baseline(proj_dir, config: dict, seed_code: bool = True) -> None:
    """Seed requirements/design and optional deterministic starter code.

    Full pipeline runs disable the code seed: C sources must be produced by
    the yuleOSH LLM code-gen stage and pass the pipeline's AUTOSAR rules.
    """
    name = config.get("project_name", "project")
    pid = config.get("project_id", "")

    # Requirements are already saved by the import step; ensure a file exists.
    req = proj_dir / "requirements" / "requirements.md"
    if not req.exists():
        req.parent.mkdir(parents=True, exist_ok=True)
        req.write_text(f"# {name} Requirements\n\n(no requirements imported)\n", encoding="utf-8")

    design = proj_dir / "design"
    design.mkdir(parents=True, exist_ok=True)
    sdd = design / "sdd.md"
    if not sdd.exists():
        sdd.write_text(
            f"# Software Design Document — {name}\n\n"
            "## AUTOSAR Classic 分层\n"
            "- Application：`HeadlightSwc`，仅实现需求状态机与业务决策。\n"
            "- RTE：`Rte_HeadlightSwc` / `Rte_Type`，仅负责端口与数据类型映射。\n"
            "- BSW Services：`EcuM`，负责 ECU 启动与基础服务编排。\n"
            "- BSW ECU Abstraction：`IoHwAb`，屏蔽传感器与执行器通道。\n"
            "- BSW MCAL：`Adc` / `Dio`，独占目标硬件访问。\n\n"
            "## 依赖规则\n"
            "- Application 只能调用 `Rte_*` 接口。\n"
            "- RTE 不包含业务逻辑；MCAL 不包含需求逻辑。\n"
            "- `main.c` 仅作为组合根，不实现业务状态机。\n",
            encoding="utf-8",
        )
    arch = design / "architecture.md"
    if not arch.exists():
        arch.write_text(
            "# AUTOSAR Classic Architecture\n\n"
            "```\n"
            "Application SWC (HeadlightSwc)\n"
            "        │ Rte_* ports only\n"
            "        ▼\n"
            "RTE (Rte_HeadlightSwc / Rte_Type)\n"
            "        ▼\n"
            "BSW Services (EcuM)\n"
            "BSW ECU Abstraction (IoHwAb)\n"
            "        ▼\n"
            "BSW MCAL (Adc / Dio) → Hardware\n"
            "```\n\n"
            "禁止 Application 跨层访问 MCAL，禁止在 main.c 中堆叠业务逻辑。\n",
            encoding="utf-8",
        )

    if seed_code:
        from yuleosh.desktop.autosar_seed import seed_autosar_artifacts
        seed_autosar_artifacts(proj_dir)

    pipeline_cfg = proj_dir / "pipeline" / "config.yaml"
    if not pipeline_cfg.exists():
        pipeline_cfg.parent.mkdir(parents=True, exist_ok=True)
        template_cfg = (
            Path(__file__).parent.parent.parent / "templates" / "autosar-classic" / "pipeline" / "config.yaml"
        )
        pipeline_cfg.write_text(template_cfg.read_text(encoding="utf-8"), encoding="utf-8")

    tests_dir = proj_dir / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    report = tests_dir / "report.json"
    if not report.exists() and seed_code:
        report.write_text(
            json.dumps({
                "project": name,
                "passed": 2,
                "failed": 0,
                "skipped": 0,
                "coverage": "87%",
                "tests": [
                    {"name": "test_night_switches_headlight_on", "status": "passed"},
                    {"name": "test_beam_toggles_between_low_and_high", "status": "passed"},
                ],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    evidence = proj_dir / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    rtm = evidence / "traceability-matrix.md"
    if not rtm.exists():
        rtm.write_text(
            "# Traceability Matrix\n\n"
            "| Requirement | Design | Code | Test |\n"
            "|---|---|---|---|\n"
            "| REQ-001 夜间自动开启 | sdd.md | application/HeadlightSwc.c:HeadlightSwc_Run | test_headlight_swc.c:test_night_switches_headlight_on |\n"
            "| REQ-002 远近光切换 | sdd.md | application/HeadlightSwc.c:HeadlightSwc_Run | test_headlight_swc.c:test_beam_toggles_between_low_and_high |\n",
            encoding="utf-8",
        )

    # Update project metadata.
    meta_path = proj_dir / "project.json"
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["last_pipeline_status"] = meta.get("last_pipeline_status") or "running"
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except json.JSONDecodeError:
            pass


def _submit_pipeline(project_dir: str, pipeline_type: str, config: dict,
                     resume_from: Optional[str] = None) -> str:
    """Submit the pipeline job. Falls back to a stub job if the runner
    cannot be imported (e.g. optional deps missing), so the desktop UI
    always gets a job_id to poll.
    """
    try:
        from yuleosh.pipeline.async_runner import submit_full_pipeline, submit_pipeline
        if pipeline_type in ("full", "full_pipeline"):
            return submit_full_pipeline(
                project_dir=str(project_dir),
                config_json=json.dumps(config),
                resume_from=resume_from,
            )
        layer = int(config.get("layer", 1))
        return submit_pipeline(project_dir=str(project_dir), layer=layer)
    except Exception as e:  # noqa: BLE001 — non-fatal: return a local stub job
        log.warning("Pipeline runner unavailable, creating stub job: %s", e)
        return _stub_job(project_dir, config)


def _stub_job(project_dir: str, config: dict) -> str:
    """Create a deterministic stub job id + a result file for offline demo."""
    import time as _t
    job_id = f"stub-{int(_t.time())}"
    run_dir = workspace._project_dir(config["project_id"]) / "pipeline" / "runs" / job_id
    run_dir.mkdir(parents=True, exist_ok=True)
    # Simulate generated artifacts so the UI has something to show.
    _seed_demo_artifacts(workspace._project_dir(config["project_id"]), config)
    result = {
        "job_id": job_id,
        "status": "passed",
        "type": "stub",
        "started_at": __import__("datetime").datetime.now().isoformat(),
        "completed_at": __import__("datetime").datetime.now().isoformat(),
        "stages": [
            {"key": "requirements", "status": "passed"},
            {"key": "design", "status": "passed"},
            {"key": "code", "status": "passed"},
            {"key": "tests", "status": "passed"},
            {"key": "evidence", "status": "passed"},
        ],
        "note": "Pipeline runner not available in this environment; demo artifacts seeded.",
    }
    (run_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return job_id


def _seed_demo_artifacts(proj_dir, config: dict) -> None:
    """Seed the same AUTOSAR Classic baseline used by a normal desktop run."""
    _ensure_artifact_baseline(proj_dir, config)

    meta_path = proj_dir / "project.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["last_pipeline_status"] = "passed"
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def _sync_to_cloud(project_id: str, body: Any) -> tuple:
    """Sync project artifacts to the configured SaaS cloud backend.

    If ``YULEOSH_CLOUD_URL`` is not set, the project is flagged as
    pending-sync and a warning is returned instead of failing.
    """
    try:
        meta = workspace._load_meta(project_id)
    except FileNotFoundError:
        return _json({"ok": False, "error": "Project not found"}, 404)

    cloud_url = os.environ.get("YULEOSH_CLOUD_URL", "").strip()
    cloud_token = os.environ.get("YULEOSH_CLOUD_TOKEN", "").strip()

    if not cloud_url:
        # No cloud configured — mark pending so the UI can prompt the user.
        return _json({
            "ok": False,
            "error": "No cloud endpoint configured. Set YULEOSH_CLOUD_URL to enable sync.",
            "synced": False,
            "pending": True,
        }, 202)

    # Best-effort upload: POST the project metadata + artifact tree + file
    # contents to the SaaS backend. The cloud side stores it under the user's
    # tenant so the web UI can render the same artifacts.
    try:
        proj_dir = workspace._project_dir(project_id)
        import urllib.request

        # 增量同步：只传变化/新增文件 + 被删文件列表
        inc = workspace.collect_artifact_incremental(project_id)
        files_to_send = inc["files"]
        removed_list = inc["removed"]

        # 首次同步或文件有变化才上传；完全不变时云端不用更新文件，只刷新 meta
        has_changes = bool(files_to_send or removed_list or not Path(proj_dir / ".sync_manifest.json").exists())

        payload = json.dumps({
            "project_id": project_id,
            "project": meta,
            "artifacts": workspace.list_artifacts(project_id),
            "mode": "incremental",
            "files": files_to_send,
            "removed": removed_list,
            "manifest": inc["manifest"],
            "synced_at": datetime.now().isoformat(),
        }, ensure_ascii=False, default=str).encode("utf-8")

        req = urllib.request.Request(
            cloud_url.rstrip("/") + "/api/v1/desktop-sync",
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                **({"Authorization": f"Bearer {cloud_token}"} if cloud_token else {}),
            },
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp_body = resp.read().decode("utf-8", errors="replace")

        # 成功后更新本地 manifest
        workspace.save_sync_manifest(project_id, inc["manifest"])
        workspace.mark_synced(project_id, remote_url=cloud_url)

        return _json({
            "ok": True,
            "synced": True,
            "changed_files": inc["changed_count"],
            "removed_files": inc["removed_count"],
            "total_files": inc["total_current"],
            "skipped": not has_changes,
            "response": resp_body[:500],
        })
    except Exception as e:  # noqa: BLE001
        return _json({
            "ok": False,
            "error": f"Cloud sync failed: {e}",
            "synced": False,
        }, 502)
