# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Provenance-preserving AI drafting for governed work products."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from typing import Any

from yuleosh.evidence.workproduct_service import (
    AI_DOCUMENT_TYPES,
    DOCUMENT_SECTIONS,
    WorkProductService,
    machine_findings,
)
from yuleosh.evidence.workproduct_store import _actor_id, _canonical, _now


class AIGenerationError(ValueError):
    pass


_FORGED_PATTERNS = (
    re.compile(r"^\s*(?:status|状态)\s*[:：]\s*(?:APPROVED|BASELINED|批准|已通过)", re.IGNORECASE),
    re.compile(r"^\s*(?:审批|评审)(?:结论|结果)?\s*[:：]?\s*(?:通过|APPROVED)", re.IGNORECASE),
    re.compile(r"^\s*(?:测试)?执行结果\s*[:：]\s*(?:PASS|通过|成功)", re.IGNORECASE),
    re.compile(r"^\s*(?:test\s+)?run\s+(?:status|result)\s*[:：]\s*PASS", re.IGNORECASE),
    re.compile(r"^\s*(?:exit_code|退出码)\s*[:：]\s*0\s*$", re.IGNORECASE),
    re.compile(r"(?:已批准|已经批准|批准人\s*[:：]|审批通过|评审通过|已基线化)"),
    re.compile(r"^\s*approved\s+by\s+", re.IGNORECASE),
    re.compile(r"(?:测试|检验)(?:已经|已)执行.*(?:PASS|通过|成功)", re.IGNORECASE),
)


def _has_fabricated_governance(content: str) -> bool:
    for line in content.splitlines():
        # Expected results are definition content, not claims that a process ran.
        if re.search(r"预期结果|expected\s+result", line, re.IGNORECASE):
            continue
        if any(pattern.search(line) for pattern in _FORGED_PATTERNS):
            return True
    return False


_OUTER_FENCE_RE = re.compile(
    r"\A```(?:markdown|md)?[\t ]*\r?\n(.*?)\r?\n```[\t ]*\Z", re.IGNORECASE | re.DOTALL,
)
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")

# REQ-WP-151/P3：AI 候选不得出现未经人工确认的状态结论，表格同样适用。
_TABLE_STATUS_LABELS = {
    "状态", "审批状态", "审核状态", "批准状态", "评审状态", "执行状态", "测试状态",
    "合规状态", "评审结论", "审批结论", "审核结论", "测试结论", "执行结果",
    "测试结果", "测试执行结果", "审批结果", "合规结论",
}
_TABLE_STATUS_VALUES = {
    "approved", "pass", "passed", "executed", "baselined", "ready_for_review",
    "machine_checked", "rejected", "compliant", "已批准", "已执行", "通过", "已通过",
    "执行通过", "成功",
}


def _unwrap_markdown(raw: str) -> str:
    """剥离模型额外包裹的 Markdown 围栏；残缺围栏视为不可用输出。"""
    text = raw.strip()
    match = _OUTER_FENCE_RE.fullmatch(text)
    if match is not None:
        text = match.group(1).strip()
    elif text.startswith("```") or text.endswith("```"):
        raise AIGenerationError("Malformed or non-exclusive outer Markdown fence")
    if not text:
        raise AIGenerationError("Model returned empty content")
    return text


def _is_repetitive(text: str) -> bool:
    """重复填充不能用来凑详实度（旧版同等校验的重建）。"""
    lines = [line.strip() for line in text.splitlines() if len(line.strip()) >= 20]
    if any(count >= 3 for count in Counter(lines).values()):
        return True
    compact = re.sub(r"[\s#*`_>|：:，。；、,.!?！？()（）\-\[\]]+", "", text)
    if len(compact) < 64:
        return False
    width = 16
    windows = Counter(compact[index:index + width] for index in range(len(compact) - width + 1))
    repetitions = max(windows.values()) if windows else 0
    return repetitions >= 8 and repetitions * width >= len(compact) * 0.08


def _normalized_table_cell(value: str) -> str:
    value = value.strip()
    for marker in ("**", "__", "`", "*"):
        if value.startswith(marker) and value.endswith(marker) and len(value) >= 2 * len(marker):
            value = value[len(marker):-len(marker)].strip()
    return re.sub(r"\s+", "", value).casefold()


def _reject_status_table_claims(text: str) -> None:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) == 1:
            assignment = re.fullmatch(r"(.+?)\s*[:=]\s*(.+?)", cells[0])
            if assignment is None:
                continue
            label, value = assignment.groups()
        else:
            label = cells[0].rstrip("=:")
            value = cells[1]
            if value.strip() in {"", "=", ":"} and len(cells) > 2:
                value = cells[2]
            value = value.lstrip("=:")
        if (
            _normalized_table_cell(label) in _TABLE_STATUS_LABELS
            and _normalized_table_cell(value) in _TABLE_STATUS_VALUES
        ):
            raise AIGenerationError(
                f"Unverified Markdown table status is not allowed: {line.strip()!r}"
            )


def _sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        match = _HEADING_RE.fullmatch(line)
        if match is not None:
            current = sections.setdefault(match.group(2).strip(), [])
        elif current is not None:
            current.append(line)
    return sections


