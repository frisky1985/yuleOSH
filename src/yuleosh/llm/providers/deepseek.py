#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""
llm/providers/deepseek.py — DeepSeek provider adapter (方案 A 默认 provider).

OpenAI-compatible chat completions protocol::

    POST {base_url}/v1/chat/completions

Model naming: TASK_ROUTES / LLMConfig use the *logical* model name
``deepseek-v4``; the provider maps it to the DeepSeek API model name
``deepseek-chat`` at the transport layer (see MODEL_ALIASES).

API key lookup order: ``DEEPSEEK_API_KEY`` > ``LLM_API_KEY``.
Base URL override: ``LLM_BASE_URL`` (default https://api.deepseek.com).

Pricing (docs/llm-strategy.md): input $0.002/1K, output $0.008/1K —
single source of truth is ``PRICING_TABLE["deepseek-v4"]`` in base.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import urllib.error

from yuleosh.secret_vault import resolve_provider_api_key
import urllib.request
from typing import Any

from yuleosh.llm.providers.base import (
    PRICING_TABLE,
    AbstractProvider,
    LLMConfig,
    LLMFatalError,
    LLMResponse,
    http_error_code,
    is_fatal_http_error,
)
from yuleosh.llm.streaming import is_local_endpoint, stream_chat_response

log = logging.getLogger("llm.providers.deepseek")

# Logical model name (TASK_ROUTES / LLMConfig) → DeepSeek API model name.
MODEL_ALIASES: dict[str, str] = {
    "deepseek-v4": "deepseek-chat",
}

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_API_MODEL = "deepseek-chat"


class DeepSeekProvider(AbstractProvider):
    """DeepSeek LLM provider — OpenAI-compatible chat completions.

    Fully usable in 方案 A: it is the default provider for ``deepseek``
    routing. No API key is required at construction time; keys are read
    from the environment at call time (``DEEPSEEK_API_KEY`` > ``LLM_API_KEY``).
    """

    def __init__(self, base_url: str | None = None) -> None:
        # Optional explicit override; env LLM_BASE_URL is resolved per-call.
        self._base_url_override = base_url

    @property
    def provider_name(self) -> str:
        return "deepseek"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def chat(
        self,
        messages: list[dict[str, str]],
        config: LLMConfig,
    ) -> LLMResponse:
        """Send an OpenAI-compatible chat completion request to DeepSeek.

        Raises:
            RuntimeError: Missing API key, or the request failed after
                ``config.max_retries`` attempts. The message always names
                the provider (``deepseek``).
        """
        api_key = resolve_provider_api_key("deepseek") or ""
        if not api_key:
            raise RuntimeError(
                "DeepSeek provider (deepseek): 缺少 API key，请配置环境变量 "
                "DEEPSEEK_API_KEY 或 LLM_API_KEY"
            )

        api_model = MODEL_ALIASES.get(config.model, config.model) or DEFAULT_API_MODEL
        base_url = self._resolve_base_url()
        url = f"{base_url}/v1/chat/completions"
        # 流式为 opt-in：需同时满足 config.stream=True 且已提供 on_chunk 消费者，
        # 否则保持原非流式路径（请求体与旧实现字面一致）。
        streaming = bool(
            getattr(config, "stream", False) and getattr(config, "on_chunk", None)
        )
        body: dict[str, Any] = {
            "model": api_model,
            "messages": messages,
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
            "top_p": config.top_p,
            "stream": streaming,
        }
        if streaming and not self._is_local_ollama(base_url):
            # 末帧补 usage（stream_options.include_usage）；自建端点未必支持，
            # 缺 usage 时由 streaming.stream_chat_response 估算兜底。
            body["stream_options"] = {"include_usage": True}
        # 本地 ollama 透传 num_ctx：ollama 服务默认 context=4096，真实 step 输入
        # 常超限触发 400 exceed_context_size_error。仅在目标为本地端点时注入，
        # 避免把 num_ctx 这种 ollama 专有参数发给真实 DeepSeek/OpenAI 云端。
        if config.context_window and config.context_window > 0 and self._is_local_ollama(base_url):
            body["num_ctx"] = config.context_window
        if config.seed is not None:
            body["seed"] = config.seed
        if config.frequency_penalty:
            body["frequency_penalty"] = config.frequency_penalty
        if config.presence_penalty:
            body["presence_penalty"] = config.presence_penalty
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }

        if streaming:
            # 阻塞式 urllib 流读放进线程池，事件循环不被逐 token 阻塞。
            return await asyncio.to_thread(
                stream_chat_response,
                url=url,
                headers=headers,
                body=body,
                messages=messages,
                timeout_s=config.timeout_s,
                max_retries=config.max_retries,
                provider=self.provider_name,
                api_model=api_model,
                on_chunk=config.on_chunk,
                on_stream_start=getattr(config, "on_stream_start", None),
                estimate_cost=self.estimate_cost,
            )

        data = await asyncio.to_thread(
            self._post_json,
            url,
            headers,
            body,
            timeout_s=config.timeout_s,
            max_retries=config.max_retries,
        )

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"DeepSeek provider (deepseek): 响应缺少 choices: {data}")
        choice = choices[0]
        content = choice.get("message", {}).get("content")
        if content is None:
            content = (
                f"[LLM refused, finish_reason={choice.get('finish_reason', 'unknown')}]"
            )

        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)
        token_usage = {
            "prompt": prompt_tokens,
            "completion": completion_tokens,
            "total": int(usage.get("total_tokens", 0) or (prompt_tokens + completion_tokens)),
        }

        return LLMResponse(
            content=content,
            model=data.get("model") or api_model,
            provider=self.provider_name,
            token_usage=token_usage,
            cost=self.estimate_cost(prompt_tokens, completion_tokens),
            finish_reason=str(choice.get("finish_reason") or ""),
        )

    def estimate_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        """Estimate cost in USD using PRICING_TABLE (single source of truth)."""
        pricing = PRICING_TABLE.get("deepseek-v4", {})
        input_per_1k = pricing.get("input_per_1k", 0.0)
        output_per_1k = pricing.get("output_per_1k", 0.0)
        return (prompt_tokens / 1000.0) * input_per_1k + (
            completion_tokens / 1000.0
        ) * output_per_1k

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _resolve_base_url(self) -> str:
        return (
            self._base_url_override or os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL
        ).rstrip("/")

    @staticmethod
    def _is_local_ollama(base_url: str) -> bool:
        """True 当请求目标是本机 ollama（OpenAI 兼容端点）。

        仅在此时才透传 num_ctx 等 ollama 专有参数，避免污染云端 API。
        判定逻辑单一实现在 ``streaming.is_local_endpoint``。
        """
        return is_local_endpoint(base_url)

    def _post_json(
        self,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any],
        *,
        timeout_s: int,
        max_retries: int,
    ) -> dict[str, Any]:
        """POST JSON and return the parsed response, with retry + backoff.

        CQ-P1-02: a fresh ``urllib.request.Request`` is created for every
        attempt — a consumed Request object is never reused.
        """
        payload = json.dumps(body).encode("utf-8")
        last_error: Exception | None = None
        for attempt in range(1, max_retries + 1):
            try:
                req = urllib.request.Request(
                    url,
                    data=payload,
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                    raw = resp.read().decode("utf-8")
                return json.loads(raw)
            except (
                urllib.error.HTTPError,
                urllib.error.URLError,
                json.JSONDecodeError,
                TimeoutError,
                OSError,
            ) as exc:
                # AUD-ASPICE-001 F-03: 鉴权/额度类错误不重试，立刻冒泡。
                if is_fatal_http_error(exc):
                    raise LLMFatalError(
                        f"DeepSeek provider (deepseek): non-retryable HTTP "
                        f"{http_error_code(exc)}: {exc}"
                    ) from exc
                last_error = exc
                log.warning(
                    "DeepSeek provider (deepseek): attempt %d/%d failed: %s",
                    attempt,
                    max_retries,
                    exc,
                )
                if attempt < max_retries:
                    backoff = 1.0 * (2 ** (attempt - 1))
                    time.sleep(backoff)
        raise RuntimeError(
            f"DeepSeek provider (deepseek): LLM 请求在 {max_retries} 次重试后失败: "
            f"{last_error}"
        ) from last_error
