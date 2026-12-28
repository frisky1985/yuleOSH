#!/usr/bin/env python3

# @req RS-001
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
llm/client.py — Unified LLMClient adapter.

Replaces all direct ``_call_llm`` usage with a single, configurable
entry point that handles routing, RAG, token budgeting, logging, and
retry.

Usage::

    from yuleosh.llm import LLMClient, LLMConfig

    response = await LLMClient.call(
        prompt="Generate a UART driver...",
        task_type="code_generation",
    )
    print(response.content)

Backward-compatible shim ``_call_llm()`` is provided at module bottom.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Dict, List, Optional

from yuleosh.llm.providers.base import (
    AbstractProvider,
    LLMConfig,
    LLMFatalError,
    LLMResponse,
    TASK_BUDGETS,
    is_fatal_http_error,
)
from yuleosh.llm.providers.mock import MockProvider
from yuleosh.llm.token_budget import TokenBudgetChecker
from yuleosh.llm.cost import CostLogger, LLMCallLog
from yuleosh.llm.provider_fallback import call_with_fallback, fallback_enabled
from yuleosh.llm.rag.engine import RAGEngine, get_default_engine
from yuleosh.llm.streaming import emitter_for_current_step

log = logging.getLogger("llm.client")


# ═══════════════════════════════════════════════════════════════════════
# Task → model routing table
# ═══════════════════════════════════════════════════════════════════════

TASK_ROUTES: Dict[str, str] = {
    "architecture_design": "claude-4-sonnet",
    "code_generation": "deepseek-v4",
    "safety_code_generation": "claude-4-sonnet",
    "test_generation": "deepseek-v4",
    "misra_review": "claude-4-sonnet",
    "misra_fix": "claude-4-sonnet",
    "review_blocking": "claude-4-sonnet",
    "review_selfcheck": "deepseek-v4",
    "simple_summary": "deepseek-v4",
}

TASK_RAG_SOURCES: Dict[str, List[str]] = {
    "code_generation": ["misra_c", "best_practices"],
    "safety_code_generation": ["misra_c", "best_practices"],
    "misra_review": ["misra_c"],
    "misra_fix": ["misra_c"],
    "test_generation": ["best_practices"],
    "architecture_design": ["best_practices"],
    "review_blocking": ["misra_c"],
    "review_selfcheck": ["repo_facts", "kg"],
    "simple_summary": [],
}


# ═══════════════════════════════════════════════════════════════════════
# 方案 A — provider 配置优先级体系
# ═══════════════════════════════════════════════════════════════════════
#
# 优先级（resolve_config，config is None 时）:
#   1. 显式 LLMConfig.provider           （调用方传入，直接 return）
#   2. YULEOSH_LLM_PROVIDER env          （deepseek|anthropic|openai|mock）
#   3. TASK_ROUTES 默认映射              （既有行为）
#
# LLM_MODEL env 覆盖模型名（保持既有 chat_completion 语义）；provider
# 随 env 或模型名推断。LLM_BASE_URL / LLM_API_KEY 由 provider 层读取。

VALID_PROVIDERS: tuple = ("deepseek", "anthropic", "openai", "volcengine", "mock")

# Provider env 覆盖时使用的默认模型（与 docs/llm-strategy.md 路由表一致）。
PROVIDER_DEFAULT_MODELS: dict[str, str] = {
    "anthropic": "claude-4-sonnet",
    "deepseek": "deepseek-v4",
    "openai": "gpt-4o",
    "volcengine": "doubao-seed-2-2-turbo-261215",
    "mock": "deepseek-v4",
}

# 逻辑模型名 → provider（TASK_ROUTES 默认映射用）。
PROVIDER_MODEL_MAP: dict[str, str] = {
    "claude-4-sonnet": "anthropic",
    "claude-4-haiku": "anthropic",
    "deepseek-v4": "deepseek",
    "gpt-4o": "openai",
    "doubao-seed-2-2-turbo-261215": "volcengine",
}


# ═══════════════════════════════════════════════════════════════════════
# 方案 C (C3) — agent → model 路由表 + 任务风险等级
# ═══════════════════════════════════════════════════════════════════════
#
# 评审决议 (2026-08-08):
#   - 路由键必须是 agent × 任务风险等级（L0 工具 / L1 生成 / L2 结构化 /
#     L3 审查 / L4 决策）；
#   - L3/L4 判定任务（审查 / 设计决策）禁止下钻小模型（防幻觉硬规则）。
#
# AGENT_MODEL_ROUTES 默认值 = 现状（deepseek-v4 / deepseek），不改变任何
# 现有 TASK_ROUTES 映射，保证 golden 测试不碎。task_type 字段用于承接
# TASK_BUDGETS / TASK_RAG_SOURCES / TASK_RISK_LEVELS 等既有体系。

# 已知小模型（低成本 / 快速，幻觉风险高）：L3/L4 任务禁止下钻到这些模型。
SMALL_MODELS: tuple = (
    "deepseek-chat",
    "deepseek-v3",
    "claude-4-haiku",
    "gpt-4o-mini",
    "mock",
)

# agent 标签（见 agent_registry.AGENT_ROLES）→ 路由条目。
AGENT_MODEL_ROUTES: dict[str, dict[str, str]] = {
    "小明": {
        "model": "deepseek-v4",
        "provider": "deepseek",
        "task_type": "review_blocking",
        "risk_level": "L4",
    },
    "小克": {
        "model": "deepseek-v4",
        "provider": "deepseek",
        "task_type": "code_generation",
        "risk_level": "L4",
    },
    "小马": {
        "model": "deepseek-v4",
        "provider": "deepseek",
        "task_type": "misra_review",
        "risk_level": "L3",
    },
    "Hermes": {
        "model": "deepseek-v4",
        "provider": "deepseek",
        "task_type": "architecture_design",
        "risk_level": "L4",
    },
    "Claude": {
        "model": "deepseek-v4",
        "provider": "deepseek",
        "task_type": "architecture_design",
        "risk_level": "L4",
    },
    "Codex": {
        "model": "deepseek-v4",
        "provider": "deepseek",
        "task_type": "review_blocking",
        "risk_level": "L4",
    },
    "小仓": {
        "model": "deepseek-v4",
        "provider": "deepseek",
        "task_type": "review_blocking",
        "risk_level": "L4",  # 2026-08-19 第九轮: CM Gate（merge-gate P0 门禁，KG 一致性 + 仓库管理检查）
    },
    "QEMU": {
        "model": "deepseek-v4",
        "provider": "deepseek",
        "task_type": "simple_summary",
        "risk_level": "L1",
    },
}

