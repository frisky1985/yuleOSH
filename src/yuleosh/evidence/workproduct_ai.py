#!/usr/bin/env python3

# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Detailed AI candidate generation with persisted, non-approving provenance."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone

from yuleosh.evidence.workproduct_service import (
    _substantive_length,
    _typed_content_checks,
)
from yuleosh.llm.client import LLMClient, resolve_config


SUPPORTED_KINDS = {"Requirement", "DesignItem", "CodeChange", "TestCase"}
TASK_TYPES = {
    "Requirement": "architecture_design",
    "DesignItem": "architecture_design",
    "CodeChange": "code_generation",
    "TestCase": "test_generation",
}
REQUIRED_SECTIONS = {
    "Requirement": ("需求陈述", "需求理由", "约束条件", "验收准则", "追溯与依赖"),
    "DesignItem": ("设计概述", "接口定义", "数据与控制流", "异常处理", "需求覆盖"),
    "CodeChange": ("变更说明", "实现细节", "接口与数据影响", "异常处理", "验证方案", "需求覆盖"),
    "TestCase": ("前置条件", "测试步骤", "预期结果", "追溯信息", "测试数据", "异常与清理"),
}
SECTION_ALTERNATIVES = {"DesignItem": (("设计约束", "验证考虑"),)}
SYSTEM_PROMPT = (
    "你是 ASPICE 证据候选编制器。只输出完整详实Markdown，禁止摘要/略/待定，"
    "禁止编造已执行测试、批准、工具输出、合规结论。候选只是 DRAFT，不得声明已评审、"
    "已批准、已基线化或已真实执行。必须保留输入中的可追溯 ID，并写出可判定验收准则"
    "或测试动作及预期。不要输出 Markdown 之外的解释性前言或结语。"
)

_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_OUTER_FENCE_RE = re.compile(
    r"\A```(?:markdown)?[\t ]*\r?\n(.*?)\r?\n```[\t ]*\Z",
    re.IGNORECASE | re.DOTALL,
)
_STATUS_LINE_RE = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:\*\*|__)?\s*"
    r"(?P<label>状态|审批状态|审核状态|批准状态|评审状态|执行状态|测试状态|合规状态|"
    r"评审结论|审批结论|审核结论|测试结论|执行结果|测试结果|测试执行结果|审批结果|合规结论)"
    r"\s*(?:\*\*|__)?\s*[:：]\s*(?:\*\*|__)?\s*"
    r"(?P<value>APPROVED|PASS|PASSED|EXECUTED|BASELINED|READY_FOR_REVIEW|MACHINE_CHECKED|"
    r"REJECTED|COMPLIANT|已批准|已执行|通过|已通过|执行通过|成功)"
    r"\s*(?:\*\*|__)?\s*$",
    re.IGNORECASE,
)
_METADATA_SECTIONS = {
    "元数据", "候选元数据", "生成元数据", "文档元数据", "基本信息", "文档信息",
    "metadata", "candidatemetadata", "documentmetadata",
}
_EXPECTATION_SECTIONS = {
    "预期结果", "总体预期结果", "每步预期结果", "测试步骤", "具体测试步骤",
    "验收准则", "验收标准", "验收条件", "验证方案", "验证考虑", "验证说明",
    "测试与验证", "expectedresults", "teststeps", "acceptancecriteria",
    "verification", "verificationconsiderations",
}
_NARRATIVE_CLAIM_RES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(?:本需求|本设计|本候选|本文档|该需求|该设计)?\s*(?:已经|已)(?:获得|获|审批|评审)?批准",
        r"(?:本需求|本设计|本候选|本文档|该需求|该设计)?\s*(?:已经|已)(?:审批|评审)通过",
        r"(?:测试|用例)\s*(?:已经|已)(?:完成)?\s*执行",
        r"已执行(?:了)?(?:全部|相关)?测试",
        r"(?:已经|已)\s*(?:符合|满足|通过)\s*(?:ASPICE|Automotive\s+SPICE)",
        r"ASPICE[^。\n]{0,20}(?:合规|认证)[^。\n]{0,10}(?:已通过|已达成|已符合)",
        r"(?:真实|实际)?工具输出\s*(?:如下|显示|为)?\s*[:：]?\s*(?:PASS|通过|成功)",
        r"\b(?:has\s+been|was|is)\s+approved\b",
        r"\btests?\s+(?:have|has)\s+(?:been\s+)?executed\b",
        r"(?:本次\s*)?(?:测试|用例)\s*(?:执行\s*)?(?:的\s*)?(?:结果|结论)\s*(?:为|是|[:：=])?\s*(?:PASS|PASSED|通过|成功)",
        r"(?:所有|全部)\s*(?:测试|用例)\s*(?:均|都|均已|都已|已经|已)?\s*(?:执行)?\s*(?:通过|PASS|PASSED|成功)",
        r"(?:已|已经)?\s*通过了?\s*(?:所有|全部)\s*(?:测试|用例)",
        r"\b(?:the\s+)?test(?:\s+execution)?\s+(?:result|conclusion)\s*(?:is|was|=|:)\s*(?:pass|passed|success|successful)\b",
        r"\b(?:the\s+)?(?:result|conclusion)\s+of\s+(?:all\s+)?(?:tests|test cases)\s+(?:is|was)\s+(?:pass|passed|success|successful)\b",
        r"\ball\s+(?:tests|test cases)\s+(?:(?:have|has)\s+|(?:were|are)\s+)?(?:(?:all|already)\s+)?(?:passed|succeeded|(?:executed\s+)?successful(?:ly)?)\b",
        r"\bpassed\s+all\s+(?:tests|test cases)\b",
        r"\b(?:is|are)\s+ASPICE\s+compliant\b",
    )
)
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
            raise CandidateGenerationError(
                f"Unverified Markdown table status is not allowed: {line.strip()!r}"
            )


