# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Unit tests for the PostgreSQL memory backend — fully offline.

A fake ``psycopg2`` module replays canned result sets, so no PostgreSQL
server is required (same convention as ``test_kg_store_pg_unit.py``).

Covers:
  - SQL dialect translation (? → %s, LIKE → ILIKE, INSERT OR IGNORE,
    RETURNING id, quote-aware placeholder handling)
  - sqlite3.Row-compatible row objects
  - backend dispatch (YULEOSH_DB_URL vs explicit db_path)
  - representative CRUD / search paths against the adapter
"""

import sys
import types

import pytest

from yuleosh.memory.store import MemoryStore
from yuleosh.memory.store_pg import MemoryStorePG, _Row, _translate


# ── Fake psycopg2 layer ────────────────────────────────────────────────

class FakeCursor:
    def __init__(self, conn):
        self._conn = conn
        self.description = None
        self._rows = []
        self._i = 0
        self.rowcount = 0

    def execute(self, sql, params=None):
        self._conn.executed.append((sql, params))
        cols, rows = self._conn.next_result()
        self.description = [(c,) for c in cols] if cols else None
        self._rows = list(rows)
        self._i = 0
        self.rowcount = len(self._rows)

    def fetchone(self):
        if self._i < len(self._rows):
            row = self._rows[self._i]
            self._i += 1
            return row
        return None

    def fetchall(self):
        rows = self._rows[self._i:]
        self._i = len(self._rows)
        return rows

    def close(self):
        pass


class FakeConn:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.executed = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = 0

    def next_result(self):
        if self.results:
            return self.results.pop(0)
        return ([], [])

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = 1


def install_fake_psycopg2(monkeypatch, conn):
    mod = types.ModuleType("psycopg2")
    mod.connect = lambda dsn: conn
    monkeypatch.setitem(sys.modules, "psycopg2", mod)
    return mod


@pytest.fixture
def pg_store(monkeypatch):
    conn = FakeConn()
    install_fake_psycopg2(monkeypatch, conn)
    monkeypatch.setenv("YULEOSH_DB_URL", "postgresql://u:p@h:5432/db")
    store = MemoryStore()
    assert isinstance(store, MemoryStorePG)
    conn.executed.clear()
    conn.results.clear()
    return store, conn


# ── Dialect translation ────────────────────────────────────────────────

def test_translate_placeholders_are_quote_aware():
    sql, _ = _translate("SELECT * FROM t WHERE a = ? AND b = 'x?y'")
    assert "a = %s" in sql
    assert "'x?y'" in sql


def test_translate_like_to_ilike():
    sql, _ = _translate(
        "SELECT * FROM t WHERE content LIKE ? AND tags NOT LIKE ?"
    )
    assert sql.count("ILIKE") == 2
    assert "NOT ILIKE" in sql


def test_translate_insert_or_ignore():
    sql, wants_id = _translate(
        "INSERT OR IGNORE INTO memory_banks (bank_id) VALUES (?)"
    )
    assert sql.startswith("INSERT INTO memory_banks")
    assert sql.endswith("ON CONFLICT DO NOTHING")
    assert "RETURNING" not in sql
    assert wants_id is False


def test_translate_insert_appends_returning_id():
    sql, wants_id = _translate(
        "INSERT INTO memory_facts (content) VALUES (?)"
    )
    assert sql.endswith("RETURNING id")
    assert wants_id is True


def test_translate_plain_select_untouched():
    sql, wants_id = _translate("SELECT COUNT(*) FROM memory_facts")
    assert sql == "SELECT COUNT(*) FROM memory_facts"
    assert wants_id is False


def test_translate_insert_non_id_table_skips_returning():
    sql, wants_id = _translate(
        "INSERT INTO memory_banks (bank_id) VALUES (?)"
    )
    assert "RETURNING" not in sql
    assert wants_id is False


# ── Row compatibility ──────────────────────────────────────────────────

def test_row_supports_key_index_and_dict():
    row = _Row(["id", "content"], (3, "abc"))
    assert row["id"] == 3
    assert row["content"] == "abc"
    assert row[0] == 3
    assert row[1] == "abc"
    assert dict(row) == {"id": 3, "content": "abc"}
    assert len(row) == 2
    assert list(row) == [3, "abc"]
    assert row.get("missing", "d") == "d"
    assert "id" in row


# ── Backend dispatch ───────────────────────────────────────────────────

def test_dispatch_to_pg_when_dsn_set(monkeypatch):
    conn = FakeConn()
    install_fake_psycopg2(monkeypatch, conn)
    monkeypatch.setenv("YULEOSH_DB_URL", "postgresql://u:p@h:5432/db")
    store = MemoryStore()
    assert isinstance(store, MemoryStorePG)
    # Schema DDL was issued on creation.
    assert any(
        "CREATE TABLE IF NOT EXISTS memory_facts" in sql
        for sql, _ in conn.executed
    )


def test_explicit_db_path_stays_sqlite(monkeypatch, tmp_path):
    install_fake_psycopg2(monkeypatch, FakeConn())
    monkeypatch.setenv("YULEOSH_DB_URL", "postgresql://u:p@h:5432/db")
    store = MemoryStore(db_path=str(tmp_path / "m.db"))
    assert not isinstance(store, MemoryStorePG)
    store.close()


def test_pg_requires_dsn(monkeypatch):
    monkeypatch.delenv("YULEOSH_DB_URL", raising=False)
    with pytest.raises(ValueError):
        MemoryStorePG()


# ── Representative operations ──────────────────────────────────────────

def test_remember_uses_returning_id(pg_store):
    store, conn = pg_store
    conn.results = [
        (["id"], [(7,)]),
        (["id", "entity", "category", "content", "trust", "tags",
          "created_at", "updated_at", "recall_count", "status", "source",
          "source_reliability", "verified_count", "last_used_at",
          "distilled_at", "bank_id"],
         [(7, "", "general", "hello", 0.5, "", "t", "t", 0, "active",
           "", "llm", 0, None, None, "default")]),
    ]
    fact = store.remember("hello")
    assert fact["id"] == 7
    assert fact["content"] == "hello"
    assert any("RETURNING id" in sql for sql, _ in conn.executed)


def test_stats_counts_with_positional_row(pg_store):
    store, conn = pg_store
    conn.results = [
        ([], [(2,)]),
        ([], [(1,)]),
        (["category", "n"], [("general", 2)]),
    ]
    st = store.stats()
    assert st["facts"] == 2
    assert st["sessions"] == 1
    assert st["by_category"] == {"general": 2}


def test_search_sessions_falls_back_to_ilike(pg_store):
    store, conn = pg_store
    conn.results = [
        ([], []),  # tsquery: no hits
        (["id", "session_key", "content", "kind", "created_at", "snippet"],
         [(1, "k", "hello world", "note", "2026-01-01", "hello")]),
    ]
    out = store.search_sessions("hello")
    assert out and out[0]["snippet"] == "hello"
    assert any("ILIKE" in sql for sql, _ in conn.executed)


def test_search_facts_bm25_translates_query(pg_store):
    store, conn = pg_store
    conn.results = [
        (["id", "content"], [(5, "postgres full text")]),
    ]
    out = store.search_facts_bm25(["postgres", "full"], limit=5)
    assert out == [{"id": 5, "content": "postgres full text"}]
    sql, params = conn.executed[-1]
    assert "websearch_to_tsquery" in sql
    assert "%s" in sql
    assert params[0] == "postgres OR full"