# task_type → 风险等级。按 TASK_ROUTES 实际存在的 key 登记；评审建议的
# code_review / requirements_analysis / summary 等 key 在 TASK_ROUTES 中
# 不存在，故由 misra_review / review_*（审查类）与 simple_summary 承担。
TASK_RISK_LEVELS: dict[str, str] = {
    "architecture_design": "L4",  # 设计决策
    "code_generation": "L4",  # 代码生成（安全关键产物）
    "safety_code_generation": "L4",  # 安全关键代码生成
    "test_generation": "L2",  # 结构化测试生成
    "misra_review": "L3",  # MISRA 合规审查
    "misra_fix": "L3",  # 审查后修复判定
    "review_blocking": "L4",  # 阻塞性门禁决策
    "review_selfcheck": "L3",  # 审查自查
    "simple_summary": "L1",  # 简单摘要
}



# ═══════════════════════════════════════════════════════════════════════
# Provider registry (lazy-loaded)
# ═══════════════════════════════════════════════════════════════════════

_PROVIDER_REGISTRY: Dict[str, AbstractProvider] = {}


def _get_provider(provider_name: str) -> AbstractProvider:
    """Get or create a provider instance."""
    if provider_name not in _PROVIDER_REGISTRY:
        if provider_name == "mock":
            _PROVIDER_REGISTRY[provider_name] = MockProvider()
        elif provider_name == "anthropic":
            from yuleosh.llm.providers.anthropic import ClaudeProvider
            _PROVIDER_REGISTRY[provider_name] = ClaudeProvider()
        elif provider_name == "deepseek":
            from yuleosh.llm.providers.deepseek import DeepSeekProvider
            _PROVIDER_REGISTRY[provider_name] = DeepSeekProvider()
        elif provider_name == "openai":
            from yuleosh.llm.providers.openai import OpenAIProvider
            _PROVIDER_REGISTRY[provider_name] = OpenAIProvider()
        elif provider_name == "volcengine":
            from yuleosh.llm.providers.volcengine import VolcengineProvider
            _PROVIDER_REGISTRY[provider_name] = VolcengineProvider()
        elif provider_name == "ollama":
            from yuleosh.llm.providers.ollama import OllamaProvider
            _PROVIDER_REGISTRY[provider_name] = OllamaProvider()
        else:
            raise ValueError(f"Unknown provider: {provider_name}")
    return _PROVIDER_REGISTRY[provider_name]


# Org-level LLM default (set per-request by the API auth middleware so the
# tenant's pinned model takes effect without threading org_id through every
# call site). Stored in a ContextVar — concurrency-safe and request-scoped
# (no cross-org leakage). Highest priority except an explicit caller config.
_org_llm_override: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "yuleosh_org_llm", default=None
)


def set_org_llm_override(provider: Optional[str], model: Optional[str]) -> None:
    """Set the current request's org-pinned LLM provider/model.

    Pass (None, None) to clear. Only provider/model are honored; task-specific
    budget / RAG / memory still come from resolve_config defaults.
    """
    if provider is None and model is None:
        _org_llm_override.set(None)
    else:
        _org_llm_override.set({"provider": provider, "model": model})