_EXPLANATION_RE = re.compile(
    r"^(?:以下是|以下为|上面是|以上是|本文档由|该文档由|希望(?:这|以上)|"
    r"如需(?:进一步|调整|补充)|如果需要|如果你需要|我可以继续|我已根据|"
    r"以上内容为|以上内容是|这份(?:文档|候选)|here\s+is|sure\b|i\s+have\s+generated)",
    re.IGNORECASE,
)


class CandidateGenerationError(RuntimeError):
    """Raised when a model cannot produce a complete, safe candidate."""


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(value, label: str) -> str:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be finite, canonical JSON-serializable data") from exc


def _traceable_ids(value) -> set[str]:
    found: set[str] = set()

    def visit(item, key=None):
        if isinstance(item, dict):
            for child_key, child in item.items():
                visit(child, child_key)
        elif isinstance(item, (list, tuple)):
            for child in item:
                visit(child)
        elif (
            isinstance(item, str)
            and item.strip()
            and isinstance(key, str)
            and (key.casefold() == "id" or key.casefold().endswith("_id"))
        ):
            found.add(item)

    visit(value)
    return found


def _build_prompt(kind: str, title: str, context_json: str, trace_ids: set[str]) -> str:
    required = list(REQUIRED_SECTIONS[kind])
    alternatives = SECTION_ALTERNATIVES.get(kind, ())
    alternative_text = "；".join(
        "或".join(options) for options in alternatives
    )
    if alternative_text:
        required.append(alternative_text)
    return (
        f"请生成类型为 {kind}、标题为 {title} 的 ASPICE 候选工作产品。\n"
        "输出完整详实Markdown，禁止摘要/略/待定，禁止编造已执行测试、批准、工具输出、合规结论。\n"
        "正文不得少于 1200 字符，有效中文内容必须占主体，不得重复占位词凑长。"
        "所有章节都要有实质内容；Requirement 至少两条可判定验收准则，"
        "TestCase 至少两个具体测试动作及对应预期，不得把预期写成已执行事实。\n"
        f"必需章节：{'、'.join(required)}。\n"
        "可追溯 ID（必须原样保留并用于追溯，禁止编造不存在的 ID）："
        f"{json.dumps(sorted(trace_ids), ensure_ascii=False)}\n"
        "完整canonical JSON上下文（不得截断、省略或改写其中的事实）：\n"
        f"{context_json}"
    )


def _call_model(prompt, system_prompt, task_type):
    """Call the unified client with one resolved configuration and safe provenance."""
    config = resolve_config(prompt, system_prompt, task_type, None)
    try:
        response = LLMClient.call_sync(
            prompt=prompt,
            system_prompt=system_prompt,
            task_type=task_type,
            config=config,
        )
    except RuntimeError as exc:
        raise CandidateGenerationError(str(exc)) from exc
    if isinstance(response, dict):
        response = dict(response)
        if not response.get("provider"):
            response["provider"] = config.provider
        if not response.get("model"):
            response["model"] = config.model
    return response


def _response_value(response, name, default=None):
    if isinstance(response, dict):
        return response.get(name, default)
    return getattr(response, name, default)


def _response_error(response) -> str:
    error = _response_value(response, "error")
    return str(error) if error else ""


