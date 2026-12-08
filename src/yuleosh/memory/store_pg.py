# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""yuleOSH Memory — PostgreSQL backend (SaaS / multi-tenant deployments).

Selected automatically by :class:`~yuleosh.memory.store.MemoryStore` when
``YULEOSH_DB_URL`` is a ``postgresql://`` DSN.  An explicit ``db_path``
always stays on SQLite, so local tools and tests are unaffected.

Rather than duplicating the memory logic, this module subclasses
:class:`MemoryStore` and overrides only what is dialect-specific:

* connection (psycopg2, per-thread, explicit transactions)
* schema (BIGSERIAL / DOUBLE PRECISION, no FTS5 virtual tables)
* full-text retrieval (``tsvector`` + GIN instead of FTS5)

Everything else (remember / recall / list_facts / observations / mental
models / banks / usage log …) runs unchanged through :class:`_PGConn`, a
thin DB-API adapter that:

* rewrites ``?`` placeholders to ``%s`` (quote-aware)
* maps ``LIKE`` to ``ILIKE`` (SQLite ``LIKE`` is case-insensitive for ASCII)
* maps ``INSERT OR IGNORE`` to ``ON CONFLICT DO NOTHING``
* appends ``RETURNING id`` so ``cursor.lastrowid`` keeps working
* returns rows supporting both ``row["col"]`` and ``row[0]`` (sqlite3.Row)

Requires the optional ``saas`` extra (``psycopg2-binary``).  When psycopg2
is absent, :class:`MemoryStore` logs a warning and falls back to SQLite.

