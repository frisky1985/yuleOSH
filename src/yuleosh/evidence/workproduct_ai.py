# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Detailed AI work-product candidates with immutable generation provenance."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from yuleosh.llm.client import LLMClient, resolve_config

from .workproduct_service import (
    DETAILED_KINDS,
    REQUIRED_SECTIONS,
    WorkProductService,
)


class AIGenerationError(RuntimeError):
    """The model failed or returned content unsuitable for a candidate."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class WorkProductAI:
    TASK_TYPES = {
        "Requirement": "spec_review",
        "DesignItem": "architecture_design",
        "CodeChange": "code_generation",
        "TestCase": "test_generation",
    }

    def __init__(self, project_id: str, client: Any = None):
        self.service = WorkProductService(project_id)
        self.client = client or LLMClient

    @staticmethod
    def _normalized_output(raw: str) -> str:
        text = raw.strip()
        match = re.fullmatch(r"```(?:markdown|md)?\s*\n([\s\S]*?)\n```", text, re.IGNORECASE)
        return (match.group(1) if match else text).strip() + "\n"

    def _prompts(self, kind: str, title: str, context: str) -> tuple[str, str]:
        sections = "、".join(REQUIRED_SECTIONS[kind])
        system = (
            "你是汽车嵌入式工程文档编制助手。输出必须是详实、可检查、可执行的 Markdown 候选文档，"
            "不是草稿、提纲或摘要。不得声称已经人工批准、合规放行或真实测试通过；"
            "不得编造执行日志、签名、认证或项目事实。预期结果可以描述 PASS 判定条件，但这不是执行证据。"
        )
        prompt = f"""请基于以下项目上下文编制一份《{title}》（类型：{kind}）的完整候选文档。

项目上下文：
{context}

硬性要求：
1. 正文至少 2200 个非空白字符，展开到可独立评审和实施的细颗粒度，不得用重复句子凑长度。
2. 必须逐一包含这些二级章节：{sections}。
3. 每章明确输入、处理、输出、约束、接口/数据、异常边界、责任与可核验证据；引用上下文没有的假设必须标注为“待人工确认假设”，不得伪造事实。
4. 对每条功能或设计给出标识、触发条件、正常流程、异常流程、验收方法和相关依赖。
5. TestCase 至少给出 3 个编号步骤，每步单独写“动作：”和“预期：”，预期必须可观察、可判定。
6. 最终合规性由人类评审者判断。只输出 Markdown 正文，不输出自我评价或审批结论。
"""
        return prompt, system

    async def generate(
        self, kind: str, title: str, context: str, actor: str = "local",
        object_id: str | None = None, expected_revision: int | None = None,
    ) -> dict[str, Any]:
        if kind not in DETAILED_KINDS:
            raise ValueError("AI detailed generation supports Requirement, DesignItem, CodeChange, and TestCase")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title is required")
        if not isinstance(context, str) or not context.strip():
            raise ValueError("Project context is required for detailed generation")
        existing = None
        if object_id is not None:
            if expected_revision is None:
                raise ValueError("expected_revision is required when generating a new candidate revision")
            existing = self.service.store.get(object_id)
            if existing["kind"] != kind:
                raise ValueError("Existing work-product kind does not match generation kind")
        elif expected_revision is not None:
            raise ValueError("object_id is required with expected_revision")

        prompt, system_prompt = self._prompts(kind, title.strip(), context.strip())
        task_type = self.TASK_TYPES[kind]
        resolved = resolve_config(prompt, system_prompt, task_type, None)
        config = replace(
            resolved, fallback_enabled=False, rag_enabled=False, memory_enabled=False,
            max_tokens=max(int(resolved.max_tokens), 8192),
        )
        try:
            response = await self.client.call(
                prompt=prompt, system_prompt=system_prompt,
                task_type=task_type, config=config,
            )
        except Exception as exc:
            raise AIGenerationError(f"Model call failed: {exc}") from exc
        if response.error or not isinstance(response.content, str) or not response.content.strip():
            raise AIGenerationError(f"Model generation failed: {response.error or 'empty model output'}")

        candidate_content = self._normalized_output(response.content)
        check = self.service.inspect_content(kind, candidate_content)
        if not check["ok"]:
            codes = ", ".join(issue["code"] for issue in check["issues"])
            raise AIGenerationError(f"Model output failed substantive validation: {codes}")
        check["valid"] = True
        provenance = {
            "generated_at": _now(), "generated_by": actor,
            "provider": response.provider, "model": response.model,
            "task_type": task_type,
            "prompt_sha256": _sha256(prompt),
            "system_prompt_sha256": _sha256(system_prompt),
            "context_sha256": _sha256(context.strip()),
            "output_sha256": _sha256(response.content),
            "candidate_content_sha256": _sha256(candidate_content),
            "token_usage": copy.deepcopy(response.token_usage),
            "cost": response.cost, "duration_s": response.duration_s,
            "candidate": True, "human_approval_required": True,
            "generator": "workproduct-detailed-v1",
        }
        if existing is not None:
            revised = self.service.revise(
                object_id, expected_revision, content=candidate_content, title=title.strip(),
                actor=actor, ai_provenance=provenance, action="ai_candidate_generated",
            )
            return self.service.machine_check(object_id, revised["revision"], actor=actor)

        created = self.service.create(
            kind, title.strip(), candidate_content, actor=actor,
            metadata={"candidate_origin": "AI", "context_sha256": provenance["context_sha256"]},
        )
        return self.service.store.revise(
            created["id"], created["revision"],
            {
                "ai_provenance": provenance, "machine_check": check,
                "status": "MACHINE_CHECKED",
            },
            actor=actor, action="ai_candidate_generated",
            details={"provider": response.provider, "model": response.model},
        )