def _validate_detail(kind: str, text: str) -> None:
    """章节唯一性、单章节实义长度、中文主体与重复填充校验。"""
    first_nonempty = next((line for line in text.splitlines() if line.strip()), "")
    if _HEADING_RE.fullmatch(first_nonempty) is None:
        raise AIGenerationError("Explanatory non-Markdown prefix is not allowed")
    sections = _sections(text)
    for heading in DOCUMENT_SECTIONS[kind]:
        bodies = [body for name, body in sections.items() if heading in name]
        if len(bodies) != 1:
            raise AIGenerationError(
                f"Required section {heading!r} must appear exactly once"
            )
        if len(re.sub(r"\s+", "", "\n".join(bodies[0]))) < 40:
            raise AIGenerationError(f"Required section {heading!r} lacks substantive detail")
    chinese = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    non_space = len(re.sub(r"\s", "", text))
    if chinese < 400 or chinese < latin or chinese / max(non_space, 1) < 0.4:
        raise AIGenerationError("Substantive Chinese content must form the candidate body")
    if _is_repetitive(text):
        raise AIGenerationError("Repeated filler cannot be used to reach the detail threshold")


class WorkProductAI:
    def __init__(self, service: WorkProductService, llm_client: Any = None):
        self.service = service
        if llm_client is None:
            from yuleosh.llm import LLMClient
            llm_client = LLMClient
        self.llm_client = llm_client

    async def generate(self, object_type: str, data: dict[str, Any] | None = None,
                       actor: dict | None = None) -> dict:
        # REQ-WP-150/151：AI 只起草四类材料。评审结论属于人类职责，
        # 因此 Review 类型在此被显式拒绝，而不是生成后再拦截。
        if object_type not in AI_DOCUMENT_TYPES:
            raise AIGenerationError(
                "AI drafting supports Requirement, DesignItem, CodeChange and TestCase only; "
                "review conclusions must be produced by an attributable human reviewer"
            )
        data = dict(data or {})
        object_id = str(data.get("object_id") or "").strip()
        expected_revision = data.get("expected_revision")
        current = self.service.get(object_id) if object_id else None
        if current is not None:
            if current["object_type"] != object_type:
                raise AIGenerationError("object_id has a different object type")
            if expected_revision is None:
                raise AIGenerationError("expected_revision is required for candidate revisions")
        title = str(data.get("title") or (current or {}).get("title") or object_type)
        context = data.get("context") if "context" in data else {
            k: v for k, v in data.items() if k not in ("object_id", "expected_revision", "title")
        }
        prompt = (
            f"请为 {object_type}《{title}》生成详实、可审查、可验证的 Markdown 工程文档。\n"
            f"必须包含以下类型章节：{', '.join(DOCUMENT_SECTIONS[object_type])}。\n"
            "正文至少 2200 个非空白字符；提供具体接口、输入输出、约束、异常路径、验收证据和双向追踪考虑。\n"
            "不得声称已经人工批准、已经基线化或已经执行测试，不得伪造 PASS、退出码、评审人或执行记录。\n"
            "测试定义中的‘预期结果：PASS’可以保留，因为它不是实际执行声明。只输出候选 Markdown，不输出模板占位符。\n"
            f"项目上下文：\n{json.dumps(context, ensure_ascii=False, sort_keys=True, default=str)}"
        )
        system_prompt = (
            "你是汽车软件工程文档起草助手。只生成供人类复核的候选内容；"
            "机器发现不是批准，AI 不得伪造审批、合规认证或真实测试执行。输出详实 Markdown，禁止模板兜底。"
        )
        started = time.monotonic()
        try:
            response = await self.llm_client.call(
                prompt=prompt, system_prompt=system_prompt, task_type="architecture_design",
            )
        except Exception as exc:
            raise AIGenerationError(f"LLM call failed: {exc}") from exc
        duration = time.monotonic() - started
        if response is None:
            raise AIGenerationError("No model response")
        error = getattr(response, "error", None)
        content = getattr(response, "content", None)
        provider = str(getattr(response, "provider", "") or "")
        model = str(getattr(response, "model", "") or "")
        if error or not provider or not model or not isinstance(content, str) or not content.strip():
            raise AIGenerationError(f"No usable model content: {error or 'empty response/model identity'}")
        raw_output = content
        # 校验链：先剥离围栏，再做状态声明、章节实义度、重复填充与机器校验。
        content = _unwrap_markdown(raw_output)
        _reject_status_table_claims(content)
        if _has_fabricated_governance(content):
            raise AIGenerationError("Model output contains fabricated approval or execution claims")
        _validate_detail(object_type, content)
        candidate = {
            "object_type": object_type, "title": title, "content": content,
            "metadata": dict((current or {}).get("metadata") or {}),
            "steps": (current or {}).get("steps"),
        }
        findings = machine_findings(candidate)
        if findings:
            raise AIGenerationError(json.dumps({
                "message": "Generated candidate failed machine validation; no fallback was written",
                "findings": findings,
            }, ensure_ascii=False))
        provenance = {
            "provider": provider, "model": model,
            "prompt": prompt, "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            "system_prompt": system_prompt,
            "system_prompt_sha256": hashlib.sha256(system_prompt.encode()).hexdigest(),
            "context": context, "context_sha256": hashlib.sha256(_canonical(context)).hexdigest(),
            "raw_output": raw_output,
            "raw_output_sha256": hashlib.sha256(raw_output.encode()).hexdigest(),
            "candidate_content_sha256": hashlib.sha256(content.encode()).hexdigest(),
            "token_usage": dict(getattr(response, "token_usage", {}) or {}),
            "cost": getattr(response, "cost", 0.0),
            "duration_s": getattr(response, "duration_s", None) or duration,
            "generated_by": _actor_id(actor), "generated_at": _now(),
            "human_approval_required": True,
        }
        metadata = dict((current or {}).get("metadata") or {})
        metadata.update(dict(data.get("metadata") or {}))
        metadata["ai_provenance"] = provenance
        if current is None:
            return self.service.create(object_type, {
                "title": title, "content": content, "metadata": metadata,
            }, actor=actor, status="AI_DRAFT")
        return self.service.update(object_id, {
            "title": title, "content": content, "metadata": metadata,
        }, int(expected_revision), actor=actor)