def _response_usage(response) -> dict:
    usage = _response_value(response, "usage")
    if usage is None:
        usage = _response_value(response, "token_usage")
    if usage is None:
        return {}
    if not isinstance(usage, dict):
        try:
            usage = dict(usage)
        except (TypeError, ValueError) as exc:
            raise CandidateGenerationError("Model token usage must be a mapping") from exc
    try:
        json.dumps(usage, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise CandidateGenerationError("Model token usage is not JSON serializable") from exc
    return copy.deepcopy(usage)


def _unwrap_markdown(raw: str) -> str:
    text = raw.strip()
    match = _OUTER_FENCE_RE.fullmatch(text)
    if match is not None:
        text = match.group(1).strip()
    elif text.startswith("```") or text.endswith("```"):
        raise CandidateGenerationError("Malformed or non-exclusive outer Markdown fence")
    if not text:
        raise CandidateGenerationError("Model returned empty content")
    return text


def _section_key(heading) -> str:
    return re.sub(r"[\s_]+", "", heading or "").casefold()


def _is_expected_pass_status(heading, line: str) -> bool:
    match = _STATUS_LINE_RE.fullmatch(line)
    return bool(
        match
        and _section_key(heading) in _EXPECTATION_SECTIONS
        and match.group("value").casefold() in {"pass", "passed", "通过"}
    )


def _is_explicit_expectation(line: str, start: int) -> bool:
    prefix = re.split(r"[。；;]", line[:start])[-1]
    return re.search(
        r"(?:预期|期望|expected|should|shall|应)\s*[:：]?\s*[^。；;]{0,40}$",
        prefix,
        re.IGNORECASE,
    ) is not None


def _reject_narrative_claims(text: str) -> None:
    heading = None
    for line in text.splitlines():
        heading_match = _HEADING_RE.fullmatch(line)
        if heading_match is not None:
            heading = heading_match.group(2).strip()
        if _is_expected_pass_status(heading, line):
            continue
        for pattern in _NARRATIVE_CLAIM_RES:
            for match in pattern.finditer(line):
                if _is_explicit_expectation(line, match.start()):
                    continue
                raise CandidateGenerationError(
                    f"Unverified narrative claim is not allowed: {match.group(0)!r}"
                )


def _clean_metadata_status_lines(text: str) -> tuple[str, int]:
    removed = 0
    retained = []
    heading = None
    level = 0
    entered_body = False
    for line in text.splitlines():
        heading_match = _HEADING_RE.fullmatch(line)
        if heading_match is not None:
            heading = heading_match.group(2).strip()
            level = len(heading_match.group(1))
            if level > 1:
                entered_body = True
            retained.append(line)
            continue
        status = _STATUS_LINE_RE.fullmatch(line)
        if status is None or _is_expected_pass_status(heading, line):
            retained.append(line)
            continue
        top_or_metadata = (
            heading is None
            or (level == 1 and not entered_body)
            or _section_key(heading) in _METADATA_SECTIONS
        )
        if not top_or_metadata:
            raise CandidateGenerationError(
                f"Unverified actual status outside metadata is not allowed: {line.strip()!r}"
            )
        removed += 1
    return "\n".join(retained).strip(), removed


def _markdown_sections(document: str) -> list[tuple[str, str, int]]:
    sections: list[tuple[str, list[str], int]] = []
    current: tuple[str, list[str], int] | None = None
    for line in document.splitlines():
        match = _HEADING_RE.fullmatch(line)
        if match is not None:
            current = (match.group(2).strip(), [], len(match.group(1)))
            sections.append(current)
        elif current is not None:
            current[1].append(line)
    return [(heading, "\n".join(lines), level) for heading, lines, level in sections]


def _is_repetitive(document: str) -> bool:
    lines = [line.strip() for line in document.splitlines() if len(line.strip()) >= 20]
    if any(count >= 3 for count in Counter(lines).values()):
        return True
    compact = re.sub(r"[\s#*`_>|：:，。；、,.!?！？()（）\-\[\]]+", "", document)
    if len(compact) < 64:
        return False
    width = 16
    windows = Counter(compact[index:index + width] for index in range(len(compact) - width + 1))
    if not windows:
        return False
    repetitions = max(windows.values())
    return repetitions >= 8 and repetitions * width >= len(compact) * 0.08


def _validate_detail(kind: str, document: str) -> None:
    if len(document) < 1200:
        raise CandidateGenerationError("Candidate Markdown must contain at least 1200 characters")
    first_nonempty = next((line for line in document.splitlines() if line.strip()), "")
    if _HEADING_RE.fullmatch(first_nonempty) is None:
        raise CandidateGenerationError("Explanatory non-Markdown prefix is not allowed")
    last_nonempty = next((line for line in reversed(document.splitlines()) if line.strip()), "")
    if _EXPLANATION_RE.search(last_nonempty.strip()):
        raise CandidateGenerationError("Explanatory non-Markdown suffix is not allowed")

    sections = _markdown_sections(document)
    by_heading: dict[str, list[str]] = {}
    for index, (heading, body, level) in enumerate(sections):
        by_heading.setdefault(heading, []).append(body)
        if index == 0 and level == 1:
            continue
        if _substantive_length(body) == 0:
            raise CandidateGenerationError(f"Section {heading!r} is empty or placeholder-only")

    required = list(REQUIRED_SECTIONS[kind])
    for heading in required:
        bodies = by_heading.get(heading)
        if not bodies:
            raise CandidateGenerationError(f"Required section {heading!r} is missing")
        if len(bodies) != 1:
            raise CandidateGenerationError(f"Required section {heading!r} must be unique")
        if _substantive_length(bodies[0]) < 40:
            raise CandidateGenerationError(f"Required section {heading!r} lacks substantive detail")
    for alternatives in SECTION_ALTERNATIVES.get(kind, ()):
        if not any(
            len(by_heading.get(heading, [])) == 1
            and _substantive_length(by_heading[heading][0]) >= 40
            for heading in alternatives
        ):
            raise CandidateGenerationError(
                f"One substantive section is required from {alternatives!r}"
            )

    chinese = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", document))
    latin = len(re.findall(r"[A-Za-z]", document))
    non_space = len(re.sub(r"\s", "", document))
    if chinese < 400 or chinese < latin or chinese / max(non_space, 1) < 0.4:
        raise CandidateGenerationError("Substantive Chinese content must form the candidate body")
    if _is_repetitive(document):
        raise CandidateGenerationError("Repeated filler cannot be used to reach the detail threshold")

    checks = _typed_content_checks(kind, document)
    blocking = [
        check for check in checks
        if check["status"] != "PASS" and check["severity"] == "blocking"
    ]
    if blocking:
        details = "; ".join(check["message"] for check in blocking)
        raise CandidateGenerationError(f"Candidate failed typed detail checks: {details}")


def _prepare_links(service, kind: str, links) -> list[dict]:
    if links is None:
        return []
    if not isinstance(links, list):
        raise ValueError("links must be a list")
    prepared = []
    for link in links:
        if not isinstance(link, dict):
            raise ValueError("link must be an object")
        edge = copy.deepcopy(link)
        target_id = edge.get("target_id")
        if not isinstance(target_id, str):
            raise ValueError("target_id must be a string")
        target = service.store.load(target_id)
        edge.setdefault("target_revision", target["revision"])
        edge.setdefault("target_content_sha256", target["content_sha256"])
        prepared.append(edge)
    service._validate_links({"id": None, "type": kind}, prepared)
    return prepared


def generate_candidate(
    service,
    kind,
    title,
    context,
    actor="ai-agent",
    links=None,
    fields=None,
):
    """Generate and persist one detailed DRAFT candidate, never an approval or run."""
    if not isinstance(kind, str) or kind not in SUPPORTED_KINDS:
        raise ValueError(f"unsupported AI candidate kind: {kind!r}")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title must be a non-empty string")
    title = title.strip()
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("actor must be a non-empty string")
    if fields is not None and not isinstance(fields, dict):
        raise ValueError("fields must be a mapping")
    context_json = _canonical_json(context, "context")
    if fields is not None:
        _canonical_json(fields, "fields")
    prepared_links = _prepare_links(service, kind, links)
    trace_ids = _traceable_ids(context)
    for link in prepared_links:
        trace_ids.add(link["target_id"])

    task_type = TASK_TYPES[kind]
    prompt = _build_prompt(kind, title, context_json, trace_ids)
    try:
        response = _call_model(
            prompt=prompt,
            system_prompt=SYSTEM_PROMPT,
            task_type=task_type,
        )
    except CandidateGenerationError:
        raise
    except RuntimeError as exc:
        raise CandidateGenerationError(str(exc)) from exc
    error = _response_error(response)
    if error:
        raise CandidateGenerationError(f"Model returned an error: {error}")
    content = _response_value(response, "content")
    if not isinstance(content, str) or not content.strip():
        raise CandidateGenerationError("Model returned empty content")

    candidate = _unwrap_markdown(content)
    candidate, removed = _clean_metadata_status_lines(candidate)
    _reject_status_table_claims(candidate)
    _reject_narrative_claims(candidate)
    _validate_detail(kind, candidate)

    provider = _response_value(response, "provider")
    model = _response_value(response, "model")
    if not provider or not model:
        config = resolve_config(prompt, SYSTEM_PROMPT, task_type, None)
        provider = provider or config.provider
        model = model or config.model
    generation = {
        "provider": str(provider),
        "model": str(model),
        "task_type": task_type,
        "prompt_sha256": _sha256(prompt),
        "output_sha256": _sha256(content),
        "candidate_sha256": _sha256(candidate),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "token_usage": _response_usage(response),
        "removed_unverified_claims": removed,
    }
    return service.create(
        kind,
        title,
        candidate,
        actor=actor.strip(),
        origin="AI",
        generation=generation,
        fields=copy.deepcopy(fields) if fields is not None else None,
        links=prepared_links,
    )