def resolve_config(
    prompt: str,
    system_prompt: Optional[str],
    task_type: Optional[str],
    config: Optional[LLMConfig],
) -> LLMConfig:
    """Resolve the effective LLMConfig for a call.

    Fills in defaults based on task type when config is None.

    方案 A provider 优先级（config is None 时）:
        1. 显式 ``LLMConfig.provider``（调用方传入，直接返回）
        2. ``YULEOSH_LLM_PROVIDER`` env（deepseek|anthropic|openai|mock）
        3. TASK_ROUTES 默认映射（既有行为）

    同时尊重 ``LLM_MODEL`` env（覆盖模型名；provider 随 env 或模型名推断）。

    方案 C (C3) 增强:
        - ``task_type`` 为 agent 标签（如 "小克"）时，先查
          ``AGENT_MODEL_ROUTES`` 映射到 {model, provider, task_type}，
          再走既有 env / 预算 / RAG 逻辑；
        - L3/L4 判定任务（审查 / 设计决策）禁止下钻小模型：显式传入
          task_type 且其风险等级为 L3/L4 时，即使 ``LLM_MODEL`` env 覆盖
          为已知小模型（SMALL_MODELS），也回退到该任务的默认模型并
          log warning（防幻觉硬规则）。未显式传 task_type 时保持既有
          env 覆盖语义（历史 golden 测试兼容）。
    """
    if config is not None:
        return config

    # C3: 仅显式传入 task_type 时启用 L3/L4 禁下钻硬规则；未传时保持
    # 既有 LLM_MODEL env 覆盖语义（test_llm_provider_deepseek 等历史用例）。
    task_type_explicit = task_type is not None
    task_type = task_type or "code_generation"

    # C3: agent 标签路由 → {model, provider, task_type}
    agent_route = AGENT_MODEL_ROUTES.get(task_type)
    route_task_type = agent_route["task_type"] if agent_route is not None else task_type

    provider_env = os.environ.get("YULEOSH_LLM_PROVIDER")
    if provider_env is not None:
        provider_env = provider_env.strip().lower()
        if provider_env not in VALID_PROVIDERS:
            raise ValueError(
                f"YULEOSH_LLM_PROVIDER 必须是 {list(VALID_PROVIDERS)} 之一，"
                f"当前值: '{provider_env}'"
            )

    model_env = os.environ.get("LLM_MODEL")
    model_env = model_env.strip() if model_env else None

    # 无 LLM_MODEL 覆盖时的默认模型
    # （方案 A 优先级：env provider > agent 路由 > TASK_ROUTES）。
    if provider_env:
        default_model = PROVIDER_DEFAULT_MODELS[provider_env]
        provider = provider_env
    elif agent_route is not None:
        default_model = agent_route["model"]
        provider = agent_route["provider"]
    else:
        default_model = TASK_ROUTES.get(route_task_type, "deepseek-v4")
        provider = "deepseek"

    model = model_env or default_model
    if not provider_env:
        provider = PROVIDER_MODEL_MAP.get(model, provider)

    # C3 硬规则：L3/L4 判定任务禁止下钻小模型（防幻觉）。
    risk_level = TASK_RISK_LEVELS.get(route_task_type)
    if task_type_explicit and risk_level in ("L3", "L4") and model in SMALL_MODELS:
        log.warning(
            "L3/L4 硬规则：task_type=%s (risk=%s) 禁止下钻小模型 %r，"
            "回退到默认模型 %r",
            route_task_type,
            risk_level,
            model,
            default_model,
        )
        model = default_model
        if not provider_env:
            provider = PROVIDER_MODEL_MAP.get(model, provider)

    # Org-level default (set per-request by auth middleware). Takes priority
    # over env / agent-route / task-route defaults, but below an explicit
    # caller config (which already returned above). Applied after the L3/L4
    # safety rule so an org pin is honored as intended.
    org_cfg = _org_llm_override.get()
    if org_cfg:
        _op = org_cfg.get("provider")
        _om = org_cfg.get("model")
        if _om:
            model = _om
            provider = _op or PROVIDER_MODEL_MAP.get(_om, provider)
        elif _op:
            provider = _op

    task_budget = TASK_BUDGETS.get(route_task_type, TASK_BUDGETS["code_generation"])

    # Q4: codegen must be deterministic — pin temperature=0.0, seed=42 so
    # repeated runs from the same spec produce byte-comparable outputs.
    is_codegen = route_task_type == "code_generation"
    return LLMConfig(
        model=model,
        provider=provider,
        max_tokens=min(4096, int(task_budget.get("max_tokens_out", 4096))),
        temperature=0.0 if is_codegen else 0.3,
        seed=42 if is_codegen else None,
        rag_enabled=route_task_type not in ("simple_summary",),
        rag_sources=TASK_RAG_SOURCES.get(route_task_type, []),
        max_cost_usd=task_budget.get("max_cost_usd", 0.50),
        task_type=route_task_type,
        memory_enabled=route_task_type not in ("simple_summary",),
    )


# ═══════════════════════════════════════════════════════════════════════
# LLMClient — Unified entry point
# ═══════════════════════════════════════════════════════════════════════