Note on Chinese text: PostgreSQL's built-in ``simple`` text-search config
does not tokenise CJK.  Keyword/search results for Chinese therefore come
from the ``ILIKE`` strategies (facts) and the substring fallback (sessions);
install ``zhparser``/``pg_jieba`` and switch the config for true CJK FTS.
"""
from __future__ import annotations

import logging
import os
import re
import threading

from yuleosh.memory.store import MemoryStore

log = logging.getLogger("yuleosh.memory.store_pg")

# Tables whose INSERTs have a BIGSERIAL ``id`` we may want back.
_ID_TABLES = {
    "memory_facts",
    "session_logs",
    "memory_usage_log",
    "distill_runs",
    "observations",
    "observation_evidence",
    "mental_models",
}

_INSERT_OR_IGNORE_RE = re.compile(
    r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+([A-Za-z_]\w*)", re.IGNORECASE
)
_INSERT_RE = re.compile(
    r"^\s*INSERT\s+(?:OR\s+IGNORE\s+)?INTO\s+([A-Za-z_]\w*)", re.IGNORECASE
)
_LIKE_RE = re.compile(r"\bLIKE\b", re.IGNORECASE)


def _replace_placeholders(sql: str) -> str:
    """Rewrite ``?`` to ``%s`` while leaving quoted literals untouched."""
    out: list[str] = []
    i = 0
    n = len(sql)
    in_str = False
    while i < n:
        ch = sql[i]
        if in_str:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and sql[i + 1] == "'":  # escaped ''
                    out.append(sql[i + 1])
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            out.append(ch)
        elif ch == "?":
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _translate(sql: str) -> tuple[str, bool]:
    """Translate SQLite-flavoured SQL to PostgreSQL.

    Returns ``(sql, wants_returning_id)``.
    """
    body = sql
    ignore = False
    m = _INSERT_OR_IGNORE_RE.match(body)
    if m:
        ignore = True
        body = "INSERT INTO " + m.group(1) + body[m.end():]

    body = _replace_placeholders(body)
    body = _LIKE_RE.sub("ILIKE", body)
    body = body.rstrip().rstrip(";")

    upper = body.upper()
    if ignore and "ON CONFLICT" not in upper:
        body += " ON CONFLICT DO NOTHING"
        upper = body.upper()

    wants_id = False
    m2 = _INSERT_RE.match(body)
    if (
        m2
        and not ignore
        and "RETURNING" not in upper
        and m2.group(1).lower() in _ID_TABLES
    ):
        body += " RETURNING id"
        wants_id = True
    return body, wants_id


class _Row:
    """sqlite3.Row-compatible row: ``row["col"]``, ``row[0]``, ``dict(row)``."""

    __slots__ = ("_keys", "_vals", "_index")

    def __init__(self, keys, vals):
        self._keys = tuple(keys)
        self._vals = tuple(vals)
        self._index = {k: i for i, k in enumerate(self._keys)}

    def keys(self) -> list[str]:
        return list(self._keys)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._vals[key]
        return self._vals[self._index[key]]

    def get(self, key, default=None):
        idx = self._index.get(key)
        return default if idx is None else self._vals[idx]

    def __iter__(self):
        return iter(self._vals)

    def __len__(self) -> int:
        return len(self._vals)

    def __contains__(self, key) -> bool:
        return key in self._index

    def __repr__(self) -> str:  # pragma: no cover — debugging aid
        return f"<Row {dict(self)!r}>"


class _PGCursor:
    """Cursor wrapper exposing sqlite3-style ``lastrowid`` and row objects."""

    def __init__(self, cursor, lastrowid=None):
        self._cur = cursor
        self.lastrowid = lastrowid

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def _wrap(self, raw_rows):
        desc = self._cur.description or ()
        keys = [d[0] for d in desc]
        return [_Row(keys, tuple(r)) for r in raw_rows]

    def fetchone(self):
        raw = self._cur.fetchone()
        if raw is None:
            return None
        return self._wrap([raw])[0]

    def fetchall(self):
        return self._wrap(self._cur.fetchall())

    def __iter__(self):
        # sqlite3 cursors are iterable; a few call sites rely on that.
        return iter(self.fetchall())


class _PGConn:
    """Connection wrapper translating SQLite SQL to PostgreSQL on the fly."""

    def __init__(self, raw):
        self._conn = raw

    @property
    def closed(self) -> bool:
        return bool(self._conn.closed)

    def execute(self, sql: str, params=None) -> _PGCursor:
        translated, wants_id = _translate(sql)
        cur = self._conn.cursor()
        cur.execute(translated, params)
        lastrowid = None
        if wants_id:
            row = cur.fetchone()
            lastrowid = row[0] if row else None
        return _PGCursor(cur, lastrowid)

    def executescript(self, script: str) -> None:
        cur = self._conn.cursor()
        for stmt in (s.strip() for s in script.split(";")):
            if stmt:
                cur.execute(stmt)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


# ── Schema ─────────────────────────────────────────────────────────────

_SCHEMA_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS memory_facts (
        id BIGSERIAL PRIMARY KEY,
        entity TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'general',
        content TEXT NOT NULL,
        trust DOUBLE PRECISION NOT NULL DEFAULT 0.5,
        tags TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        recall_count INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        source TEXT NOT NULL DEFAULT '',
        source_reliability TEXT NOT NULL DEFAULT 'llm',
        verified_count INTEGER NOT NULL DEFAULT 0,
        last_used_at TEXT,
        distilled_at TEXT,
        bank_id TEXT NOT NULL DEFAULT 'default'
    )""",
    """CREATE TABLE IF NOT EXISTS session_logs (
        id BIGSERIAL PRIMARY KEY,
        session_key TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'note',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS memory_usage_log (
        id BIGSERIAL PRIMARY KEY,
        fact_id INTEGER NOT NULL,
        step TEXT NOT NULL DEFAULT '',
        ts TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'injected',
        FOREIGN KEY (fact_id) REFERENCES memory_facts(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS distill_runs (
        id BIGSERIAL PRIMARY KEY,
        run_at TEXT NOT NULL,
        days INTEGER NOT NULL DEFAULT 1,
        chunks INTEGER NOT NULL DEFAULT 0,
        candidates INTEGER NOT NULL DEFAULT 0,
        inserted INTEGER NOT NULL DEFAULT 0,
        deduped INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS memory_banks (
        bank_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        disposition TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS observations (
        id BIGSERIAL PRIMARY KEY,
        bank_id TEXT NOT NULL DEFAULT 'default',
        entity TEXT NOT NULL DEFAULT '',
        question TEXT NOT NULL DEFAULT '',
        belief TEXT NOT NULL,
        proof_count INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_refined_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS observation_evidence (
        id BIGSERIAL PRIMARY KEY,
        observation_id INTEGER NOT NULL,
        fact_id INTEGER,
        quote TEXT NOT NULL DEFAULT '',
        weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
        created_at TEXT NOT NULL,
        FOREIGN KEY (observation_id) REFERENCES observations(id) ON DELETE CASCADE,
        FOREIGN KEY (fact_id) REFERENCES memory_facts(id) ON DELETE SET NULL
    )""",
    """CREATE TABLE IF NOT EXISTS mental_models (
        id BIGSERIAL PRIMARY KEY,
        bank_id TEXT NOT NULL DEFAULT 'default',
        question TEXT NOT NULL,
        answer TEXT NOT NULL,
        source_observation_ids TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_refreshed_at TEXT,
        UNIQUE(bank_id, question)
    )""",
]

