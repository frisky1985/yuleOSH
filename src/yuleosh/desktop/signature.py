# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""审批电子签名（统一签名器）。

审批结论（评审签批、QA 批准、风险验收、问题验证、变更请求批准）都需要
可归责：签名记录签批人、角色、时间，并绑定被签批内容的 SHA-256。签批后
内容一旦被改动，签名即失效（``content_changed``），需重新签批。

签名摘要必须排除签批动作自身写入的派生字段（如 ``approval`` /
``status`` / ``updated_at``），否则签名会在写入的瞬间就自我失效。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Iterable


def content_digest(payload: dict, exclude: Iterable[str] = ()) -> str:
    """内容摘要：参与签名的是除派生字段外的全部实体内容。"""
    skip = set(exclude)
    content = {k: v for k, v in payload.items() if k not in skip}
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def build(kind: str, entity_id: str, payload: dict, exclude: Iterable[str],
          actor_id: str, role: str) -> dict:
    """构造绑定实体内容的电子签名。"""
    digest = content_digest(payload, exclude)
    signed_at = datetime.now().isoformat()
    body = {
        "kind": kind,
        "entity_id": entity_id,
        "actor_id": actor_id,
        "role": role,
        "signed_at": signed_at,
        "content_sha256": digest,
    }
    signature = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {
        "kind": kind,
        "actor_id": actor_id,
        "role": role,
        "signed_at": signed_at,
        "content_sha256": digest,
        "signature": signature,
    }


def state(signature: dict | None, payload: dict, exclude: Iterable[str]) -> dict:
    """校验签名：未签名 / 有效 / 内容已变更。"""
    sig = signature or {}
    signed = bool(sig.get("signature"))
    valid = bool(signed and sig.get("content_sha256") == content_digest(payload, exclude))
    return {
        "signed": signed,
        "signature_valid": valid,
        "signature_status": "signed" if signed else "unsigned",
        "unsigned_reason": "" if signed else str(sig.get("reason") or "未记录决策签名"),
        "content_changed": bool(signed and not valid),
        "signer_role": sig.get("role", ""),
        "signed_at": sig.get("signed_at", ""),
    }