class LLMClient:
    """Unified LLM call entry point.

    Wraps: token budget check → RAG context assembly → provider call
    → cost logging → retry.

    All public methods are classmethods (singleton-like usage).
    """

    _rag_engine: Optional[RAGEngine] = None

    @classmethod
    def _get_rag_engine(cls) -> Optional[RAGEngine]:
        """Lazy-init RAG engine."""
        if cls._rag_engine is None:
            try:
                cls._rag_engine = get_default_engine()
            except Exception as e:
                log.warning("Failed to init RAG engine: %s", e)
                cls._rag_engine = None
        return cls._rag_engine

    @classmethod
    async def call(
        cls,
        prompt: str,
        system_prompt: Optional[str] = None,
        task_type: Optional[str] = None,
        config: Optional[LLMConfig] = None,
        messages: Optional[List[Dict[str, str]]] = None,
    ) -> LLMResponse:
        """Make a unified LLM call — the single entry point for all modules.

        Binds the per-agent key context around the actual call so an agent's
        own API key (if set) takes priority over the global one, and always
        clears it in ``finally``. A reused thread/event-loop can therefore
        never leak one agent's key into another agent's call.

        Args:
            prompt: The user prompt / request text.
            system_prompt: Optional system-level instructions.
            task_type: Task category (for routing / budgeting). When this is a
                known agent label (a key of ``AGENT_MODEL_ROUTES``) that
                agent's own key is given priority during key resolution.
            config: Explicit LLMConfig (auto-resolve if None).
            messages: Pre-built message list (overrides prompt+system).

        Returns:
            LLMResponse with content, model, usage, cost.
        """
        from yuleosh import secret_vault

        agent = task_type if task_type in AGENT_MODEL_ROUTES else None
        try:
            secret_vault.set_current_agent(agent)
            return await cls._call_impl(
                prompt, system_prompt, task_type, config, messages
            )
        finally:
            secret_vault.reset_current_agent()

    @classmethod
    async def _call_impl(
        cls,
        prompt: str,
        system_prompt: str | None = None,
        task_type: str | None = None,
        config: LLMConfig | None = None,
        messages: list[dict[str, str]] | None = None,
    ) -> LLMResponse:
        """Internal implementation of :meth:`call` (context binding lives there)."""
        # 1. Resolve config
        resolved_config = resolve_config(prompt, system_prompt, task_type, config)

        # 2. Token budget pre-check
        # mock provider 是免费测试兜底：无真实定价数据（PRICING_TABLE 不含
        # 测试模型名），预算检查对它没有意义且会导致 skip primary 后链上
        # 无可用 provider。跳过 pre-check，让 call_with_fallback 正常走 mock。
        budget_skip_primary: str | None = None
        if resolved_config.provider == "mock":
            budget_check = None
        else:
            budget_check = TokenBudgetChecker.check(
                prompt, resolved_config, system_prompt
            )
        if budget_check is not None and not budget_check.passed:
            if fallback_enabled(resolved_config):
                # 预算超限 → warning + 降级（provider_fallback 跳过主 provider，
                # 降级到链上可用 provider；mock 免费兜底）。不直接报错。
                log.warning(
                    "Token budget check FAILED: %s — 降级到备用 provider",
                    budget_check.reason,
                )
                budget_skip_primary = "budget_exceeded"
            else:
                log.warning(
                    "Token budget check FAILED: %s", budget_check.reason
                )
                return LLMResponse(
                    content="",
                    model=resolved_config.model,
                    provider=resolved_config.provider,
                    token_usage={},
                    cost=0.0,
                    error=f"Budget check failed: {budget_check.reason}",
                )

        # 3. RAG context assembly (if enabled)
        effective_system = system_prompt or ""
        if resolved_config.rag_enabled and resolved_config.rag_sources:
            engine = cls._get_rag_engine()
            if engine:
                try:
                    rag_context = await engine.retrieve_as_context(
                        prompt,
                        sources=resolved_config.rag_sources,
                    )
                    if rag_context:
                        effective_system = (
                            f"{effective_system}\n\n{rag_context}"
                            if effective_system
                            else rag_context
                        )
                except Exception as e:
                    log.warning("RAG retrieval failed (non-fatal): %s", e)

        # 3.5 Project memory injection (if enabled) — memory facts +
        # session history as the "project memory" RAG knowledge source.
        _memory_assembler = None  # kept for H1-2c trust adjust below
        if resolved_config.memory_enabled:
            try:
                from yuleosh.memory.llm_context import (
                    MemoryContextAssembler,
                    is_memory_context_enabled,
                )

                if is_memory_context_enabled():
                    _memory_assembler = MemoryContextAssembler(
                        max_facts=resolved_config.memory_max_facts,
                        max_sessions=resolved_config.memory_max_sessions,
                        max_chars=resolved_config.memory_max_chars,
                    )
                    memory_context = _memory_assembler.assemble(prompt)
                    if memory_context:
                        effective_system = (
                            f"{effective_system}\n\n{memory_context}"
                            if effective_system
                            else memory_context
                        )
            except Exception as e:  # noqa: BLE001 — memory must never block LLM
                log.warning(
                    "Project memory injection failed (non-fatal): %s", e
                )

        # 4. Build messages
        if messages is None:
            msgs: List[Dict[str, str]] = []
            if effective_system:
                msgs.append({"role": "system", "content": effective_system})
            msgs.append({"role": "user", "content": prompt})
        else:
            msgs = messages

        # 5. Get provider and call — via the provider-level fallback chain
        # (provider_fallback.py). Transport failures degrade to the next
        # provider; business errors (4xx) and disabled fallback return an
        # error response as before.
        #
        # Token-level streaming (opt-in)：pipeline run 内（orchestrator 已设置
        # LLMCallContext）自动给本次 provider 调用接上 StepStreamEmitter，
        # delta 直推 SSE 前端；显式提供 on_chunk 的调用方接管控制权；
        # CLI/单测直调（无 ContextVar）保持纯非流式。
        stream_emitter = None
        if resolved_config.on_chunk is None:
            stream_emitter = emitter_for_current_step(
                model=resolved_config.model,
                provider=resolved_config.provider,
            )
        # 传给 provider 链的配置：自动接流时用 ``dataclasses.replace`` 复制一份
        # 带回调的副本，**绝不原地改写调用方的实例**。
        # 原地改写有两个后果：① ``finally`` 里还原的是硬编码的
        # ``stream=False/on_chunk=None``，而非原值（调用方显式传
        # ``stream=True`` 会被静默降级）；② 并发复用同一 ``LLMConfig`` 实例时
        # 相互踩踏 —— 先返回者清空 ``on_chunk``，后者剩余 delta 全丢。
        # 副本方案两个问题一并消除：原实例全程只读，``finally`` 只需关 emitter。
        call_config = resolved_config
        if stream_emitter is not None:
            call_config = replace(
                resolved_config,
                stream=True,
                on_chunk=stream_emitter.on_chunk,
                on_stream_start=stream_emitter.on_stream_start,
            )
        try:
            start_time = time.time()
            response = await call_with_fallback(
                msgs,
                call_config,
                skip_primary_reason=budget_skip_primary,
            )
        finally:
            if stream_emitter is not None:
                stream_emitter.close()
        duration = time.time() - start_time
        response.duration_s = duration

        # 5.5 Memory trust auto-adjust (H1-2c): reinforce facts that were
        # injected into the context. +0.05 on a successful call, −0.10 on
        # error. Non-fatal — trust adjustment must never block the response.
        if _memory_assembler is not None:
            try:
                fact_ids = getattr(_memory_assembler, "last_fact_ids", [])
                if fact_ids:
                    _store = _memory_assembler._store
                    delta = -0.10 if response.error else 0.05
                    _store.adjust_trust_batch(fact_ids, delta)
            except Exception as e:  # noqa: BLE001
                log.warning("Memory trust auto-adjust failed (non-fatal): %s", e)

        # 5.6 KG anchoring gate (双层幻觉防护 — anti-hallucination)
        # Layer 1: 检查输出是否引用 KG 中已知实体；Layer 2: 无锚点时触发投票。
        # 锚定失败不阻塞主流程，只标记 response 供下游决策。
        if (
            resolved_config.anchoring_enabled
            and not response.error
            and task_type
            and task_type in resolved_config.anchoring_tasks
        ):
            try:
                from yuleosh.llm.anchoring import (
                    check_anchoring,
                    consistency_vote,
                    write_consensus_to_kg,
                )

                anchor_result = check_anchoring(
                    response.content, task_type
                )
                response.anchored = anchor_result.anchored
                response.anchor_method = anchor_result.method
                response.anchor_ids = anchor_result.entity_ids

                if not anchor_result.anchored:
                    # Layer 2: 无锚点 → 投票
                    log.info(
                        "Output unanchored for task_type=%s, triggering voting",
                        task_type,
                    )
                    vote_result = await consistency_vote(
                        prompt=prompt,
                        task_type=task_type,
                        config=resolved_config,
                        n_variants=resolved_config.voting_n_variants,
                        consensus_threshold=resolved_config.voting_consensus_threshold,
                    )
                    if vote_result.consensus:
                        response.content = vote_result.merged_output
                        response.anchor_method = "voting-consensus"
                        response.anchored = True
                        # 回写 KG
                        write_consensus_to_kg(
                            entity_id=f"vote-{task_type}-{int(time.time())}",
                            output=vote_result.merged_output,
                        )
                    else:
                        response.anchor_method = "voting-divergent"
                        log.warning(
                            "Voting divergent for task_type=%s (agreement=%.2f)",
                            task_type,
                            vote_result.agreement,
                        )
            except Exception as e:  # noqa: BLE001 — anchoring must never block
                log.warning("KG anchoring gate failed (non-fatal): %s", e)

        # 6. Log the call — the provider field records the provider actually
        # used (after any degradation), not the configured primary.
        try:
            CostLogger.log_dict(
                timestamp=datetime.utcnow().isoformat() + "Z",
                task_type=resolved_config.task_type or "unknown",
                model=response.model,
                provider=response.provider or resolved_config.provider,
                tokens_in=response.token_usage.get("prompt", 0),
                tokens_out=response.token_usage.get("completion", 0),
                cost=response.cost,
                duration_s=duration,
                status=(
                    "success"
                    if not response.error
                    else f"failed: {response.error}"
                ),
                task_id=resolved_config.task_id,
                user_id=resolved_config.user_id,
            )
        except Exception as e:
            log.warning("Failed to log LLM call: %s", e)

        # 6.5 AI 生成溯源 → 审计链（合规专家 P1: AI 输出是「草稿」不是「证据」）。
        # 成功生成时把 model 版本 + prompt 的 SHA-256 写入 ai.generation 审计事件，
        # 使产物的输入可复现、可审计；人工评审通过 AuditLog.sign_ai_generation()
        # 追加签署事件后才升级为证据。审计写入失败只 warning，绝不阻塞主流程。
        # 数据根目录可用 YULEOSH_AUDIT_ROOT env 覆盖（默认同 AuditLog 默认值）。
        if resolved_config.audit_ai and not response.error:
            try:
                from yuleosh.audit.model import AuditLog

                audit_root = os.environ.get("YULEOSH_AUDIT_ROOT")
                audit_log = AuditLog(data_root=audit_root)
                task_type = resolved_config.task_type or "unknown"
                task_id = resolved_config.task_id or ""
                target = (
                    f"artifact:{task_id}" if task_id
                    else f"llm:{task_type}"
                )
                audit_log.record_ai_generation(
                    actor=resolved_config.user_id or "system",
                    target=target,
                    model=response.model,
                    prompt=prompt,
                    tenant="",
                    detail={
                        "task_type": task_type,
                        "provider": response.provider or resolved_config.provider,
                        "temperature": resolved_config.temperature,
                        "seed": resolved_config.seed,
                        "frequency_penalty": resolved_config.frequency_penalty,
                        "presence_penalty": resolved_config.presence_penalty,
                    },
                )
            except Exception as e:  # noqa: BLE001 — audit must never block the LLM call
                log.warning("Failed to record AI generation audit event: %s", e)

        # Stage-6 (2026-09-05): emit pipeline.llm_call 让前端实时看到 token
        # 用量。读 ContextVar 拿到 run_id + step_key (由 orchestrator._execute_step
        # 进入时 set); 不在 pipeline run 内 (e.g. 测试 / 脚本) 的调用 ContextVar
        # 默认 None, 自动跳过 — 不污染 SSE 流。
        try:
            from yuleosh.realtime import (
                emit_pipeline_llm_call,
                get_current_llm_call_context,
            )
            _ctx = get_current_llm_call_context()
            if _ctx is not None:
                duration_ms = int(duration * 1000)
                emit_pipeline_llm_call(
                    run_id=_ctx.run_id,
                    project_dir=_ctx.project_dir,
                    step_key=_ctx.step_key,
                    step_index=_ctx.step_index,
                    model=response.model,
                    provider=response.provider or resolved_config.provider,
                    prompt_tokens=response.token_usage.get("prompt", 0),
                    completion_tokens=response.token_usage.get("completion", 0),
                    cost_usd=response.cost,
                    duration_ms=duration_ms,
                )
        except Exception as _e:  # noqa: BLE001 — realtime 是 best-effort 装饰层
            log.debug("emit_pipeline_llm_call skipped: %s", _e)

        return response

    @classmethod
    def call_sync(
        cls,
        prompt: str,
        system_prompt: str | None = None,
        task_type: str | None = None,
        config: LLMConfig | None = None,
        messages: list[dict[str, str]] | None = None,
    ) -> dict:
        """Synchronous bridge to :meth:`call` (方案 C, C1).

        Drives the async unified entry point from synchronous callers
        (e.g. the legacy ``chat_completion`` pipeline path) and adapts the
        returned ``LLMResponse`` back to the legacy dict shape::

            {"content": ..., "model": ..., "usage": {
                "prompt_tokens": N, "completion_tokens": N, "total_tokens": N}}

        Event-loop safety: when no loop is running in the current thread
        ``asyncio.run`` is used; when a loop is already running (async
        caller), a private loop is created with ``new_event_loop`` +
        ``run_until_complete`` so the running loop is never re-entered.

        Raises:
            RuntimeError: when the underlying LLMResponse carries an error,
                preserving the legacy ``chat_completion`` failure semantics.
        """
        coro = cls.call(
            prompt=prompt,
            system_prompt=system_prompt,
            task_type=task_type,
            config=config,
            messages=messages,
        )

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # No event loop running in this thread → asyncio.run is safe.
            response = asyncio.run(coro)
        else:
            # An event loop is already running. Python 3.12 forbids nesting
            # another loop's run_until_complete inside a running loop
            # ("Cannot run the event loop while another loop is running"),
            # so drive the coroutine on a worker thread via asyncio.run.
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                response = pool.submit(asyncio.run, coro).result()

        if response.error:
            raise RuntimeError(f"LLM request failed: {response.error}")

        return {
            "content": response.content,
            "model": response.model,
            "usage": _adapt_token_usage(response.token_usage),
        }

    @classmethod
    def configure_providers(cls, providers: Dict[str, AbstractProvider]):
        """Inject custom provider instances (for testing)."""
        _PROVIDER_REGISTRY.clear()
        _PROVIDER_REGISTRY.update(providers)

    @classmethod
    def reset(cls):
        """Reset client state (test isolation)."""
        _PROVIDER_REGISTRY.clear()
        cls._rag_engine = None


