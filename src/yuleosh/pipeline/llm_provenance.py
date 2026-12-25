#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""LLM 调用溯源（provenance）—— 让每一步 LLM 产出可追溯、可对账。

设计目标（不改变既有运行结论）：

* **默认档（record）**：只记录，不改参数、不阻断任何步骤。每条 LLM 调用
  落一条 provenance 记录（模型/提供方/参数/prompt 摘要/输出摘要/用量/耗时/
  状态），产物与调用按 SHA-256 绑定。
* **严格档（strict）**：``--strict-audit`` / ``YULEOSH_LLM_STRICT_AUDIT=1`` /
  ``ci-config.yaml`` 的 ``llm.strict_audit: true`` 触发。调用参数固定为
  greedy（temperature=0 / top_p=1 / seed 固定），并强制证据完整：缺记录、
  参数漂移、产物与记录哈希不符 → 该步骤 failed（走既有 fail-closed 链路）。

证据形态：

* ``session.llm_calls`` / ``session.llm_artifact_bindings`` —— 进程内状态，
  随 ``session.json`` 落盘；
* ``<session_dir>/llm-provenance.json`` —— 侧车证据，调用记录带哈希链
  （``prev_sha`` → ``record_sha``），可离线复算、可检出篡改。

对账规则 R1–R7（见 :func:`audit_run`）：

  R1 每次 LLM 调用留痕且字段完整
  R2 call_id 唯一、seq 从 1 连续
  R3 记录哈希链可复算（防篡改）
  R4 参数可复算（determinism 与 temperature/seed 自洽）
  R5 严格档参数必须等于固定 greedy 参数
  R6 产物绑定存在且哈希与当前文件一致；无孤儿记录
  R7 侧车证据与 session 内记录一致
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime
from pathlib import Path

SCHEMA = "yuleosh-llm-provenance/1.0"
SIDECAR_NAME = "llm-provenance.json"

POLICY_RECORD = "record"
POLICY_STRICT = "strict"

# 严格档要求「参数不得漂移」；env / ci-config / CLI 三处任一开启即生效。
STRICT_AUDIT_ENV = "YULEOSH_LLM_STRICT_AUDIT"

# 严格档固定参数（greedy 解码）。provider 不支持 seed 时 determinism 记
# "greedy"，仍可复算（temperature=0 已消除采样随机性）。
STRICT_PARAMS = {
    "temperature": 0.0,
    "top_p": 1.0,
    "seed": 0,
    "max_tokens": 4096,
}

REQUIRED_CALL_FIELDS = (
    "call_id", "seq", "step_key", "ts", "provider", "model", "params",
    "determinism", "prompt", "output", "usage", "status", "policy",
    "prev_sha", "record_sha",
)

_PARAM_KEYS = ("temperature", "top_p", "max_tokens", "seed")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def sha256_text(text: str) -> str:
    """文本的 SHA-256（用于 prompt / 输出的摘要指纹）。"""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json(data: dict) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def compute_record_sha(record: dict, prev_sha: str = "") -> str:
    """单条记录的哈希：canonical(记录去 record_sha) + 前一条哈希。

    与 ``audit.model`` 的链式哈希同构：任何字段（含参数、输出摘要）被改写，
    或前序记录被替换，都会让后续链断裂。
    """
    payload = {k: v for k, v in record.items() if k != "record_sha"}
    return hashlib.sha256(
        (_canonical_json(payload) + "|" + (prev_sha or "")).encode("utf-8")
    ).hexdigest()


def classify_determinism(temperature, seed) -> str:
    """把调用参数归类为 greedy / seeded / sampled。

    * temperature == 0 → ``greedy``（不采样，seed 无意义）
    * seed 非空          → ``seeded``
    * 其余              → ``sampled``（结果不可复现，仅留痕）
    """
    try:
        temp = float(temperature) if temperature is not None else None
    except (TypeError, ValueError):
        temp = None
    if temp == 0.0:
        return "greedy"
    if seed is not None:
        return "seeded"
    return "sampled"


# ---------------------------------------------------------------------------
# 策略解析：record（默认） / strict
# ---------------------------------------------------------------------------

