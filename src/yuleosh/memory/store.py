
# @req RS-015
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT

"""yuleOSH Memory — structured fact store + session search.

Implements the Hermes-style memory capability for yuleOSH:

- **Fact Store**: cross-session structured facts with entity resolution,
  trust scoring, and relationship reasoning. Facts are remembered once and
  recalled by entity/category/content — the foundation for "the tool learns
  your project" behavior.
- **Session Search**: FTS5 full-text index over recorded session/decision
  logs, so past work is queryable from the CLI.

The store is SQLite-backed (thread-safe, WAL mode) at `.yuleosh/memory.db`.
"""

import difflib
import logging
import os
import re
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

log = logging.getLogger("yuleosh.memory.store")


def _now() -> str:
    """ISO-8601 UTC timestamp for records."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def normalize_text(s: str) -> str:
    """Normalize for similarity comparisons (deterministic dedup support).

    Lowercases, keeps word characters (incl. CJK), collapses whitespace.
    """
    if not s:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", str(s).lower())).strip()


class MemoryStore:
    """SQLite-backed fact + session memory store.

    Thread-safe (connection-per-thread). Uses WAL journaling. Schema is
    created idempotently — repeated setup never errors.
    """

    # ── Constants ────────────────────────────────────────────────────────

    DEFAULT_TRUST = 0.5          # neutral starting trust
    TRUST_DELTA = 0.1            # increment on each recall hit
    TRUST_MAX = 1.0
    TRUST_MIN = 0.0

    # ── Construction ─────────────────────────────────────────────────────

    def __new__(cls, db_path=None):
        """Dispatch to the PostgreSQL backend when ``YULEOSH_DB_URL`` is a DSN.

        An explicit ``db_path`` always means SQLite (tests and local tooling
        pin their own file), so only default construction honours the DSN —
        the same convention as :class:`yuleosh.store.Store`.
        """
        if cls is MemoryStore and db_path is None:
            dsn = os.environ.get("YULEOSH_DB_URL", "").strip()
            if dsn.startswith("postgresql://"):
                try:
                    from yuleosh.memory.store_pg import MemoryStorePG

                    return MemoryStorePG()
                except ImportError as exc:  # psycopg2 not installed
                    log.warning(
                        "YULEOSH_DB_URL set but PostgreSQL backend is "
                        "unavailable (%s); falling back to SQLite.", exc,
                    )
        return object.__new__(cls)

    def __init__(self, db_path: str | None = None):
        if db_path is None:
            env_db = os.environ.get("YULEOSH_MEMORY_DB")
            if env_db:
                db_path = env_db
            else:
                # Repo-local default: <repo>/.yuleosh/memory.db
                osh_home = Path(__file__).resolve().parent.parent.parent.parent
                db_path = str(osh_home / ".yuleosh" / "memory.db")
        self._db_path = db_path
        self._local = threading.local()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    # ── Connection management ────────────────────────────────────────────

    def _get_conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            conn = sqlite3.connect(self._db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return self._local.conn

    def close(self):
        if hasattr(self._local, "conn") and self._local.conn:
            self._local.conn.close()
            self._local.conn = None

    # ── Schema init (idempotent) ─────────────────────────────────────────

    def _init_db(self):
        conn = self._get_conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS memory_facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'general',
                content TEXT NOT NULL,
                trust REAL NOT NULL DEFAULT 0.5,
                tags TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                recall_count INTEGER NOT NULL DEFAULT 0,
                -- Reflective distillation (2026-08-19)
                status TEXT NOT NULL DEFAULT 'active',
                source TEXT NOT NULL DEFAULT '',
                source_reliability TEXT NOT NULL DEFAULT 'llm',
                verified_count INTEGER NOT NULL DEFAULT 0,
                last_used_at TEXT,
                distilled_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_memory_facts_entity
                ON memory_facts(entity);
            CREATE INDEX IF NOT EXISTS idx_memory_facts_category
                ON memory_facts(category);
            CREATE INDEX IF NOT EXISTS idx_memory_facts_trust
                ON memory_facts(trust);

            CREATE TABLE IF NOT EXISTS session_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_key TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'note',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_session_logs_key
                ON session_logs(session_key);

            -- FTS5 virtual table for full-text session search.
            -- External content table over session_logs. NOTE: external
            -- content tables do NOT auto-index — triggers keep the FTS
            -- index in sync on INSERT/DELETE.
            CREATE VIRTUAL TABLE IF NOT EXISTS session_logs_fts USING fts5(
                content,
                content='session_logs',
                content_rowid='id'
            );
            CREATE TRIGGER IF NOT EXISTS session_logs_ai AFTER INSERT ON session_logs BEGIN
                INSERT INTO session_logs_fts(rowid, content) VALUES (new.id, new.content);
            END;
            CREATE TRIGGER IF NOT EXISTS session_logs_ad AFTER DELETE ON session_logs BEGIN
                INSERT INTO session_logs_fts(session_logs_fts, rowid, content)
                VALUES ('delete', old.id, old.content);
            END;

            -- Usage log: which facts were injected into which pipeline step,
            -- and the step result that settled them (feedback loop, P3).
            CREATE TABLE IF NOT EXISTS memory_usage_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fact_id INTEGER NOT NULL,
                step TEXT NOT NULL DEFAULT '',
                ts TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'injected',
                FOREIGN KEY (fact_id) REFERENCES memory_facts(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_memory_usage_fact
                ON memory_usage_log(fact_id);
            CREATE INDEX IF NOT EXISTS idx_memory_usage_step
                ON memory_usage_log(step, ts);

            -- Distill run bookkeeping (P1).
            CREATE TABLE IF NOT EXISTS distill_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_at TEXT NOT NULL,
                days INTEGER NOT NULL DEFAULT 1,
                chunks INTEGER NOT NULL DEFAULT 0,
                candidates INTEGER NOT NULL DEFAULT 0,
                inserted INTEGER NOT NULL DEFAULT 0,
                deduped INTEGER NOT NULL DEFAULT 0,
                note TEXT NOT NULL DEFAULT ''
            );
        """)
        conn.commit()

        # Migration: additive columns for reflective distillation on stores
        # created before 2026-08-19 (CREATE TABLE IF NOT EXISTS does not
        # add columns to existing tables).
        self._ensure_column(conn, "memory_facts", "status",
                            "TEXT NOT NULL DEFAULT 'active'")
        self._ensure_column(conn, "memory_facts", "source",
                            "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "memory_facts", "source_reliability",
                            "TEXT NOT NULL DEFAULT 'llm'")
        self._ensure_column(conn, "memory_facts", "verified_count",
                            "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "memory_facts", "last_used_at", "TEXT")
        self._ensure_column(conn, "memory_facts", "distilled_at", "TEXT")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memory_facts_status "
            "ON memory_facts(status)"
        )
        conn.commit()

        # Backfill FTS index for any pre-existing rows (idempotent).
        conn.execute("INSERT INTO session_logs_fts(session_logs_fts) VALUES ('rebuild')")
        conn.commit()

        # ── Hindsight 沉淀迁移（2026-12-08）：banks / observations /
        #    mental_models / facts FTS5。全部幂等，不破坏现有数据。──────
        self._ensure_column(conn, "memory_facts", "bank_id",
                            "TEXT NOT NULL DEFAULT 'default'")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memory_facts_bank "
            "ON memory_facts(bank_id)"
        )
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS memory_banks (
                bank_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                disposition TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bank_id TEXT NOT NULL DEFAULT 'default',
                entity TEXT NOT NULL DEFAULT '',
                question TEXT NOT NULL DEFAULT '',
                belief TEXT NOT NULL,
                proof_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_refined_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_observations_bank_entity
                ON observations(bank_id, entity);
            CREATE INDEX IF NOT EXISTS idx_observations_status
                ON observations(status);
            CREATE TABLE IF NOT EXISTS observation_evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                observation_id INTEGER NOT NULL,
                fact_id INTEGER,
                quote TEXT NOT NULL DEFAULT '',
                weight REAL NOT NULL DEFAULT 1.0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (observation_id) REFERENCES observations(id) ON DELETE CASCADE,
                FOREIGN KEY (fact_id) REFERENCES memory_facts(id) ON DELETE SET NULL
            );
            CREATE INDEX IF NOT EXISTS idx_obs_evidence_obs
                ON observation_evidence(observation_id);
            CREATE TABLE IF NOT EXISTS mental_models (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bank_id TEXT NOT NULL DEFAULT 'default',
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                source_observation_ids TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_refreshed_at TEXT,
                UNIQUE(bank_id, question)
            );
            CREATE INDEX IF NOT EXISTS idx_mental_models_bank
                ON mental_models(bank_id);
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts USING fts5(
                content, content='memory_facts', content_rowid='id'
            );
            CREATE TRIGGER IF NOT EXISTS memory_facts_ai AFTER INSERT ON memory_facts BEGIN
                INSERT INTO memory_facts_fts(rowid, content) VALUES (new.id, new.content);
            END;
            CREATE TRIGGER IF NOT EXISTS memory_facts_ad AFTER DELETE ON memory_facts BEGIN
                INSERT INTO memory_facts_fts(memory_facts_fts, rowid, content)
                VALUES ('delete', old.id, old.content);
            END;
        """)
        # 预置 default bank（幂等）
        conn.execute(
            "INSERT OR IGNORE INTO memory_banks (bank_id, name, disposition, created_at) "
            "VALUES ('default', 'Default bank', '{}', ?)",
            (_now(),),
        )
        conn.commit()
        # 回填 facts FTS（幂等）
        conn.execute("INSERT INTO memory_facts_fts(memory_facts_fts) VALUES ('rebuild')")
        conn.commit()

    def _ensure_column(self, conn: sqlite3.Connection, table: str,
                       column: str, ddl: str):
        """Idempotently add a column to an existing table (SQLite migration)."""
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    # ── Fact CRUD ────────────────────────────────────────────────────────

    def remember(self, content: str, entity: str = "",
                 category: str = "general", tags: str = "",
                 trust: float | None = None,
                 source: str = "", source_reliability: str = "llm",
                 distilled_at: str | None = None,
                 bank_id: str | None = None) -> dict:
        """Store a new fact. Returns the created row dict.

        ``source_reliability`` ranks the origin of the fact
        (``human`` > ``external`` > ``llm``) — used by the reflector for
        conflict resolution. ``distilled_at`` marks facts produced by the
        daily distillation loop.
        """
        conn = self._get_conn()
        now = _now()
        t = self.DEFAULT_TRUST if trust is None else max(self.TRUST_MIN,
                                                         min(self.TRUST_MAX,
                                                             float(trust)))
        bank = bank_id or "default"
        cur = conn.execute(
            "INSERT INTO memory_facts "
            "(entity, category, content, trust, tags, created_at, updated_at, "
            " recall_count, status, source, source_reliability, "
            " verified_count, last_used_at, distilled_at, bank_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'active', ?, ?, 0, NULL, ?, ?)",
            (entity, category, content, t, tags, now, now,
             source, source_reliability, distilled_at, bank),
        )
        conn.commit()
        fid = cur.lastrowid
        if fid is None:
            # Extremely defensive — INSERT just succeeded, lastrowid is set.
            raise RuntimeError("memory fact insert did not return an id")
        return self.get_fact(fid)

    def get_fact(self, fact_id: int) -> dict | None:
        conn = self._get_conn()
        row = conn.execute("SELECT * FROM memory_facts WHERE id = ?",
                           (fact_id,)).fetchone()
        return dict(row) if row else None

    def list_facts(self, category: str | None = None,
                   entity: str | None = None,
                   limit: int = 50, offset: int = 0,
                   include_archived: bool = False,
                   bank_id: str | None = None) -> list[dict]:
        """List facts with optional filters. Ordered by trust DESC, newest first.

        Archived facts are excluded unless ``include_archived=True``.
        ``bank_id=None`` returns facts across all banks (backward compatible).
        """
        conn = self._get_conn()
        clauses, params = [], []
        if not include_archived:
            clauses.append("status = 'active'")
        if category:
            clauses.append("category = ?")
            params.append(category)
        if entity:
            clauses.append("entity = ?")
            params.append(entity)
        if bank_id:
            clauses.append("bank_id = ?")
            params.append(bank_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.extend([limit, offset])
        rows = conn.execute(
            f"SELECT * FROM memory_facts {where} "
            "ORDER BY trust DESC, updated_at DESC LIMIT ? OFFSET ?",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def recall(self, query: str, entity: str | None = None,
               category: str | None = None, limit: int = 20,
               reinforce: bool = True,
               bank_id: str | None = None) -> list[dict]:
        """Recall facts matching query text (LIKE over content/tags) with
        optional entity/category filters. Matching facts get a small trust
        bump (use-based reinforcement) unless ``reinforce=False``.

        ``reinforce=False`` is used by automated retrieval (e.g. LLM context
        injection) so background reads do not pollute trust scores — only
        explicit user recalls reinforce. ``bank_id=None`` searches all banks.
        """
        conn = self._get_conn()
        clauses = ["status = 'active'",
                   "(content LIKE ? OR tags LIKE ? OR entity LIKE ?)"]
        params = [f"%{query}%", f"%{query}%", f"%{query}%"]
        if entity:
            clauses.append("entity = ?")
            params.append(entity)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if bank_id:
            clauses.append("bank_id = ?")
            params.append(bank_id)
        where = " AND ".join(clauses)
        rows = conn.execute(
            f"SELECT * FROM memory_facts WHERE {where} "
            "ORDER BY trust DESC, updated_at DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        results = [dict(r) for r in rows]

        # Trust reinforcement: each hit increments recall_count + trust,
        # capped at TRUST_MAX. Facts used often become more trusted.
        if reinforce:
            for r in results:
                new_count = r["recall_count"] + 1
                new_trust = min(self.TRUST_MAX, r["trust"] + self.TRUST_DELTA)
                conn.execute(
                    "UPDATE memory_facts SET recall_count = ?, trust = ?, "
                    "updated_at = ? WHERE id = ?",
                    (new_count, new_trust, _now(), r["id"]),
                )
            conn.commit()
        return results

    def search_facts_bm25(self, tokens: list[str],
                          bank_id: str | None = None,
                          limit: int = 20) -> list[dict]:
        """Keyword (BM25) retrieval over active facts for ``tokens``.

        SQLite uses the FTS5 index; the PostgreSQL backend overrides this
        with ``tsvector``.  Malformed MATCH expressions (e.g. CJK-only
        tokens) degrade to an empty list — the LIKE strategy still covers
        the query.
        """
        if not tokens:
            return []
        match_expr = " OR ".join(tokens)
        conn = self._get_conn()
        bank_clause = " AND f.bank_id = ?" if bank_id else ""
        params: list = [match_expr]
        if bank_id:
            params.append(bank_id)
        params.append(limit)
        sql = (
            "SELECT f.* FROM memory_facts_fts "
            "JOIN memory_facts f ON f.id = memory_facts_fts.rowid "
            "WHERE memory_facts_fts MATCH ? AND f.status = 'active'"
            + bank_clause + " LIMIT ?"
        )
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []
        return [dict(r) for r in rows]

    def forget(self, fact_id: int) -> bool:
        """Delete a fact by id. Returns True if a row was removed."""
        conn = self._get_conn()
        cur = conn.execute("DELETE FROM memory_facts WHERE id = ?", (fact_id,))
        conn.commit()
        return cur.rowcount > 0

    def update_trust(self, fact_id: int, trust: float) -> dict | None:
        """Explicitly set trust for a fact."""
        conn = self._get_conn()
        t = max(self.TRUST_MIN, min(self.TRUST_MAX, float(trust)))
        cur = conn.execute(
            "UPDATE memory_facts SET trust = ?, updated_at = ? WHERE id = ?",
            (t, _now(), fact_id),
        )
        conn.commit()
        return self.get_fact(fact_id) if cur.rowcount > 0 else None

    def adjust_trust(self, fact_id: int, delta: float) -> dict | None:
        """Adjust trust by a relative delta (H1-2). +0.05 on pipeline success,
        −0.10 on failure. Clamped to [TRUST_MIN, TRUST_MAX]."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT trust FROM memory_facts WHERE id = ?", (fact_id,)
        ).fetchone()
        if row is None:
            return None
        new_trust = max(self.TRUST_MIN, min(self.TRUST_MAX, row["trust"] + delta))
        conn.execute(
            "UPDATE memory_facts SET trust = ?, updated_at = ? WHERE id = ?",
            (new_trust, _now(), fact_id),
        )
        conn.commit()
        return self.get_fact(fact_id)

    def adjust_trust_batch(self, fact_ids: list[int], delta: float) -> int:
        """Batch-adjust trust for multiple facts. Returns count updated."""
        updated = 0
        for fid in fact_ids:
            if self.adjust_trust(fid, delta) is not None:
                updated += 1
        return updated

    # ── Reflective distillation support (2026-08-19) ─────────────────────

    def archive_fact(self, fact_id: int) -> dict | None:
        """Move a fact to archived (recoverable, never deleted)."""
        conn = self._get_conn()
        cur = conn.execute(
            "UPDATE memory_facts SET status = 'archived', updated_at = ? "
            "WHERE id = ? AND status = 'active'",
            (_now(), fact_id),
        )
        conn.commit()
        return self.get_fact(fact_id) if cur.rowcount > 0 else None

    def unarchive_fact(self, fact_id: int) -> dict | None:
        """Restore an archived fact (recovery path)."""
        conn = self._get_conn()
        cur = conn.execute(
            "UPDATE memory_facts SET status = 'active', updated_at = ? "
            "WHERE id = ?",
            (_now(), fact_id),
        )
        conn.commit()
        return self.get_fact(fact_id) if cur.rowcount > 0 else None

    def remember_many(self, items: list[dict]) -> list[dict]:
        """Batch remember in a single transaction (distillation persist).

        Each item supports the same fields as :meth:`remember` plus
        ``source`` / ``source_reliability`` / ``distilled_at``. Rolls back
        the whole batch on failure.
        """
        if not items:
            return []
        conn = self._get_conn()
        now = _now()
        created: list[dict] = []
        try:
            for item in items:
                t = self.DEFAULT_TRUST if item.get("trust") is None else max(
                    self.TRUST_MIN,
                    min(self.TRUST_MAX, float(item.get("trust", self.DEFAULT_TRUST))),
                )
                bank = item.get("bank_id") or "default"
                cur = conn.execute(
                    "INSERT INTO memory_facts "
                    "(entity, category, content, trust, tags, created_at, updated_at, "
                    " recall_count, status, source, source_reliability, "
                    " verified_count, last_used_at, distilled_at, bank_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'active', ?, ?, 0, NULL, ?, ?)",
                    (
                        item.get("entity", ""),
                        item.get("category", "general"),
                        item["content"],
                        t,
                        item.get("tags", ""),
                        now,
                        now,
                        item.get("source", ""),
                        item.get("source_reliability", "llm"),
                        item.get("distilled_at") or now,
                        bank,
                    ),
                )
                fid = cur.lastrowid
                if fid is None:
                    raise RuntimeError("memory fact insert did not return an id")
                fact = self.get_fact(fid)
                if fact is None:
                    raise RuntimeError("memory fact row missing after insert")
                created.append(fact)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return created

    def find_similar(self, content: str, entity: str = "",
                     threshold: float = 0.85, limit: int = 5,
                     bank_id: str | None = None) -> list[dict]:
        """Find existing *active* facts similar to ``content``.

        Deterministic dedup support (difflib ratio on normalized text).
        Requires the same entity when one is given; otherwise a token
        pre-filter keeps the scan bounded. ``bank_id=None`` scans all banks.
        """
        norm = normalize_text(content)
        if not norm:
            return []
        conn = self._get_conn()
        bank_clause = " AND bank_id = ?" if bank_id else ""
        bank_param: list = [bank_id] if bank_id else []
        if entity:
            rows = conn.execute(
                "SELECT * FROM memory_facts WHERE entity = ? AND status = 'active'"
                + bank_clause + " ORDER BY trust DESC",
                (entity, *bank_param),
            ).fetchall()
        else:
            tokens = [t for t in re.split(r"\W+", norm) if len(t) >= 3][:3]
            if tokens:
                like = "%" + "%".join(tokens) + "%"
                rows = conn.execute(
                    "SELECT * FROM memory_facts WHERE content LIKE ? "
                    "AND status = 'active'" + bank_clause
                    + " ORDER BY trust DESC LIMIT 200",
                    (like, *bank_param),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memory_facts WHERE status = 'active'"
                    + bank_clause + " ORDER BY trust DESC LIMIT 200",
                    (*bank_param,),
                ).fetchall()
        out: list[dict] = []
        for r in rows:
            d = dict(r)
            if difflib.SequenceMatcher(
                None, norm, normalize_text(d["content"])
            ).ratio() >= threshold:
                out.append(d)
                if len(out) >= limit:
                    break
        return out

    def record_usage(self, fact_id: int, step: str = "",
                     status: str = "injected") -> dict:
        """Log that ``fact_id`` was injected into a pipeline step (P3)."""
        conn = self._get_conn()
        now = _now()
        cur = conn.execute(
            "INSERT INTO memory_usage_log (fact_id, step, ts, status) "
            "VALUES (?, ?, ?, ?)",
            (fact_id, step, now, status),
        )
        conn.execute(
            "UPDATE memory_facts SET last_used_at = ?, updated_at = ? "
            "WHERE id = ?",
            (now, now, fact_id),
        )
        conn.commit()
        return {"id": cur.lastrowid, "fact_id": fact_id, "step": step,
                "ts": now, "status": status}

    def list_usage(self, fact_id: int | None = None, step: str | None = None,
                   unsettled_only: bool = False, limit: int = 500) -> list[dict]:
        """List usage-log rows (optionally for a fact / step / unsettled only)."""
        conn = self._get_conn()
        clauses, params = [], []
        if fact_id is not None:
            clauses.append("fact_id = ?")
            params.append(fact_id)
        if step:
            clauses.append("step = ?")
            params.append(step)
        if unsettled_only:
            clauses.append("status = 'injected'")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM memory_usage_log {where} ORDER BY ts DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_usage_settled(self, usage_id: int, status: str) -> bool:
        """Settle an injected usage row with the step result (passed/failed/retry)."""
        conn = self._get_conn()
        cur = conn.execute(
            "UPDATE memory_usage_log SET status = ? "
            "WHERE id = ? AND status = 'injected'",
            (status, usage_id),
        )
        conn.commit()
        return cur.rowcount > 0

    def increment_verified(self, fact_id: int) -> dict | None:
        """Bump verified_count (each feedback settle = one verification)."""
        conn = self._get_conn()
        conn.execute(
            "UPDATE memory_facts SET verified_count = verified_count + 1, "
            "updated_at = ? WHERE id = ?",
            (_now(), fact_id),
        )
        conn.commit()
        return self.get_fact(fact_id)

    def record_distill_run(self, days: int = 1, chunks: int = 0,
                           candidates: int = 0, inserted: int = 0,
                           deduped: int = 0, note: str = "") -> dict:
        """Record a distillation run (observability + idempotency audit)."""
        conn = self._get_conn()
        cur = conn.execute(
            "INSERT INTO distill_runs "
            "(run_at, days, chunks, candidates, inserted, deduped, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_now(), days, chunks, candidates, inserted, deduped, note),
        )
        conn.commit()
        return {"id": cur.lastrowid, "days": days, "chunks": chunks,
                "candidates": candidates, "inserted": inserted,
                "deduped": deduped, "note": note}

    def stats(self) -> dict:
        """Return memory statistics."""
        conn = self._get_conn()
        total = conn.execute("SELECT COUNT(*) FROM memory_facts").fetchone()[0]
        sessions = conn.execute("SELECT COUNT(*) FROM session_logs").fetchone()[0]
        by_category = {
            r["category"]: r["n"]
            for r in conn.execute(
                "SELECT category, COUNT(*) AS n FROM memory_facts "
                "GROUP BY category ORDER BY n DESC"
            )
        }
        return {
            "facts": total,
            "sessions": sessions,
            "by_category": by_category,
        }

    # ── Session log CRUD ─────────────────────────────────────────────────

    def log_session(self, content: str, session_key: str = "",
                    kind: str = "note") -> dict:
        """Record a session/decision log entry (searchable via FTS5)."""
        conn = self._get_conn()
        now = _now()
        cur = conn.execute(
            "INSERT INTO session_logs (session_key, content, kind, created_at) "
            "VALUES (?, ?, ?, ?)",
            (session_key, content, kind, now),
        )
        conn.commit()
        return {"id": cur.lastrowid, "session_key": session_key,
                "content": content, "kind": kind, "created_at": now}

    def search_sessions(self, query: str, limit: int = 20) -> list[dict]:
        """Full-text search over session logs using FTS5."""
        conn = self._get_conn()
        try:
            rows = conn.execute(
                "SELECT sl.id, sl.session_key, sl.content, sl.kind, sl.created_at, "
                "       snippet(session_logs_fts, 0, '[', ']', '…', 12) AS snippet "
                "FROM session_logs_fts "
                "JOIN session_logs sl ON sl.id = session_logs_fts.rowid "
                "WHERE session_logs_fts MATCH ? "
                "ORDER BY sl.created_at DESC LIMIT ?",
                (query, limit),
            ).fetchall()
            results = [dict(r) for r in rows]
            for r in results:
                r["snippet"] = r["snippet"] or r["content"][:120]
            return results
        except sqlite3.OperationalError:
            # Malformed FTS query (e.g. stray quote) — fall back to LIKE.
            rows = conn.execute(
                "SELECT id, session_key, content, kind, created_at, "
                "       substr(content, 1, 120) AS snippet "
                "FROM session_logs WHERE content LIKE ? "
                "ORDER BY created_at DESC LIMIT ?",
                (f"%{query}%", limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_session_logs(self, days: int | None = None,
                          limit: int = 200) -> list[dict]:
        """List recent session logs, newest first (distillation input, P1).

        ``days`` filters by ``created_at >= now - days``. ``None`` returns
        the ``limit`` most recent rows regardless of age.
        """
        conn = self._get_conn()
        if days is not None:
            cutoff = (datetime.now(UTC) - timedelta(days=days)
                      ).isoformat(timespec="seconds")
            rows = conn.execute(
                "SELECT * FROM session_logs WHERE created_at >= ? "
                "ORDER BY created_at DESC LIMIT ?",
                (cutoff, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM session_logs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