# ═══════════════════════════════════════════════════════════════════════
# Backward-compatible shims
# ═══════════════════════════════════════════════════════════════════════


def _adapt_token_usage(token_usage: dict[str, int]) -> dict[str, int]:
    """Adapt ``LLMResponse.token_usage`` to the legacy OpenAI-style usage dict.

    ``LLMResponse`` uses ``{"prompt", "completion", "total"}`` while legacy
    callers expect ``{"prompt_tokens", "completion_tokens", "total_tokens"}``.
    Dicts that are already OpenAI-style pass through unchanged.
    """
    tu = token_usage or {}
    if "prompt" in tu or "completion" in tu or "total" in tu:
        return {
            "prompt_tokens": tu.get("prompt", 0),
            "completion_tokens": tu.get("completion", 0),
            "total_tokens": tu.get("total", 0),
        }
    return dict(tu)


def _local_llm_fallback_enabled() -> bool:
    """是否启用「外部 LLM 不可用 → 本地 Ollama」自动降级。

    默认开启（``YULEOSH_LLM_LOCAL_FALLBACK`` 未设置 = 开启）。设
    ``0/false/no/off`` 可关闭，恢复「外部挂即跳过」的旧行为。
    """
    raw = os.environ.get("YULEOSH_LLM_LOCAL_FALLBACK")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _call_local_ollama(
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int = 4096,
    temperature: float = 0.3,
    timeout: int = 1800,
) -> dict:
    """外部 LLM 不可用时的本地 Ollama 降级调用（同步）。

    返回 legacy dict 形态（``{"content", "model", "usage"}``），与
    ``chat_completion`` 调用方兼容。本地 Ollama 不可用时抛 RuntimeError，
    由调用方决定是 re-raise（handler 仍跳过）还是忽略。

    超时独立为 ``YULEOSH_LLM_LOCAL_TIMEOUT``（默认 1800s），**不继承外部调用
    的短超时**——本地 14B 模型首调需加载权重 + 分配大 context，远端 30s 级
    超时会误杀；本地调用允许更久。
    """
    from yuleosh.llm.providers.ollama import OllamaProvider

    local_timeout = int(os.environ.get("YULEOSH_LLM_LOCAL_TIMEOUT", os.environ.get("YULEOSH_LLM_TIMEOUT", "1800")))
    provider = OllamaProvider()
    if not provider.is_available():
        raise RuntimeError("本地 Ollama 不可用（未运行或无模型）— 跳过本地降级")
    cfg = LLMConfig(
        model=os.environ.get("YULEOSH_LLM_LOCAL_MODEL", "qwen2.5-coder:14b"),
        max_tokens=max_tokens,
        temperature=temperature,
        timeout_s=local_timeout,
        context_window=int(os.environ.get("YULEOSH_LLM_LOCAL_CONTEXT_WINDOW", "16384")),
    )
    log.warning("外部 LLM 不可用 → 降级到本地 Ollama (%s), timeout=%ss", provider._base_url, local_timeout)
    return provider.chat_sync(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        cfg,
    )


