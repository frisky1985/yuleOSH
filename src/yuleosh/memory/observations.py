# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Observations — consolidated, evidence-backed beliefs (Hindsight concept).

Related facts are clustered (by entity + content similarity) into one
observation. Each observation keeps its supporting evidence
(fact_id + quote + weight) and a ``proof_count``.

Key invariant (Hindsight): new evidence REFINES an existing observation —
the belief is never silently overwritten. Refining only appends evidence
and increments proof_count. Use ``set_obsolete`` / explicit update if a
belief must change.
"""
from __future__ import annotations

from datetime import UTC, datetime

from yuleosh.memory.distill import similarity
from yuleosh.memory.store import MemoryStore


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Consolidator:
    """Cluster facts into observations and refine them with new evidence."""

    def __init__(self, store: MemoryStore, similarity_threshold: float = 0.7):
        self._store = store
        self.threshold = similarity_threshold

    # ── clustering ──────────────────────────────────────────────────
    def _cluster(self, facts: list[dict], threshold: float) -> list[list[dict]]:
        clusters: list[list[dict]] = []
        for f in facts:
            placed = False
            for c in clusters:
                if any(similarity(f["content"], x["content"]) >= threshold
                       for x in c):
                    c.append(f)
                    placed = True
                    break
            if not placed:
                clusters.append([f])
        return clusters

    # ── evidence helpers ────────────────────────────────────────────
    def _evidence_for(self, obs_id: int) -> list[dict]:
        conn = self._store._get_conn()
        rows = conn.execute(
            "SELECT * FROM observation_evidence WHERE observation_id = ? "
            "ORDER BY weight DESC, id", (obs_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def _has_evidence(self, obs_id: int, fact_id: int) -> bool:
        conn = self._store._get_conn()
        return conn.execute(
            "SELECT 1 FROM observation_evidence WHERE observation_id = ? AND fact_id = ?",
            (obs_id, fact_id),
        ).fetchone() is not None

    def _add_evidence(self, obs_id: int, fact: dict) -> None:
        if self._has_evidence(obs_id, fact["id"]):
            return
        conn = self._store._get_conn()
        conn.execute(
            "INSERT INTO observation_evidence "
            "(observation_id, fact_id, quote, weight, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (obs_id, fact["id"], fact["content"],
             float(fact.get("trust", 0.5) or 0.5), _now()),
        )

    # ── observation lookup / create / refine ────────────────────────
    def _find_existing(self, bank_id: str, entity: str, belief: str,
                       threshold: float) -> dict | None:
        conn = self._store._get_conn()
        rows = conn.execute(
            "SELECT * FROM observations WHERE bank_id = ? AND entity = ? "
            "AND status = 'active'",
            (bank_id, entity),
        ).fetchall()
        for r in rows:
            if similarity(belief, r["belief"]) >= threshold:
                return dict(r)
        return None

    def _create(self, bank_id: str, entity: str, belief: str,
                cluster: list[dict]) -> int:
        conn = self._store._get_conn()
        now = _now()
        cur = conn.execute(
            "INSERT INTO observations (bank_id, entity, belief, proof_count, "
            "status, created_at, updated_at, last_refined_at) "
            "VALUES (?, ?, ?, ?, 'active', ?, ?, ?)",
            (bank_id, entity, belief, len(cluster), now, now, now),
        )
        obs_id = cur.lastrowid
        for f in cluster:
            self._add_evidence(obs_id, f)
        return obs_id

    def _refine(self, obs: dict, cluster: list[dict]) -> int:
        """Append new evidence; return number of evidence rows added."""
        added = 0
        for f in cluster:
            if not self._has_evidence(obs["id"], f["id"]):
                self._add_evidence(obs["id"], f)
                added += 1
        if added:
            conn = self._store._get_conn()
            proof = conn.execute(
                "SELECT COUNT(*) FROM observation_evidence WHERE observation_id = ?",
                (obs["id"],),
            ).fetchone()[0]
            conn.execute(
                "UPDATE observations SET proof_count = ?, last_refined_at = ?, "
                "updated_at = ? WHERE id = ?",
                (proof, _now(), _now(), obs["id"]),
            )
        return added

    # ── public API ──────────────────────────────────────────────────
    def consolidate(self, fact_ids: list[int] | None = None,
                    bank_id: str = "default",
                    similarity_threshold: float | None = None) -> dict:
        """Cluster active facts into observations; create or refine.

        Returns ``{created, refined, observation_ids, facts}``.
        """
        threshold = (self.threshold if similarity_threshold is None
                     else similarity_threshold)
        facts = self._store.list_facts(
            include_archived=False, limit=2000, bank_id=bank_id)
        if fact_ids is not None:
            idset = set(fact_ids)
            facts = [f for f in facts if f["id"] in idset]

        groups: dict[str, list[dict]] = {}
        for f in facts:
            groups.setdefault(f.get("entity") or "__ungrouped__", []).append(f)

        created = refined = 0
        obs_ids: list[int] = []
        for entity, group in groups.items():
            clusters = self._cluster(group, threshold)
            for cluster in clusters:
                cluster.sort(key=lambda x: float(x.get("trust", 0) or 0),
                             reverse=True)
                belief = cluster[0]["content"]
                existing = self._find_existing(bank_id, entity, belief, threshold)
                if existing is None:
                    obs_id = self._create(bank_id, entity, belief, cluster)
                    created += 1
                else:
                    self._refine(existing, cluster)
                    refined += 1
                    obs_id = existing["id"]
                obs_ids.append(obs_id)
        self._store._get_conn().commit()
        return {"created": created, "refined": refined,
                "observation_ids": obs_ids, "facts": len(facts)}

    def refine_observation(self, obs_id: int, new_fact_id: int) -> dict | None:
        fact = self._store.get_fact(new_fact_id)
        if fact is None:
            return None
        obs = self.get_observation(obs_id)
        if obs is None:
            return None
        self._refine(obs, [fact])
        self._store._get_conn().commit()
        return self.get_observation(obs_id)

    def get_observation(self, obs_id: int) -> dict | None:
        conn = self._store._get_conn()
        row = conn.execute(
            "SELECT * FROM observations WHERE id = ?", (obs_id,)
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["evidence"] = self._evidence_for(obs_id)
        return d

    def list_observations(self, bank_id: str = "default",
                          entity: str | None = None,
                          limit: int = 50) -> list[dict]:
        conn = self._store._get_conn()
        clauses = ["status = 'active'", "bank_id = ?"]
        params: list = [bank_id]
        if entity:
            clauses.append("entity = ?")
            params.append(entity)
        where = " AND ".join(clauses)
        rows = conn.execute(
            f"SELECT * FROM observations WHERE {where} "
            "ORDER BY proof_count DESC, updated_at DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["evidence"] = self._evidence_for(r["id"])
            out.append(d)
        return out
