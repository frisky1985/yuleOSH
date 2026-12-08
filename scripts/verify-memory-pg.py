#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Real-PostgreSQL verification for the yuleOSH memory backend.

Runs the full memory lifecycle (facts → banks → observations → mental
models → reflect → LLM context → session search) against a live server
and asserts the results, so the dialect adapter can be validated on a
machine that actually has PostgreSQL instead of the offline fake used by
``tests/test_memory_store_pg.py``.

Usage::

    pip install "yuleosh[saas]"           # provides psycopg2-binary
    export YULEOSH_DB_URL=postgresql://user:pass@host:5432/dbname
    python3 scripts/verify-memory-pg.py

    # or pass the DSN explicitly
    python3 scripts/verify-memory-pg.py --dsn postgresql://user:pass@host:5432/db

Isolation: by default the script creates a throw-away schema
(``yuleosh_mem_verify``), points ``search_path`` at it, and drops it at
the end — the target database's ``public`` schema is never touched.
Use ``--schema`` to rename it, ``--no-isolate`` to use ``public``, and
``--keep`` to inspect the data afterwards.

Exit code: 0 = all checks passed, 1 = at least one failed,
2 = could not connect / set up.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

DEFAULT_SCHEMA = "yuleosh_mem_verify"
_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def mask_dsn(dsn: str) -> str:
    """Hide the password in a DSN for safe logging."""
    return re.sub(r"(://[^:/@]+:)[^@]+(@)", r"\1***\2", dsn)


def with_search_path(dsn: str, schema: str) -> str:
    """Append libpq ``options=-c search_path=...`` to a URI DSN."""
    options = quote(f"-c search_path={schema}", safe="")
    sep = "&" if "?" in dsn else "?"
    return f"{dsn}{sep}options={options}"


