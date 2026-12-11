# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Fused recall — 4 parallel strategies merged with RRF (Hindsight concept).

Strategies (no external deps):
  1. BM25 keyword  — memory_facts_fts (FTS5)
  2. Entity graph — same entity/category neighbours of LIKE hits
  3. Temporal     — created_at >= now - N days (only when asked)
  4. LIKE fallback— content/tags/entity LIKE (existing recall semantics)

Results merged with Reciprocal Rank Fusion (k=60), de-duped by fact id,
then tie-broken by trust DESC, updated_at DESC. This never mutates trust
or recall_count (reinforce-free, background-safe) — automated retrieval
must not pollute scores.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from yuleosh.memory.store import MemoryStore

RRF_K = 60


def _significant_tokens(query: str) -> list[str]:
    """Split a query into clean word tokens (len >= 2), capped.

    Punctuation / FTS5-special characters (e.g. trailing ``?``) are
    dropped so that both BM25 MATCH and LIKE matching stay robust.
    """
    return [t for t in re.split(r"\W+", query or "") if len(t) >= 2][:6]


class FusedRecall:
    """Four-strategy recall with RRF fusion over a MemoryStore."""

    def __init__(self, store: MemoryStore):
        self._store = store

    def _conn(self):
        return self._store._get_conn()

    # ── strategy 1: BM25 keyword (FTS5 / tsvector) ─────────────────
    def _bm25(self, query: str, bank_id: str | None, limit: int) -> list[dict]:
        tokens = _significant_tokens(query)
        if not tokens:
            return []
        # The store owns the dialect: FTS5 on SQLite, tsvector on PostgreSQL.
        return self._store.search_facts_bm25(tokens, bank_id=bank_id,
                                             limit=limit)

    # ── strategy 2: entity graph ────────────────────────────────────
    def _graph(self, query: str, bank_id: str | None, limit: int) -> list[dict]:
        tokens = _significant_tokens(query)
        if not tokens:
            return []
        conn = self._conn()
        bank_clause = " AND bank_id = ?" if bank_id else ""
        seed_clauses, params = [], []
        for t in tokens:
            seed_clauses.append("content LIKE ?")
            seed_clauses.append("tags LIKE ?")
            seed_clauses.append("entity LIKE ?")
            params += [f"%{t}%", f"%{t}%", f"%{t}%"]
        if bank_id:
            params.append(bank_id)
        rows = conn.execute(
            "SELECT DISTINCT entity, category FROM memory_facts "
            "WHERE status = 'active' AND (" + " OR ".join(seed_clauses) + ")"
            + bank_clause + " LIMIT 50",
            params,
        ).fetchall()
        entities = {r["entity"] for r in rows if r["entity"]}
        categories = {r["category"] for r in rows if r["category"]}
        if not entities and not categories:
            return []
        clauses, p = [], []
        if entities:
            clauses.append("entity IN (%s)" % ",".join("?" * len(entities)))
            p.extend(entities)
        if categories:
            clauses.append("category IN (%s)" % ",".join("?" * len(categories)))
            p.extend(categories)
        if bank_id:
            clauses.append("bank_id = ?")
            p.append(bank_id)
        where = " AND ".join(clauses)
        p.append(limit)
        rows = conn.execute(
            f"SELECT * FROM memory_facts WHERE status = 'active' AND {where} "
            f"ORDER BY trust DESC LIMIT ?", p,
        ).fetchall()
        return [dict(r) for r in rows]

    # ── strategy 3: temporal ────────────────────────────────────────
    def _temporal(self, query: str, bank_id: str | None,
                  days: int, limit: int) -> list[dict]:
        conn = self._conn()
        cutoff = (datetime.now(UTC) - timedelta(days=days)
                  ).isoformat(timespec="seconds")
        bank_clause = " AND bank_id = ?" if bank_id else ""
        params: list = [f"%{query}%", f"%{query}%", cutoff]
        if bank_id:
            params.append(bank_id)
        params.append(limit)
        rows = conn.execute(
            "SELECT * FROM memory_facts WHERE status = 'active' "
            "AND (content LIKE ? OR tags LIKE ?) AND created_at >= ?"
            + bank_clause + " ORDER BY created_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    # ── strategy 4: LIKE fallback ───────────────────────────────────
    def _like(self, query: str, bank_id: str | None, limit: int) -> list[dict]:
        hits = self._store.recall(query, limit=limit, reinforce=False,
                                  bank_id=bank_id)
        if hits:
            return hits
        tokens = _significant_tokens(query)
        if not tokens:
            return []
        conn = self._conn()
        clauses, params = [], []
        for t in tokens:
            clauses.append("content LIKE ?")
            params.append(f"%{t}%")
        # bank 限定必须 AND 在 OR 组之外；若拼进 clauses 会被 OR 掉，
        # 造成「内容匹配即可跨 bank」的隔离泄漏（第一性原理验收 F2/F4 发现）。
        where = "status = 'active' AND (" + " OR ".join(clauses) + ")"
        if bank_id:
            where += " AND bank_id = ?"
            params.append(bank_id)
        params.append(limit)
        rows = conn.execute(
            f"SELECT * FROM memory_facts WHERE {where} "
            "ORDER BY trust DESC LIMIT ?",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    # ── RRF merge ───────────────────────────────────────────────────
    @staticmethod
    def _rrf_merge(ranked_lists: list[list[dict]], k: int = RRF_K) -> list[dict]:
        scores: dict[int, float] = {}
        by_id: dict[int, dict] = {}
        for lst in ranked_lists:
            for rank, item in enumerate(lst):
                fid = item["id"]
                scores[fid] = scores.get(fid, 0.0) + 1.0 / (k + rank + 1)
                by_id.setdefault(fid, item)
        return sorted(
            by_id.values(),
            key=lambda i: (scores[i["id"]],
                           float(i.get("trust", 0) or 0),
                           i.get("updated_at") or ""),
            reverse=True,
        )

    # ── public API ──────────────────────────────────────────────────
    def recall_rich(self, query: str, bank_id: str | None = None,
                    limit: int = 20,
                    time_range_days: int | None = None,
                    bank_ids: list[str] | None = None) -> list[dict]:
        """Fused recall over one bank, or RRF-merged across several banks.

        ``bank_ids`` (v3) enables cross-bank fusion — e.g. a project bank
        ``project:{pid}`` plus its workspace shared bank ``ws:{wid}``. When
        omitted/empty the legacy single-bank behaviour is preserved
        (``bank_id=None`` means all banks, for backward compatibility).
        """
        if not query:
            return []
        banks: list[str | None]
        if bank_ids:
            # De-dupe while preserving order; empty ids are ignored.
            seen: set[str] = set()
            banks = []
            for b in bank_ids:
                if b and b not in seen:
                    seen.add(b)
                    banks.append(b)
        else:
            banks = [bank_id]
        lists: list[list[dict]] = []
        for bank in banks:
            lists.append(self._bm25(query, bank, limit))
            lists.append(self._graph(query, bank, limit))
            lists.append(self._like(query, bank, limit))
            if time_range_days:
                lists.append(self._temporal(query, bank, time_range_days, limit))
        merged = self._rrf_merge(lists)
        return merged[:limit]
