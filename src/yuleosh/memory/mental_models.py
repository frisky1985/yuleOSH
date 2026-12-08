# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Mental models / Pages — standing answers to questions (Hindsight concept).

A mental model is the bank's settled answer to a question.

* ``refresh`` synthesizes the answer from recalled observations + facts.
  By default it produces a deterministic summary (no LLM required); pass
  ``llm_fn(question, context)`` for LLM synthesis (same injection pattern
  as ``distill``). LLM failures fall back to the deterministic summary.
* ``get`` is a **pure DB read** — no retrieval, no LLM — so an agent can
  boot with settled knowledge cheaply.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime

from yuleosh.memory.recall import FusedRecall
from yuleosh.memory.store import MemoryStore


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _parse_ids(raw: str) -> list:
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except ValueError:
        return []


class MentalModelEngine:
    """Refresh and read standing answers (mental models) for a bank."""

    def __init__(self, store: MemoryStore):
        self._store = store
        self._recall = FusedRecall(store)

    def _synthesize(self, question: str, bank_id: str,
                    llm_fn) -> tuple[str, list[int]]:
        conn = self._store._get_conn()
        obs_rows = conn.execute(
            "SELECT * FROM observations WHERE bank_id = ? AND status = 'active' "
            "AND (belief LIKE ? OR entity LIKE ?) "
            "ORDER BY proof_count DESC LIMIT 8",
            (bank_id, f"%{question}%", f"%{question}%"),
        ).fetchall()
        facts = self._recall.recall_rich(question, bank_id=bank_id, limit=8)
        sources = [r["id"] for r in obs_rows]

        if llm_fn is not None:
            context = "\n".join(
                [f"- {r['belief']} (proof={r['proof_count']})" for r in obs_rows]
                + [f"- {f['content']}" for f in facts]
            )
            try:
                return llm_fn(question, context), sources
            except Exception:
                # fall through to deterministic summary
                pass

        lines: list[str] = []
        for r in obs_rows:
            lines.append(f"- {r['belief']}（证据 {r['proof_count']} 条）")
        for f in facts[:5]:
            if not any(f["content"] in ln for ln in lines):
                lines.append(f"- {f['content']}")
        if not lines:
            lines.append("- 暂无足够记忆回答该问题。")
        return "基于当前记忆的综合：\n" + "\n".join(lines), sources

    def refresh(self, question: str, bank_id: str = "default",
                llm_fn=None) -> dict:
        """Synthesize (or re-synthesize) the standing answer for ``question``."""
        answer, sources = self._synthesize(question, bank_id, llm_fn)
        conn = self._store._get_conn()
        now = _now()
        existing = conn.execute(
            "SELECT id FROM mental_models WHERE bank_id = ? AND question = ?",
            (bank_id, question),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE mental_models SET answer = ?, source_observation_ids = ?, "
                "updated_at = ?, last_refreshed_at = ? WHERE id = ?",
                (answer, json.dumps(sources), now, now, existing["id"]),
            )
            mm_id = existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO mental_models (bank_id, question, answer, "
                "source_observation_ids, created_at, updated_at, last_refreshed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (bank_id, question, answer, json.dumps(sources), now, now, now),
            )
            mm_id = cur.lastrowid
        conn.commit()
        return self.get(question, bank_id)

    def get(self, question: str, bank_id: str = "default") -> dict | None:
        """Pure DB read — no retrieval, no LLM."""
        conn = self._store._get_conn()
        row = conn.execute(
            "SELECT * FROM mental_models WHERE bank_id = ? AND question = ?",
            (bank_id, question),
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["source_observation_ids"] = _parse_ids(d.get("source_observation_ids"))
        return d

    def list(self, bank_id: str = "default", limit: int = 50) -> list[dict]:
        conn = self._store._get_conn()
        rows = conn.execute(
            "SELECT * FROM mental_models WHERE bank_id = ? "
            "ORDER BY updated_at DESC LIMIT ?", (bank_id, limit),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["source_observation_ids"] = _parse_ids(d.get("source_observation_ids"))
            out.append(d)
        return out