_INDEX_STATEMENTS = [
    "CREATE INDEX IF NOT EXISTS idx_memory_facts_entity ON memory_facts(entity)",
    "CREATE INDEX IF NOT EXISTS idx_memory_facts_category ON memory_facts(category)",
    "CREATE INDEX IF NOT EXISTS idx_memory_facts_trust ON memory_facts(trust)",
    "CREATE INDEX IF NOT EXISTS idx_memory_facts_status ON memory_facts(status)",
    "CREATE INDEX IF NOT EXISTS idx_memory_facts_bank ON memory_facts(bank_id)",
    "CREATE INDEX IF NOT EXISTS idx_session_logs_key ON session_logs(session_key)",
    "CREATE INDEX IF NOT EXISTS idx_memory_usage_fact ON memory_usage_log(fact_id)",
    "CREATE INDEX IF NOT EXISTS idx_memory_usage_step ON memory_usage_log(step, ts)",
    "CREATE INDEX IF NOT EXISTS idx_observations_bank_entity "
    "ON observations(bank_id, entity)",
    "CREATE INDEX IF NOT EXISTS idx_observations_status ON observations(status)",
    "CREATE INDEX IF NOT EXISTS idx_obs_evidence_obs "
    "ON observation_evidence(observation_id)",
    "CREATE INDEX IF NOT EXISTS idx_mental_models_bank ON mental_models(bank_id)",
]

_TVS_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_memory_facts_tsv "
    "ON memory_facts USING GIN (to_tsvector('simple', content))"
)

_SEED_DEFAULT_BANK = (
    "INSERT INTO memory_banks (bank_id, name, disposition, created_at) "
    "VALUES ('default', 'Default bank', '{}', ?) ON CONFLICT DO NOTHING"
)

# Additive columns for databases created before the reflective-distillation
# and Hindsight migrations (parity with the SQLite ``_ensure_column`` calls).
_ENSURE_COLUMNS = [
    ("memory_facts", "status", "TEXT NOT NULL DEFAULT 'active'"),
    ("memory_facts", "source", "TEXT NOT NULL DEFAULT ''"),
    ("memory_facts", "source_reliability", "TEXT NOT NULL DEFAULT 'llm'"),
    ("memory_facts", "verified_count", "INTEGER NOT NULL DEFAULT 0"),
    ("memory_facts", "last_used_at", "TEXT"),
    ("memory_facts", "distilled_at", "TEXT"),
    ("memory_facts", "bank_id", "TEXT NOT NULL DEFAULT 'default'"),
]


