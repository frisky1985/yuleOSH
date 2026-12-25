#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""llm/providers/volcengine.py — 火山引擎方舟（Ark）OpenAI 兼容适配.

方舟的 Chat Completions 与 OpenAI 协议一致，但 Base URL 已包含版本段：

    https://ark.cn-beijing.volces.com/api/coding/v3
    → POST {base}/chat/completions

因此这里复用 :class:`OpenAIProvider` 的传输层，只覆盖三件事：默认端点、
密钥解析（``ARK_API_KEY`` > ``VOLCENGINE_API_KEY`` > ``LLM_API_KEY`` > 保险库）
与默认模型。不新增第二套 HTTP 实现。
"""

from __future__ import annotations

import os

from yuleosh.llm.providers.base import LLMConfig
from yuleosh.llm.providers.openai import OpenAIProvider
from yuleosh.secret_vault import get_provider_secret, resolve_provider_api_key

DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/coding/v3"
# 方舟「Coding Plan」端点下验证可用的通用模型；可在设置里换成任意已开通模型。
DEFAULT_API_MODEL = "doubao-seed-2-2-turbo-261215"


class VolcengineProvider(OpenAIProvider):
    """火山引擎方舟（Bob/Ark）— OpenAI 兼容 chat completions。"""

    provider_name = "volcengine"
    DEFAULT_BASE_URL = DEFAULT_BASE_URL
    DEFAULT_API_MODEL = DEFAULT_API_MODEL
    API_KEY_ENV = ("ARK_API_KEY", "VOLCENGINE_API_KEY", "LLM_API_KEY")
    is_skeleton = False

    def _resolve_api_key(self) -> str:
        key = resolve_provider_api_key("volcengine")
        if key:
            return key
        for env in self.API_KEY_ENV:
            value = os.environ.get(env, "").strip()
            if value:
                return value
        return ""

    def _resolve_base_url(self) -> str:
        explicit = (
            self._base_url_override
            or os.environ.get("ARK_BASE_URL")
            or os.environ.get("VOLCENGINE_BASE_URL")
        )
        if explicit:
            return str(explicit).strip()
        provider_env = os.environ.get("YULEOSH_LLM_PROVIDER", "").strip().lower()
        if provider_env in ("", "volcengine"):
            env_base = os.environ.get("LLM_BASE_URL", "").strip()
            if env_base:
                return env_base
        vault_base = get_provider_secret("volcengine", "LLM_BASE_URL") or ""
        return vault_base.strip() or DEFAULT_BASE_URL

    def _resolve_model(self, config: LLMConfig) -> str:
        return (
            config.model
            or os.environ.get("LLM_MODEL", "").strip()
            or DEFAULT_API_MODEL
        )

    def _missing_key_message(self) -> str:
        return (
            "Volcengine provider (volcengine): 缺少 API key，请配置环境变量 "
            "ARK_API_KEY / VOLCENGINE_API_KEY / LLM_API_KEY，或在「API 密钥」页写入保险库"
        )