def _pipeline_emitter() -> "StepStreamEmitter | None":
    """返回当前 pipeline step 的流式发射器；不在 pipeline run 内返回 None。

    流式为 opt-in：只有 orchestrator 设置了 ``LLMCallContext`` 的调用才发
    ``llm_delta`` 事件；CLI/测试直调保持纯非流式（零行为变化）。
    """
    try:
        return emitter_for_current_step(
            model=os.environ.get("LLM_MODEL", ""),
            provider=os.environ.get("YULEOSH_LLM_PROVIDER", ""),
        )
    except Exception as exc:  # noqa: BLE001 — 事件层问题绝不影响 LLM 调用
        log.debug("pipeline stream emitter unavailable: %s", exc)
        return None


def _stream_legacy_chat(
    *,
    url: str,
    headers: dict,
    body: dict,
    timeout: int,
    retries: int,
    model: str,
    emitter: "StepStreamEmitter",
) -> dict | None:
    """``chat_completion`` 旧 urllib 路径的流式实现。

    返回 legacy dict；以下两种情况返回 None 让调用方**降级非流式重试一次**
    （此时 emitter 保持打开，成功后由调用方把整段内容一次性补发，避免面板
    只收到空的 reset/done 帧）：
      * 首个 delta 之前请求失败（端点可能不支持 SSE / 网络问题）；
      * 请求成功但零 delta（端点忽略了 ``stream: true``）。

    已收到 delta 后失败 → 抛 RuntimeError：半截输出绝不静默当成功。
    """
    from yuleosh.llm.streaming import (
        estimate_token_usage,
        is_local_endpoint,
        parse_openai_chunk,
        stream_request,
    )

    stream_body = dict(body)
    stream_body["stream"] = True
    if not is_local_endpoint(url):
        stream_body["stream_options"] = {"include_usage": True}

    messages = stream_body.get("messages") or []
    parts: list[str] = []
    usage: dict | None = None
    received_any = False

    def _on_data(payload: str) -> None:
        nonlocal usage, received_any
        received_any = True
        text, chunk_usage = parse_openai_chunk(payload)
        if chunk_usage is not None:
            usage = chunk_usage
        if text:
            parts.append(text)
            emitter.on_chunk(text)

    emitter.on_stream_start()
    try:
        stream_request(
            url,
            headers,
            stream_body,
            timeout_s=timeout,
            on_data=_on_data,
            max_retries=retries,
            provider="chat_completion",
        )
    except LLMFatalError:
        # AUD-ASPICE-001 F-03: 4xx 不是「端点不支持 SSE」——降级非流式
        # 只会把同一个致命错误再触发一次。直接冒泡，交给 orchestrator 终止。
        emitter.close()
        raise
    except RuntimeError:
        if received_any:
            emitter.close()
            raise
        log.warning("流式首帧前失败（端点可能不支持 SSE），降级非流式重试一次")
        return None

    content = "".join(parts)
    if not content:
        log.warning("流式零 delta（端点忽略 stream=true），降级非流式重试一次")
        return None

    emitter.close()
    return {
        "content": content,
        "model": model,
        "usage": usage or estimate_token_usage(messages, content),
    }