def _env_strict() -> bool:
    return os.environ.get(STRICT_AUDIT_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _ci_strict(ci_config) -> bool:
    llm = getattr(ci_config, "llm", None)
    return bool(getattr(llm, "strict_audit", False)) if llm is not None else False


def _session_strict(session) -> bool:
    config = getattr(session, "config", None)
    if not isinstance(config, dict):
        return False
    block = config.get("llm")
    return bool(block.get("strict_audit")) if isinstance(block, dict) else False


def resolve_policy(
    session=None,
    *,
    strict_audit: bool | None = None,
    ci_config=None,
    project_dir: str = "",
) -> dict:
    """解析当前运行的 provenance 策略。

    优先级：显式 ``strict_audit`` 参数（CLI） > 环境变量 > ci-config >
    session.config["llm"]。返回::

        {"mode": "strict"|"record", "source": "...", "params": {...}|None}

    ``params`` 仅在严格档给出固定参数；默认档为 ``None``（沿用调用方参数，
    只记录不干预）。
    """
    if strict_audit is None and ci_config is None and project_dir:
        # 延迟导入：只有真正需要时才读 ci-config（默认档不引入额外 I/O）。
        try:
            from yuleosh.ci.config import load_ci_config

            ci_config = load_ci_config(project_dir)
        except Exception:  # noqa: BLE001 — 配置不可读时按默认档处理
            ci_config = None

    source = ""
    if strict_audit is True:
        source = "cli"
    elif _env_strict():
        source = STRICT_AUDIT_ENV
    elif _ci_strict(ci_config):
        source = "ci-config"
    elif _session_strict(session):
        source = "session.config"

    if source:
        params = dict(STRICT_PARAMS)
        llm = getattr(ci_config, "llm", None) if ci_config is not None else None
        if llm is not None:
            for key in _PARAM_KEYS:
                value = getattr(llm, key, None)
                if value is not None:
                    params[key] = value
        return {"mode": POLICY_STRICT, "source": source, "params": params}
    return {"mode": POLICY_RECORD, "source": "default", "params": None}


def get_policy(session) -> dict:
    """读取（必要时解析并缓存到 session）本次运行的策略。"""
    policy = getattr(session, "llm_provenance_policy", None)
    if isinstance(policy, dict) and policy.get("mode"):
        return policy
    project_dir = getattr(session, "project_dir", "") or ""
    policy = resolve_policy(session, project_dir=str(project_dir))
    try:
        session.llm_provenance_policy = policy
    except Exception:  # pragma: no cover - 防御（只读 session 实现）
        pass
    return policy


def apply_policy(policy: dict | None, *, temperature=None, top_p=None,
                 max_tokens=None, seed=None) -> dict:
    """把策略落到本次调用参数上（严格档强制覆盖，默认档原样透传）。"""
    params = {
        "temperature": temperature,
        "top_p": top_p,
        "max_tokens": max_tokens,
        "seed": seed,
    }
    if isinstance(policy, dict) and policy.get("mode") == POLICY_STRICT:
        fixed = policy.get("params") or STRICT_PARAMS
        for key in _PARAM_KEYS:
            if fixed.get(key) is not None:
                params[key] = fixed[key]
    return params


# ---------------------------------------------------------------------------
# 记录
# ---------------------------------------------------------------------------

def _lock(session) -> object:
    """并行组多 worker 并发记录 —— session 级锁（懒创建）。"""
    lock = getattr(session, "_provenance_lock", None)
    if hasattr(lock, "__enter__") and hasattr(lock, "__exit__"):
        return lock
    lock = threading.RLock()
    try:
        session._provenance_lock = lock
    except Exception:  # pragma: no cover - 防御
        pass
    return lock


def get_calls(session) -> list[dict]:
    calls = getattr(session, "llm_calls", None)
    return calls if isinstance(calls, list) else []


def get_bindings(session) -> list[dict]:
    bindings = getattr(session, "llm_artifact_bindings", None)
    return bindings if isinstance(bindings, list) else []


def should_record(session) -> bool:
    """mock 运行的产物是占位内容，不是 LLM 产出 —— 不留痕、不参与对账。"""
    if getattr(session, "mock_mode", None) is True:
        return False
    return True


def record_call(
    session,
    *,
    step_key: str,
    system_prompt: str = "",
    user_prompt: str = "",
    content: str = "",
    model: str = "",
    provider: str = "",
    usage: dict | None = None,
    params: dict | None = None,
    duration_ms: int | None = None,
    status: str = "success",
    error: str = "",
) -> dict | None:
    """记录一次 LLM 调用，返回记录本身（mock 运行返回 None）。

    记录不修改任何 LLM 行为；侧车证据每次调用后原子落盘，进程崩溃也可回溯。
    """
    if not should_record(session):
        return None

    policy = get_policy(session)
    params = dict(params or {})
    usage = usage if isinstance(usage, dict) else {}
    call = {
        "call_id": "",
        "seq": 0,
        "run_id": str(getattr(session, "run_id", "") or ""),
        "step_key": str(step_key or ""),
        "ts": datetime.now().isoformat(),
        "provider": str(provider or ""),
        "model": str(model or ""),
        "params": {
            "temperature": params.get("temperature"),
            "top_p": params.get("top_p"),
            "max_tokens": params.get("max_tokens"),
            "seed": params.get("seed"),
        },
        "determinism": classify_determinism(
            params.get("temperature"), params.get("seed")
        ),
        "prompt": {
            "system_sha256": sha256_text(system_prompt),
            "system_chars": len(system_prompt or ""),
            "user_sha256": sha256_text(user_prompt),
            "user_chars": len(user_prompt or ""),
        },
        "output": (
            {"sha256": sha256_text(content), "chars": len(content or "")}
            if status == "success"
            else None
        ),
        "usage": {
            "prompt_tokens": int(usage.get("prompt_tokens", usage.get("prompt", 0)) or 0),
            "completion_tokens": int(
                usage.get("completion_tokens", usage.get("completion", 0)) or 0
            ),
            "total_tokens": int(usage.get("total_tokens", 0) or 0),
        },
        "duration_ms": int(duration_ms) if duration_ms is not None else None,
        "status": str(status or "success"),
        "error": str(error or ""),
        "policy": str(policy.get("mode") or POLICY_RECORD),
        "prev_sha": "",
        "record_sha": "",
    }

    with _lock(session):
        calls = get_calls(session)
        call["seq"] = len(calls) + 1
        call["call_id"] = f"{call['step_key']}#{call['seq']}"
        call["prev_sha"] = calls[-1].get("record_sha", "") if calls else ""
        call["record_sha"] = compute_record_sha(call, call["prev_sha"])
        if not isinstance(getattr(session, "llm_calls", None), list):
            session.llm_calls = []
        session.llm_calls.append(call)

    write_sidecar(session)
    return call


def bind_artifact(session, step_key: str, artifact_key: str, path: str) -> dict | None:
    """把产物与产生它的 LLM 调用绑定（记录产物 SHA-256）。

    步骤没有 LLM 调用（确定性步骤 / 缓存命中 / 断点续跑）时返回 None —
    这是合法状态，不是证据缺口。
    """
    if not should_record(session):
        return None
    calls = [c for c in get_calls(session) if c.get("step_key") == step_key]
    if not calls:
        return None
    target = Path(str(path))
    try:
        digest = _sha256_file(target)
        size = target.stat().st_size
    except OSError:
        return None

    binding = {
        "step_key": str(step_key),
        "artifact_key": str(artifact_key),
        "file": target.name,
        "sha256": digest,
        "size": size,
        "call_id": calls[-1].get("call_id", ""),
        "bound_at": datetime.now().isoformat(),
    }
    with _lock(session):
        if not isinstance(getattr(session, "llm_artifact_bindings", None), list):
            session.llm_artifact_bindings = []
        session.llm_artifact_bindings.append(binding)
    write_sidecar(session)
    return binding


def step_summary(session, step_key: str) -> dict:
    """单步骤的溯源摘要（写入 internal verification 证据，供审计阅读）。"""
    calls = [c for c in get_calls(session) if c.get("step_key") == step_key]
    bindings = [b for b in get_bindings(session) if b.get("step_key") == step_key]
    policy = get_policy(session) if calls else {"mode": POLICY_RECORD}
    return {
        "policy": str(policy.get("mode") or POLICY_RECORD),
        "calls": len(calls),
        "call_ids": [c.get("call_id", "") for c in calls],
        "determinism": sorted({c.get("determinism", "") for c in calls}),
        "artifact_bindings": [
            {"artifact_key": b.get("artifact_key", ""), "sha256": b.get("sha256", "")}
            for b in bindings
        ],
        "recorded": bool(calls) and bool(bindings or step_key not in _session_artifacts(session)),
    }


def _session_artifacts(session) -> dict:
    artifacts = getattr(session, "artifacts", None)
    return artifacts if isinstance(artifacts, dict) else {}


# ---------------------------------------------------------------------------
# 侧车证据
# ---------------------------------------------------------------------------

def sidecar_path(session_or_dir) -> Path:
    session_dir = getattr(session_or_dir, "session_dir", session_or_dir)
    return Path(str(session_dir)) / SIDECAR_NAME


def write_sidecar(session) -> Path | None:
    """原子写 ``<session_dir>/llm-provenance.json``（失败只告警，不阻断）。"""
    try:
        target = sidecar_path(session)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": SCHEMA,
            "run_id": str(getattr(session, "run_id", "") or ""),
            "policy": getattr(session, "llm_provenance_policy", None),
            "calls": get_calls(session),
            "artifact_bindings": get_bindings(session),
        }
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(tmp, target)
        return target
    except Exception:  # noqa: BLE001 — 证据写入不得影响 pipeline
        return None


