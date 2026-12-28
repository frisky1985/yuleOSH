"""LLM 输出预算（max_tokens）集中解析。

推理模型（doubao-seed-2-2 等）的 ``reasoning_tokens`` 与 ``content`` 共用
同一个 ``max_tokens`` 预算：需求文档越长，模型思考越久，留给正文的预算越
少，最终表现为 ``finish_reason=length`` 且正文为空或只剩半截。

因此长文档步骤不能沿用 4096 这类默认值，必须显式给出预算，并允许按步骤用
环境变量覆盖（不改变代码即可调大）：

解析优先级（高 → 低）：

1. ``YULEOSH_LLM_MAX_TOKENS_<STEP>`` — 单步骤覆盖，STEP 为步骤名大写、
   非字母数字替换为下划线（如 ``prd`` → ``YULEOSH_LLM_MAX_TOKENS_PRD``）；
2. ``YULEOSH_LLM_MAX_TOKENS`` — 全局覆盖，一次性调大所有步骤；
3. ``DEFAULT_MAX_TOKENS[step]`` — 内置默认值；
4. 调用点传入的 ``default``。

非法值（非整数、<= 0）会被忽略并告警，不影响流水线继续执行。
"""

from __future__ import annotations

import logging
import os
import re

log = logging.getLogger(__name__)

# 内置默认预算。依据：65 条需求的 spec 在 8192/14000/16000 处均实测截断，
# 推理模型的 reasoning 还会额外占用预算，故统一留出余量。
DEFAULT_MAX_TOKENS: dict[str, int] = {
    "super-analysis": 20000,
    "prd": 24000,
    "architecture": 20000,
    "development": 20000,
    "test-planning": 20000,
    "test-codegen": 20000,
}

GLOBAL_ENV = "YULEOSH_LLM_MAX_TOKENS"


def _env_key(step: str) -> str:
    return GLOBAL_ENV + "_" + re.sub(r"[^0-9A-Za-z]+", "_", step).upper()


def _read_env(key: str) -> int | None:
    raw = os.environ.get(key)
    if raw is None or not raw.strip():
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        log.warning("%s=%r 不是整数，已忽略", key, raw)
        return None
    if value <= 0:
        log.warning("%s=%r 必须为正整数，已忽略", key, raw)
        return None
    return value


def resolve_max_tokens(step: str, default: int | None = None) -> int:
    """Return the max_tokens budget for ``step`` (env > 内置默认 > default)."""
    for key in (_env_key(step), GLOBAL_ENV):
        value = _read_env(key)
        if value is not None:
            return value
    if step in DEFAULT_MAX_TOKENS:
        return DEFAULT_MAX_TOKENS[step]
    if default is not None:
        return default
    return 4096