def chat_completion(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.3,
    max_tokens: int = 4096,
    timeout: int = int(os.environ.get("YULEOSH_LLM_TIMEOUT", "1800")),
    retries: int = 3,
) -> dict:
    """DEPRECATED — backward-compatible synchronous chat completion.

    NOTE (AR-P2-02): This function duplicates the HTTPS/urllib logic that
    should be handled by the individual provider modules (providers/anthropic.py,
    providers/deepseek.py, etc.). It exists solely for backward compatibility
    with legacy callers that import ``chat_completion`` directly.

    Handles the actual OpenAI-compatible HTTP request directly so that
    all existing importers (stages.py etc.) continue to work without changes.

    Reads environment variables LLM_API_KEY, LLM_BASE_URL, LLM_MODEL.

    .. deprecated:: 2.0
        Use ``LLMClient.call()`` instead.
    """
    # 方案 C (C2): YULEOSH_LLM_UNIFIED=1 时走 LLMClient.call_sync 统一入口，
    # 获得预算检查 / provider 回退 / 成本审计；未设置时保留原 urllib 实现。
    if os.environ.get("YULEOSH_LLM_UNIFIED") == "1":
        cfg = LLMConfig(
            model=os.environ.get("LLM_MODEL", "deepseek-chat"),
            max_tokens=max_tokens,
            temperature=temperature,
            timeout_s=timeout,
            max_retries=retries,
            # 保持旧 chat_completion 语义：不注入 RAG / project memory。
            rag_enabled=False,
            memory_enabled=False,
        )
        return LLMClient.call_sync(
            prompt=user_prompt,
            system_prompt=system_prompt,
            config=cfg,
        )

    import json as _json
    import os as _os
    import time as _time
    import urllib.request as _ur
    import urllib.error as _ue

    provider_name = _os.environ.get("YULEOSH_LLM_PROVIDER", "").strip().lower()
    if provider_name == "volcengine":
        from yuleosh.llm.providers.volcengine import (
            DEFAULT_API_MODEL as _ARK_MODEL,
            DEFAULT_BASE_URL as _ARK_BASE,
        )

        default_base, default_model = _ARK_BASE, _ARK_MODEL
        key_envs = ("ARK_API_KEY", "VOLCENGINE_API_KEY", "LLM_API_KEY")
    else:
        default_base, default_model = "https://api.deepseek.com", "deepseek-chat"
        key_envs = ("LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY")

    api_key = next(
        (_os.environ.get(env, "") for env in key_envs if _os.environ.get(env)), ""
    )
    if not api_key:
        # SEC-PK: fall back to the encrypted vault (env-first above).
        from yuleosh.secret_vault import resolve_api_key

        api_key = resolve_api_key(
            *key_envs, provider="volcengine" if provider_name == "volcengine" else "deepseek"
        )
    base_url = _os.environ.get("LLM_BASE_URL", default_base).rstrip("/")
    model = _os.environ.get("LLM_MODEL", default_model)

    if not api_key:
        # 外部无 key：若启用本地降级且本机 Ollama 可用，直接用本地模型产出真实
        # 结果（与下方重试失败分支的降级同源），避免一切走 LLM 的步骤（如架构设计）
        # 因「无 key」在服务进程里直接失败。Ollama 不可用则保留原始错误，handler
        # 仍按 is_provider_unavailable 跳过（行为不变）。
        if _local_llm_fallback_enabled():
            try:
                return _call_local_ollama(
                    system_prompt,
                    user_prompt,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
            except Exception as local_exc:  # noqa: BLE001 — 本地不可用则回退原始错误
                log.warning("无外部 key 且本地 Ollama 降级失败，回退无 key 错误: %s", local_exc)
        raise RuntimeError("No LLM API key found in environment")

    from yuleosh.llm.providers.openai import chat_completions_url

    url = chat_completions_url(base_url)
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }

    # Token-level streaming：pipeline run 内（有 LLMCallContext）自动开启，
    # delta 直推前端 SSE；直调/单测（无 ContextVar）emitter 为 None，
    # 保持纯非流式，行为与旧实现一致。
    emitter = _pipeline_emitter()
    try:
        if emitter is not None:
            # emitter 默认只读 env（服务端进程常未设置），这里用本次调用实际
            # 解析出的 model/base_url 回填，让前端 reset 帧显示真实模型/提供方。
            emitter.model = model
            if not emitter.provider:
                emitter.provider = provider_name or (
                    "deepseek" if "deepseek" in base_url else "openai-compatible"
                )
            streamed = _stream_legacy_chat(
                url=url,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                body=body,
                timeout=timeout,
                retries=retries,
                model=model,
                emitter=emitter,
            )
            if streamed is not None:
                return streamed

        last_error = None
        for attempt in range(1, retries + 1):
            try:
                # Create a new Request for each attempt (CQ-P1-02: don't reuse consumed Request)
                req = _ur.Request(
                    url,
                    data=_json.dumps(body).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {api_key}",
                    },
                    method="POST",
                )
                with _ur.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8")
                    data = _json.loads(raw)

                choice = data["choices"][0]
                content = choice.get("message", {}).get("content", "")
                if content is None:
                    content = f"[LLM refused, finish_reason={choice.get('finish_reason', 'unknown')}]"
                # 2026-12-28 诊断: 空响应必须可观测（codegen no-files 的根因候选：
                # 上下文超限 / 内容过滤 / 端点返回空）。保留该告警成本极低。
                if not content:
                    log.warning(
                        "LLM returned empty content: finish_reason=%s usage=%s "
                        "model=%s prompt_chars=%d",
                        choice.get("finish_reason"),
                        data.get("usage"),
                        data.get("model"),
                        len(system_prompt or "") + len(user_prompt or ""),
                    )

                if emitter is not None and content and not emitter.is_closed:
                    # 流式降级场景（端点不支持 SSE）：把整段结果一次性补发，
                    # 面板不至于只收到空的 reset/done 帧。
                    emitter.on_chunk(content)
                    emitter.close()

                return {
                    "content": content,
                    "model": data.get("model", model),
                    "usage": data.get("usage", {}),
                }

            except (_ue.HTTPError, _ue.URLError, _json.JSONDecodeError, RuntimeError) as e:
                # AUD-ASPICE-001 F-03: 4xx（余额/鉴权/参数）不可重试。
                # 旧实现在这里无条件重试 3 次（1s+2s 退避），402 要浪费 3s
                # 并污染错误信息为 "after 3 retries"；fatal 必须立即冒泡。
                if is_fatal_http_error(e):
                    raise LLMFatalError(
                        f"LLM request failed (non-retryable): {e}"
                    ) from e
                last_error = e
                if attempt < retries:
                    backoff = 1.0 * (2 ** (attempt - 1))
                    _time.sleep(backoff)
                else:
                    exc = RuntimeError(f"LLM request failed after {retries} retries: {last_error}")
                    # 外部 LLM 不可用（余额/鉴权/网络）→ 自动降级到本地 Ollama，
                    # 让 pipeline 用本地模型产出真实结果（经 Option B checkpoint 实时
                    # 同步到 UI）。本地也不可用则保留原始异常，handler 仍按
                    # is_provider_unavailable 跳过（行为不变）。
                    if _local_llm_fallback_enabled() and is_provider_unavailable(exc):
                        try:
                            local_result = _call_local_ollama(
                                system_prompt,
                                user_prompt,
                                max_tokens=max_tokens,
                                temperature=temperature,
                            )
                            if (
                                emitter is not None
                                and local_result.get("content")
                                and not emitter.is_closed
                            ):
                                # 与上方非流式降级同理：本地兜底结果一次性补发。
                                emitter.on_chunk(local_result["content"])
                                emitter.close()
                            return local_result
                        except Exception as local_exc:  # noqa: BLE001 — 本地也失败则回退原始错误
                            log.warning("本地 Ollama 降级也失败，回退原始外部错误: %s", local_exc)
                    raise exc

        raise RuntimeError(f"LLM request failed after {retries} retries")
    finally:
        # 失败路径兜底：emitter 未关闭时在此补 close（前端收到 done 帧，
        # 「流式输出中」不残留转圈）。正常/补发分支内部已自行 close，
        # is_closed 守卫保证不重复发 done 帧。
        if emitter is not None and not emitter.is_closed:
            emitter.close()