class MemoryStorePG(MemoryStore):
    """PostgreSQL-backed memory store with the same public API."""

    def __new__(cls, db_path=None):
        dsn = (os.environ.get("YULEOSH_DB_URL") or "").strip()
        if not dsn.startswith("postgresql://"):
            raise ValueError(
                "MemoryStorePG requires YULEOSH_DB_URL to be a "
                "postgresql:// connection string"
            )
        obj = object.__new__(cls)
        obj._dsn = dsn
        obj._local = threading.local()
        obj._init_db()
        return obj

    def __init__(self, db_path=None):
        # All initialisation happens in __new__ (mirrors PostgresStore).
        pass

    # ── Connection ─────────────────────────────────────────────────────

    def _get_conn(self) -> _PGConn:
        conn = getattr(self._local, "conn", None)
        if conn is None or conn.closed:
            import psycopg2

            raw = psycopg2.connect(self._dsn)
            raw.autocommit = False
            conn = _PGConn(raw)
            self._local.conn = conn
        return conn

    # ── Schema ─────────────────────────────────────────────────────────

    def _init_db(self):
        conn = self._get_conn()
        for stmt in _SCHEMA_STATEMENTS:
            conn.execute(stmt)
        conn.commit()
        for stmt in _INDEX_STATEMENTS:
            conn.execute(stmt)
        conn.commit()

        # GIN index on the computed tsvector is best-effort: a missing
        # privilege or an unsupported expression must not break setup.
        try:
            conn.execute(_TVS_INDEX)
            conn.commit()
        except Exception as exc:  # noqa: BLE001 — optional optimisation
            conn.rollback()
            log.warning("tsvector index unavailable (non-fatal): %s", exc)

        for table, column, ddl in _ENSURE_COLUMNS:
            self._ensure_column(conn, table, column, ddl)
        conn.execute(_SEED_DEFAULT_BANK, (_now(),))
        conn.commit()

    def _ensure_column(self, conn, table: str, column: str, ddl: str):
        """Idempotently add a column (PostgreSQL information_schema)."""
        row = conn.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name = ? AND column_name = ?",
            (table, column),
        ).fetchone()
        if row is None:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    # ── Retrieval (dialect-specific) ───────────────────────────────────

    def search_facts_bm25(self, tokens: list[str],
                          bank_id: str | None = None,
                          limit: int = 20) -> list[dict]:
        """Keyword retrieval via ``tsvector`` (FTS5 equivalent)."""
        if not tokens:
            return []
        expr = " OR ".join(t.replace("'", "") for t in tokens if t)
        if not expr:
            return []
        conn = self._get_conn()
        bank_clause = " AND bank_id = ?" if bank_id else ""
        params: list = [expr]
        if bank_id:
            params.append(bank_id)
        params.append(limit)
        sql = (
            "SELECT * FROM memory_facts WHERE status = 'active' "
            "AND to_tsvector('simple', content) "
            "@@ websearch_to_tsquery('simple', ?)"
            + bank_clause
            + " ORDER BY trust DESC LIMIT ?"
        )
        try:
            rows = conn.execute(sql, params).fetchall()
        except Exception as exc:  # noqa: BLE001 — degrade to LIKE strategy
            conn.rollback()
            log.warning("PostgreSQL fact search failed (degrading): %s", exc)
            return []
        return [dict(r) for r in rows]

    def search_sessions(self, query: str, limit: int = 20) -> list[dict]:
        """Full-text session search via ``ts_headline`` + substring fallback."""
        conn = self._get_conn()
        try:
            rows = conn.execute(
                "SELECT sl.id, sl.session_key, sl.content, sl.kind, "
                "       sl.created_at, "
                "       ts_headline('simple', sl.content, "
                "         websearch_to_tsquery('simple', ?), "
                "         'StartSel=[, StopSel=], MaxWords=12') AS snippet "
                "FROM session_logs sl "
                "WHERE to_tsvector('simple', sl.content) "
                "      @@ websearch_to_tsquery('simple', ?) "
                "ORDER BY sl.created_at DESC LIMIT ?",
                (query, query, limit),
            ).fetchall()
        except Exception as exc:  # noqa: BLE001 — degrade to LIKE
            conn.rollback()
            log.warning("PostgreSQL session search failed (degrading): %s", exc)
            rows = []

        results = [dict(r) for r in rows]
        if results:
            for r in results:
                r["snippet"] = r["snippet"] or r["content"][:120]
            return results

        # Substring fallback — also covers CJK (the 'simple' config does
        # not tokenise Chinese) and malformed queries.
        rows = conn.execute(
            "SELECT id, session_key, content, kind, created_at, "
            "       substr(content, 1, 120) AS snippet "
            "FROM session_logs WHERE content ILIKE ? "
            "ORDER BY created_at DESC LIMIT ?",
            (f"%{query}%", limit),
        ).fetchall()
        return [dict(r) for r in rows]


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="seconds")