def load_sidecar(session_dir) -> dict | None:
    path = sidecar_path(session_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------------------
# 对账 R1–R7
# ---------------------------------------------------------------------------

def _rule(rule_id: str, status: str, detail: str) -> dict:
    return {"id": rule_id, "status": status, "detail": detail}


def _load_session_payload(target) -> tuple[dict, str]:
    """接受 session 对象 / session 目录 / session.json 路径。"""
    if isinstance(target, (str, Path)):
        path = Path(str(target))
        if path.is_dir():
            path = path / "session.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"session.json must be a JSON object: {path}")
        return data, str(path.parent)
    payload = target.to_dict() if hasattr(target, "to_dict") else dict(target)
    session_dir = str(getattr(target, "session_dir", "") or "")
    return payload, session_dir


def audit_run(target, policy: dict | None = None) -> dict:
    """对一次运行做静态对账，返回 ``{status, rules, ...}``。

    ``status`` ∈ {pass, fail, skipped}；``skipped`` 表示 mock 运行 ——
    占位产物没有真实 LLM 调用，不参与对账。
    """
    session, session_dir = _load_session_payload(target)
    provenance = session.get("llm_provenance")
    if not isinstance(provenance, dict):
        provenance = {}
    calls = provenance.get("calls")
    calls = calls if isinstance(calls, list) else []
    bindings = provenance.get("artifact_bindings")
    bindings = bindings if isinstance(bindings, list) else []
    mode = str((policy or {}).get("mode") or (provenance.get("policy") or {}).get("mode")
               or POLICY_RECORD)
    strict = mode == POLICY_STRICT

    if session.get("mock_mode"):
        return {
            "schema": SCHEMA,
            "run_id": str(session.get("run_id") or ""),
            "policy": mode,
            "status": "skipped",
            "reason": "mock run: 占位产物没有真实 LLM 调用，不参与对账",
            "rules": [],
            "summary": {"calls": 0, "artifact_bindings": 0, "steps": 0},
        }

    rules: list[dict] = []

    # R1 —— 每次调用留痕且字段完整
    missing = []
    for idx, call in enumerate(calls):
        if not isinstance(call, dict):
            missing.append(f"#{idx + 1}:not-an-object")
            continue
        absent = [f for f in REQUIRED_CALL_FIELDS if f not in call]
        if absent:
            missing.append(f"{call.get('call_id') or f'#{idx + 1}'}:{','.join(absent)}")
    if missing:
        rules.append(_rule("R1", "fail", "记录字段缺失: " + "; ".join(missing[:5])))
    else:
        rules.append(_rule("R1", "pass", f"{len(calls)} 条调用记录字段完整"))

    # R2 —— call_id 唯一 + seq 从 1 连续
    seqs = [c.get("seq") for c in calls if isinstance(c, dict)]
    call_ids = [c.get("call_id") for c in calls if isinstance(c, dict)]
    expected = list(range(1, len(calls) + 1))
    if seqs != expected:
        rules.append(_rule("R2", "fail", f"seq 不连续: {seqs[:8]} != {expected[:8]}"))
    elif len(set(call_ids)) != len(call_ids):
        rules.append(_rule("R2", "fail", "call_id 重复"))
    else:
        rules.append(_rule("R2", "pass", "call_id 唯一、seq 连续"))

    # R3 —— 哈希链可复算
    broken = []
    prev = ""
    for call in calls:
        if not isinstance(call, dict):
            continue
        if call.get("prev_sha", "") != prev:
            broken.append(f"{call.get('call_id')}:prev_sha")
        elif compute_record_sha(call, prev) != call.get("record_sha"):
            broken.append(f"{call.get('call_id')}:record_sha")
        prev = str(call.get("record_sha") or "")
    if broken:
        rules.append(_rule("R3", "fail", "哈希链断裂: " + ", ".join(broken[:5])))
    else:
        rules.append(_rule("R3", "pass", "哈希链可复算"))

    # R4 —— 参数可复算（参数齐全且 determinism 自洽）
    drift = []
    for call in calls:
        if not isinstance(call, dict):
            continue
        params = call.get("params")
        if not isinstance(params, dict) or any(k not in params for k in _PARAM_KEYS):
            drift.append(f"{call.get('call_id')}:params")
            continue
        expected_det = classify_determinism(
            params.get("temperature"), params.get("seed")
        )
        if call.get("determinism") != expected_det:
            drift.append(
                f"{call.get('call_id')}:determinism={call.get('determinism')}"
                f"!={expected_det}"
            )
    if drift:
        rules.append(_rule("R4", "fail", "参数不可复算: " + ", ".join(drift[:5])))
    else:
        rules.append(_rule("R4", "pass", "参数完整且 determinism 自洽"))

    # R5 —— 严格档参数固定（默认档不干预，记 skipped）
    if not strict:
        rules.append(_rule("R5", "skip", "默认档：不约束调用参数（只记录）"))
    else:
        fixed = (policy or {}).get("params") or STRICT_PARAMS
        off = []
        for call in calls:
            if not isinstance(call, dict):
                continue
            params = call.get("params") or {}
            for key in _PARAM_KEYS:
                expected = fixed.get(key)
                if expected is None:
                    continue
                actual = params.get(key)
                if actual is None and key in ("top_p", "seed"):
                    # 旧 chat_completion 调用链只下发 temperature / max_tokens，
                    # 这两个参数没发出去就不算漂移（可复现性由 temperature=0 保证）。
                    continue
                if actual != expected:
                    off.append(
                        f"{call.get('call_id')}:{key}={actual}!={expected}"
                    )
        if off:
            rules.append(_rule("R5", "fail", "严格档参数漂移: " + ", ".join(off[:5])))
        else:
            rules.append(_rule("R5", "pass", "严格档调用参数与固定 greedy 参数一致"))

    # R6 —— 产物绑定与哈希一致；无孤儿记录
    artifacts = session.get("artifacts")
    artifacts = artifacts if isinstance(artifacts, dict) else {}
    steps = session.get("steps")
    steps = steps if isinstance(steps, list) else []
    step_status = {
        str(s.get("name") or ""): str(s.get("status") or "") for s in steps
        if isinstance(s, dict)
    }
    known_steps = set(step_status) or {str(c.get("step_key")) for c in calls if isinstance(c, dict)}
    orphans = sorted({
        str(c.get("step_key")) for c in calls
        if isinstance(c, dict) and str(c.get("step_key")) not in known_steps
    })
    problems = [f"孤儿记录: {key}" for key in orphans]

    by_artifact = {
        str(b.get("artifact_key")): b for b in bindings if isinstance(b, dict)
    }
    for key, raw_path in artifacts.items():
        step_key = str(key)
        if not any(bool(c.get("step_key") == step_key) for c in calls if isinstance(c, dict)):
            continue  # 确定性步骤 / 缓存命中 / 续跑：无 LLM 调用即无需绑定
        if step_status.get(step_key) not in ("completed", "cached"):
            continue
        binding = by_artifact.get(step_key)
        if binding is None:
            problems.append(f"{step_key}:缺少产物绑定")
            continue
        path = Path(str(raw_path))
        if not path.is_file():
            problems.append(f"{step_key}:产物文件缺失")
            continue
        try:
            actual = _sha256_file(path)
        except OSError:
            problems.append(f"{step_key}:产物不可读")
            continue
        if actual != binding.get("sha256"):
            problems.append(
                f"{step_key}:产物哈希不符 {str(binding.get('sha256'))[:12]}"
                f"≠{actual[:12]}"
            )
    if problems:
        rules.append(_rule("R6", "fail", "; ".join(problems[:5])))
    else:
        rules.append(_rule("R6", "pass", f"{len(by_artifact)} 条产物绑定哈希一致"))

    # R7 —— 侧车证据与 session 内记录一致
    sidecar = load_sidecar(session_dir) if session_dir else None
    if not calls:
        rules.append(_rule("R7", "skip", "本次运行没有 LLM 调用记录"))
    elif sidecar is None:
        rules.append(_rule(
            "R7",
            "fail" if strict else "warn",
            "侧车证据缺失: " + str(sidecar_path(session_dir)),
        ))
    else:
        side_calls = sidecar.get("calls")
        side_calls = side_calls if isinstance(side_calls, list) else []
        if [c.get("record_sha") for c in side_calls if isinstance(c, dict)] != [
            c.get("record_sha") for c in calls if isinstance(c, dict)
        ]:
            rules.append(_rule("R7", "fail", "侧车与 session 记录不一致"))
        else:
            rules.append(_rule("R7", "pass", "侧车证据与 session 记录一致"))

    failed = [r for r in rules if r["status"] == "fail"]
    return {
        "schema": SCHEMA,
        "run_id": str(session.get("run_id") or ""),
        "policy": mode,
        "status": "fail" if failed else "pass",
        "rules": rules,
        "summary": {
            "calls": len(calls),
            "artifact_bindings": len(bindings),
            "steps": len({str(c.get("step_key")) for c in calls if isinstance(c, dict)}),
            "failed_rules": [r["id"] for r in failed],
        },
    }


def audit_step(session, step_key: str) -> dict:
    """严格档的单步对账（orchestrator 在步骤收尾时调用）。

    返回 ``{"ok": bool, "problems": [...]}``；默认档永远 ``ok``（只记录）。
    """
    policy = get_policy(session)
    if policy.get("mode") != POLICY_STRICT or not should_record(session):
        return {"ok": True, "problems": [], "policy": policy.get("mode")}
    if not any(c.get("step_key") == step_key for c in get_calls(session)):
        return {"ok": True, "problems": [], "policy": policy.get("mode")}

    problems: list[str] = []
    calls = [c for c in get_calls(session) if c.get("step_key") == step_key]
    for call in calls:
        params = call.get("params") or {}
        for key, expected in (policy.get("params") or STRICT_PARAMS).items():
            if expected is None:
                continue
            actual = params.get(key)
            if actual is None and key in ("top_p", "seed"):
                # 调用链不下发该参数（旧 chat_completion 路径）→ 不算漂移。
                continue
            if actual != expected:
                problems.append(f"{call.get('call_id')}: {key}={actual}≠{expected}")

    artifacts = _session_artifacts(session)
    if step_key in artifacts:
        bindings = [b for b in get_bindings(session) if b.get("step_key") == step_key]
        if not bindings:
            problems.append(f"{step_key}: 缺少产物绑定")
        else:
            try:
                actual = _sha256_file(artifacts[step_key])
            except OSError:
                problems.append(f"{step_key}: 产物不可读")
            else:
                if actual != bindings[-1].get("sha256"):
                    problems.append(f"{step_key}: 产物哈希与记录不符")
    return {"ok": not problems, "problems": problems, "policy": policy.get("mode")}