def is_provider_unavailable(exc: Exception) -> bool:
    """Classify ``exc`` as an LLM *provider-unavailable* failure.

    Returns ``True`` only when the failure means the provider is genuinely
    unreachable (no credentials, auth/billing/quota rejection, or
    network/DNS/timeout) — as opposed to a real content/processing failure
    that should still fail the step.

    Pipeline steps use this to *gracefully degrade* (skip with a clear
    reason, so the gate shows ``skipped`` instead of hard-aborting the whole
    pipeline) when the provider is down — consistent with the existing
    claude-review / codex-verify / doc-gen degradation pattern.  A genuine
    review failure (provider reachable but returning a negative verdict) is
    NOT classified here and still fails.

    ``_call_llm`` wraps provider errors in ``PipelineStepError`` via
    ``raise ... from <original>``, so we walk the ``__cause__`` / ``__context__``
    chain to inspect the underlying message.
    """
    probes = [exc]
    cur = exc
    for _ in range(4):
        nxt = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
        if nxt is None:
            break
        probes.append(nxt)
        cur = nxt

    blob = " \n".join(str(p).lower() for p in probes)

    # No credentials configured at all.
    if "no llm api key" in blob or "no api key" in blob:
        return True
    # Auth / billing / quota (account-level unavailability, not a code defect).
    for token in ("401", "402", "403", "429",
                  "unauthorized", "payment required", "forbidden",
                  "too many requests"):
        if token in blob:
            return True
    # Network / DNS / timeout (infrastructure-level unavailability).
    for token in ("urlopen error", "urlerror", "timed out", "timeout",
                  "name or service not known", "getaddrinfo",
                  "failed to resolve"):
        if token in blob:
            return True
    return False

async def _call_llm(
    prompt: str,
    system_prompt: Optional[str] = None,
    task_type: Optional[str] = None,
) -> str:
    """DEPRECATED — backward-compatible wrapper.

    Calls LLMClient.call() and returns just the content string.

    .. deprecated:: 2.0
        Use ``LLMClient.call()`` directly instead.
    """
    response = await LLMClient.call(
        prompt=prompt,
        system_prompt=system_prompt,
        task_type=task_type,
    )
    return response.content