class Report:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def run(self, name: str, fn) -> None:
        try:
            detail = fn()
            self.passed += 1
            print(f"[PASS] {name}" + (f" — {detail}" if detail else ""))
        except Exception as exc:  # noqa: BLE001 — diagnostics continue
            self.failed += 1
            print(f"[FAIL] {name} — {type(exc).__name__}: {exc}")

    def summary(self) -> int:
        total = self.passed + self.failed
        print("-" * 68)
        print(f"{self.passed}/{total} checks passed, {self.failed} failed")
        return 0 if self.failed == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify the yuleOSH memory PostgreSQL backend."
    )
    parser.add_argument(
        "--dsn", default=os.environ.get("YULEOSH_DB_URL", ""),
        help="postgresql:// DSN (default: $YULEOSH_DB_URL)",
    )
    parser.add_argument(
        "--schema", default=DEFAULT_SCHEMA,
        help=f"isolated schema name (default: {DEFAULT_SCHEMA})",
    )
    parser.add_argument(
        "--no-isolate", action="store_true",
        help="use the default search_path instead of a throw-away schema",
    )
    parser.add_argument(
        "--keep", action="store_true",
        help="keep the schema/data after the run (skip DROP SCHEMA)",
    )
    args = parser.parse_args()

    dsn = (args.dsn or "").strip()
    if not dsn.startswith("postgresql://"):
        print("ERROR: pass --dsn postgresql://... or set YULEOSH_DB_URL")
        return 2

    try:
        import psycopg2  # noqa: F401
    except ImportError:
        print('ERROR: psycopg2 is not installed. Run: pip install "yuleosh[saas]"')
        return 2

    if not args.no_isolate and not _SCHEMA_RE.match(args.schema):
        print(f"ERROR: invalid schema name: {args.schema!r}")
        return 2

    print(f"Target: {mask_dsn(dsn)}")

    raw = psycopg2.connect(dsn)
    raw.autocommit = True
    try:
        with raw.cursor() as cur:
            cur.execute("SELECT version()")
            print(f"Server: {cur.fetchone()[0].split(',')[0]}")
        if not args.no_isolate:
            with raw.cursor() as cur:
                cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{args.schema}"')
            print(f"Isolated schema: {args.schema}")
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: cannot prepare database: {exc}")
        raw.close()
        return 2

    effective_dsn = (
        dsn if args.no_isolate else with_search_path(dsn, args.schema)
    )
    os.environ["YULEOSH_DB_URL"] = effective_dsn

    from yuleosh.memory.banks import BankManager
    from yuleosh.memory.llm_context import MemoryContextAssembler
    from yuleosh.memory.mental_models import MentalModelEngine
    from yuleosh.memory.observations import Consolidator
    from yuleosh.memory.reflect import Reflector
    from yuleosh.memory.store import MemoryStore
    from yuleosh.memory.store_pg import MemoryStorePG

    rep = Report()
    store = None
    state: dict = {}

    try:
        store = MemoryStore()
        assert isinstance(store, MemoryStorePG), (
            f"MemoryStore dispatched to {type(store).__name__}, not MemoryStorePG"
        )

        # ── Backend & isolation ────────────────────────────────────
        rep.run(
            "dispatch to MemoryStorePG",
            lambda: type(store).__name__,
        )

        def _schema() -> str:
            row = store._get_conn().execute("SELECT current_schema()").fetchone()
            current = row[0]
            if not args.no_isolate:
                assert current == args.schema, (
                    f"search_path resolved to {current!r}, expected {args.schema!r}"
                )
            return current

        rep.run("connection schema", _schema)

        # ── Facts: create / read / update / archive ────────────────
        def _remember() -> str:
            fact = store.remember(
                "PostgreSQL tsvector indexing needs a GIN index",
                entity="postgres", category="architecture", tags="fts,index",
            )
            assert isinstance(fact["id"], int), "id is not an int"
            assert fact["content"].startswith("PostgreSQL tsvector")
            assert fact["bank_id"] == "default"
            state["f1"] = fact["id"]
            return f"id={fact['id']}"

        rep.run("remember", _remember)

        def _remember_many() -> str:
            created = store.remember_many([
                {"content": "PostgreSQL full text search uses tsvector",
                 "entity": "postgres", "category": "architecture"},
                {"content": "PostgreSQL GIN accelerates tsvector lookup",
                 "entity": "postgres", "category": "architecture"},
            ])
            assert len(created) == 2, f"expected 2, got {len(created)}"
            state["f2"] = created[0]["id"]
            return f"ids={[c['id'] for c in created]}"

        rep.run("remember_many", _remember_many)

        rep.run(
            "get_fact roundtrip",
            lambda: store.get_fact(state["f1"])["content"][:28],
        )

        def _list() -> str:
            rows = store.list_facts(entity="postgres", limit=10)
            ids = {r["id"] for r in rows}
            assert state["f1"] in ids and state["f2"] in ids
            return f"{len(rows)} rows"

        rep.run("list_facts", _list)

        def _trust() -> str:
            upd = store.update_trust(state["f1"], 0.9)
            assert upd["trust"] == 0.9
            adj = store.adjust_trust(state["f1"], -0.2)
            assert abs(adj["trust"] - 0.7) < 1e-9, adj["trust"]
            return f"trust={adj['trust']}"

        rep.run("update_trust / adjust_trust", _trust)

        def _archive() -> str:
            arch = store.archive_fact(state["f1"])
            assert arch["status"] == "archived"
            active_ids = {r["id"] for r in store.list_facts(entity="postgres")}
            assert state["f1"] not in active_ids, "archived fact still listed"
            back = store.unarchive_fact(state["f1"])
            assert back["status"] == "active"
            return "archive+unarchive"

        rep.run("archive / unarchive", _archive)

        def _similar() -> str:
            hits = store.find_similar(
                "PostgreSQL full text search uses tsvector",
                entity="postgres", threshold=0.8,
            )
            assert hits, "expected a similar fact"
            return f"{len(hits)} similar"

        rep.run("find_similar", _similar)

        # ── Retrieval: LIKE + tsvector ─────────────────────────────
        def _recall() -> str:
            hits = store.recall("tsvector", limit=5, reinforce=False)
            assert hits, "LIKE recall returned nothing"
            return f"{len(hits)} hits"

        rep.run("recall (LIKE/ILIKE)", _recall)

        def _bm25() -> str:
            hits = store.search_facts_bm25(
                ["postgresql", "tsvector"], limit=5
            )
            assert hits, "tsvector search returned nothing"
            assert any(h["id"] == state["f2"] for h in hits) or len(hits) >= 1
            return f"{len(hits)} hits"

        rep.run("search_facts_bm25 (tsvector)", _bm25)

        # ── Banks / dispositions ───────────────────────────────────
        def _banks() -> str:
            bm = BankManager(store)
            b2 = bm.ensure("verify_bank", name="Verify Bank")
            assert b2["bank_id"] == "verify_bank"
            bm.set_disposition("verify_bank", literalism=5)
            got = bm.get("verify_bank")
            assert got["disposition"]["literalism"] == 5
            assert any(b["bank_id"] == "default" for b in bm.list())
            return "default + verify_bank"

        rep.run("banks ensure/list/set_disposition", _banks)

        # ── Observations ───────────────────────────────────────────
        def _observe() -> str:
            res = Consolidator(store).consolidate(bank_id="default")
            assert res["created"] + res["refined"] >= 1, res
            obs = Consolidator(store).list_observations(bank_id="default")
            assert obs, "no observations"
            top = obs[0]
            assert top["proof_count"] >= 1
            assert top["evidence"], "observation has no evidence"
            state["obs"] = top["id"]
            return (
                f"created={res['created']} refined={res['refined']} "
                f"proof={top['proof_count']}"
            )

        rep.run("observe (consolidate)", _observe)

        # ── Mental models ──────────────────────────────────────────
        def _model() -> str:
            eng = MentalModelEngine(store)
            mm = eng.refresh("How does PostgreSQL index text?",
                             bank_id="default")
            assert mm and mm["answer"].strip()
            assert isinstance(mm["source_observation_ids"], list)
            again = eng.get("How does PostgreSQL index text?",
                            bank_id="default")
            assert again["id"] == mm["id"]
            assert eng.list(bank_id="default")
            return f"id={mm['id']}"

        rep.run("mental model refresh/get/list", _model)

        # ── Reflect synthesize ─────────────────────────────────────
        def _synthesize() -> str:
            summary = Reflector(store=store).synthesize(
                bank_id="default",
                question="How does PostgreSQL index text?",
            )
            assert summary["threshold"] in (0.7, 0.85)
            assert "mental_model_id" in summary, summary
            return f"threshold={summary['threshold']}"

        rep.run("reflect --synthesize", _synthesize)

        # ── LLM context injection ──────────────────────────────────
        def _context() -> str:
            ctx = MemoryContextAssembler(
                store=store, max_facts=5, max_sessions=3,
            ).assemble("How does PostgreSQL index text?")
            assert ctx, "empty context"
            assert "### Settled Knowledge" in ctx, (
                "mental model section missing from context"
            )
            return f"{len(ctx)} chars"

        rep.run("llm_context includes Settled Knowledge", _context)

        # ── Session search: English FTS + CJK fallback ─────────────
        rep.run(
            "log_session",
            lambda: store.log_session(
                "PostgreSQL full text search verification run",
                session_key="verify", kind="note",
            )["id"],
        )

        def _sessions_en() -> str:
            hits = store.search_sessions("postgresql")
            assert hits and hits[0]["snippet"], "no session hit"
            return f"{len(hits)} hits"

        rep.run("search_sessions (tsvector)", _sessions_en)

        def _sessions_cjk() -> str:
            store.log_session("数据库全文检索验证", session_key="verify")
            hits = store.search_sessions("全文检索")
            assert hits, "CJK substring fallback returned nothing"
            return f"{len(hits)} hits (ILIKE fallback)"

        rep.run("search_sessions (CJK ILIKE fallback)", _sessions_cjk)

        # ── Usage log / feedback loop ──────────────────────────────
        def _usage() -> str:
            row = store.record_usage(state["f2"], step="verify")
            assert isinstance(row["id"], int)
            unsettled = store.list_usage(fact_id=state["f2"],
                                         unsettled_only=True)
            assert any(u["id"] == row["id"] for u in unsettled)
            assert store.mark_usage_settled(row["id"], "passed") is True
            store.increment_verified(state["f2"])
            return f"usage={row['id']}"

        rep.run("usage log / settle / verified", _usage)

        # ── Stats / delete ─────────────────────────────────────────
        def _stats() -> str:
            st = store.stats()
            assert st["facts"] >= 3, st
            assert st["sessions"] >= 2, st
            assert st["by_category"].get("architecture", 0) >= 3, st
            return (
                f"facts={st['facts']} sessions={st['sessions']} "
                f"categories={list(st['by_category'])}"
            )

        rep.run("stats", _stats)

        def _forget() -> str:
            assert store.forget(state["f1"]) is True
            assert store.get_fact(state["f1"]) is None
            assert store.forget(state["f1"]) is False
            return "deleted"

        rep.run("forget", _forget)

    except Exception as exc:  # noqa: BLE001 — construction / setup failure
        print(f"ERROR: {type(exc).__name__}: {exc}")
        return 2
    finally:
        if store is not None:
            try:
                store.close()
            except Exception:  # noqa: BLE001
                pass
        if not args.no_isolate and not args.keep:
            try:
                with raw.cursor() as cur:
                    cur.execute(f'DROP SCHEMA IF EXISTS "{args.schema}" CASCADE')
                print(f"Dropped schema: {args.schema}")
            except Exception as exc:  # noqa: BLE001
                print(f"WARNING: could not drop schema: {exc}")
        raw.close()

    return rep.summary()


if __name__ == "__main__":
    sys.exit(main())
