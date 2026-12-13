#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Real-PostgreSQL smoke test for the ADR-003 collaboration migration (v16/v17).

The offline suite (``tests/test_store_pg.py``) only asserts the DDL strings
handed to a *mocked* cursor. This script runs the same migration against a live
server, which is the only way to catch dialect-level problems:
``CREATE TABLE IF NOT EXISTS`` for ``collab_messages``, ``ADD COLUMN IF NOT
EXISTS payload`` on an already-v16 database, ``run_id IS NOT DISTINCT FROM``
filtering, and the ``RETURNING id`` sequence computation.

Checks
------
  1. ``migration_version`` reaches ``_MIGRATION_VERSION`` (17)
  2. ``collab_messages`` has all 13 columns + ``idx_collab_ws_run`` index
  3. ``_migrate()`` is idempotent (twice, version unchanged)
  4. ``seq`` increments per ``(workspace_id, run_id)``
  5. ``update_collab_message`` round-trips ``status`` / ``payload`` JSON
  6. upgrade path v16 → v17: dropping ``payload`` + rewinding the version makes
     ``_migrate()`` restore the column
  7. ``WorkspaceManager.ask_question`` persists a question/answer pair and
     returns grounded citations from the run snapshot
  8. ``detect_conflicts`` is idempotent and ``resolve_conflict`` records the
     arbiter
  9. ``list_collab_messages`` filters by ``run_id`` / ``kind``
 10. the real route layer (``handle_workspaces``) writes POST/GET questions
     through manager into PG; rows are re-read over an independent connection

Usage::

    pip install psycopg2-binary
    export YULEOSH_DB_URL=postgresql://user:pass@host:5432/dbname
    python3 scripts/verify-pg-collab.py

    python3 scripts/verify-pg-collab.py --dsn postgresql://... --keep

Isolation: creates a throw-away schema (``yuleosh_collab_verify``), points
``search_path`` at it, and drops it at the end — ``public`` is never touched.

Exit code: 0 = all checks passed, 1 = at least one failed,
2 = could not connect / prepare the database.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

DEFAULT_SCHEMA = "yuleosh_collab_verify"
_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COLLAB_COLUMNS = (
    "id", "workspace_id", "project_id", "run_id", "seq", "actor", "role",
    "kind", "status", "artifact_ref", "evidence_id", "text", "created_at",
    "payload",
)


def mask_dsn(dsn: str) -> str:
    """Hide the password in a DSN for safe logging."""
    return re.sub(r"(://[^:/@]+:)[^@]+(@)", r"\1***\2", dsn)


def with_search_path(dsn: str, schema: str) -> str:
    """Append libpq ``options=-c search_path=...`` to a URI DSN."""
    options = quote(f"-c search_path={schema}", safe="")
    sep = "&" if "?" in dsn else "?"
    return f"{dsn}{sep}options={options}"


class Report:
    """Collect [PASS]/[FAIL] lines and turn them into an exit code."""

    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def run(self, name: str, fn) -> None:
        try:
            detail = fn()
            self.passed += 1
            print(f"[PASS] {name}" + (f" — {detail}" if detail else ""))
        except Exception as exc:  # noqa: BLE001 — keep diagnosing the rest
            self.failed += 1
            print(f"[FAIL] {name} — {type(exc).__name__}: {exc}")

    def summary(self) -> int:
        total = self.passed + self.failed
        print("-" * 68)
        print(f"{self.passed}/{total} checks passed, {self.failed} failed")
        return 0 if self.failed == 0 else 1


def _step(step_id: str, agent: str, status: str, output_path: str | None = None) -> dict:
    return {
        "step_id": step_id, "name": step_id, "agent": agent, "status": status,
        "started_at": "2026-12-13T10:00:00", "completed_at": "2026-12-13T10:01:00",
        "duration_s": 60, "error": None, "output_path": output_path,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify the yuleOSH v16/v17 collaboration migration on PostgreSQL."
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
    if not args.no_isolate and not _SCHEMA_RE.match(args.schema):
        print(f"ERROR: invalid schema name: {args.schema!r}")
        return 2
    if not args.no_isolate and args.schema.lower() in (
        "public", "pg_catalog", "information_schema",
    ):
        print(f"ERROR: refusing to drop system schema {args.schema!r}")
        return 2

    try:
        import psycopg2
    except ImportError:
        print("ERROR: psycopg2 is not installed. Run: pip install psycopg2-binary")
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
                cur.execute(f'DROP SCHEMA IF EXISTS "{args.schema}" CASCADE')
                cur.execute(f'CREATE SCHEMA "{args.schema}"')
            print(f"Isolated schema: {args.schema}")
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: cannot prepare database: {exc}")
        raw.close()
        return 2

    effective_dsn = dsn if args.no_isolate else with_search_path(dsn, args.schema)
    os.environ["YULEOSH_DB_URL"] = effective_dsn

    from yuleosh.store_pg import PostgresStore

    rep = Report()
    store = None

    try:
        PostgresStore.reset()
        store = PostgresStore(dsn=effective_dsn)
        conn = store.conn
        expected_version = PostgresStore._MIGRATION_VERSION

        # ── 1. schema version ──────────────────────────────────────────
        def _version() -> str:
            got = store.get_migration_version()
            assert got == expected_version, (
                f"migration_version={got}, expected {expected_version}")
            return f"v{got}"

        rep.run("migration_version", _version)

        # ── 2. collab_messages 表 / 索引 / 列 ──────────────────────────
        def _columns() -> str:
            missing = []
            for col in _COLLAB_COLUMNS:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM information_schema.columns"
                        " WHERE table_schema = current_schema()"
                        " AND table_name = 'collab_messages' AND column_name = %s",
                        (col,),
                    )
                    if cur.fetchone() is None:
                        missing.append(col)
            assert not missing, f"missing columns: {', '.join(missing)}"
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM pg_indexes WHERE schemaname = current_schema()"
                    " AND indexname = 'idx_collab_ws_run'"
                )
                assert cur.fetchone() is not None, "idx_collab_ws_run missing"
            return f"{len(_COLLAB_COLUMNS)} columns + index"

        rep.run("collab_messages schema", _columns)

        # ── 3. 迁移幂等 ────────────────────────────────────────────────
        def _idempotent() -> str:
            store._migrate()
            store._migrate()
            got = store.get_migration_version()
            assert got == expected_version, f"version drifted to {got}"
            return "ran twice, unchanged"

        rep.run("_migrate() idempotent", _idempotent)

        ws = store.ensure_workspace_for_project("pg-collab-smoke")
        wid = ws["id"]

        # ── 4. seq 按 (workspace, run) 递增 ────────────────────────────
        def _seq() -> str:
            # run_id IS NULL 与具体 run 各自独立分组（PG 用 IS NOT DISTINCT FROM）
            n1 = store.add_collab_message(wid, "question", "no-run", actor="u")
            q1 = store.add_collab_message(wid, "question", "q1", actor="u", run_id="r1")
            a1 = store.add_collab_message(wid, "answer", "a1", actor="小马", run_id="r1")
            a2 = store.add_collab_message(wid, "answer", "a2", actor="小马", run_id="r1")
            r2 = store.add_collab_message(wid, "answer", "b1", actor="小马", run_id="r2")
            got = [n1["seq"], q1["seq"], a1["seq"], a2["seq"], r2["seq"]]
            assert got == [1, 1, 2, 3, 1], got
            return f"seq={got} (NULL run isolated)"

        rep.run("seq per (workspace, run)", _seq)

        # ── 5. update status/payload ───────────────────────────────────
        def _update() -> str:
            row = store.add_collab_message(
                wid, "conflict", "冲突", actor="system", run_id="r1", status="open",
                payload=json.dumps({"claims": [{"verdict": "fail"}], "resolution": None},
                                   ensure_ascii=False))
            updated = store.update_collab_message(
                row["id"], status="resolved",
                payload=json.dumps({"claims": [{"verdict": "fail"}],
                                    "resolution": {"by": "smoke", "decision": "override"}},
                                   ensure_ascii=False))
            assert updated["status"] == "resolved", updated["status"]
            data = json.loads(updated["payload"])
            assert data["resolution"]["by"] == "smoke", data
            return "status + payload json"

        rep.run("update_collab_message", _update)

        # ── 6. v16 → v17 升级路径 ──────────────────────────────────────
        def _upgrade() -> str:
            with conn.cursor() as cur:
                cur.execute("ALTER TABLE collab_messages DROP COLUMN payload")
                cur.execute("UPDATE _meta SET value='16' WHERE key='migration_version'")
            conn.commit()
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM information_schema.columns"
                    " WHERE table_schema = current_schema()"
                    " AND table_name = 'collab_messages' AND column_name = 'payload'")
                assert cur.fetchone() is None, "payload should be dropped first"
            store._migrate()
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM information_schema.columns"
                    " WHERE table_schema = current_schema()"
                    " AND table_name = 'collab_messages' AND column_name = 'payload'")
                assert cur.fetchone() is not None, "payload not restored by _migrate()"
            store._migrate()
            assert store.get_migration_version() == expected_version
            return "payload restored, version back to 17"

        rep.run("v16 -> v17 upgrade path", _upgrade)

        # ── 7-9. manager：问答 / 冲突 / 过滤 ───────────────────────────
        from yuleosh.memory.store import MemoryStore
        from yuleosh.workspace import WorkspaceManager

        with tempfile.TemporaryDirectory(prefix="osh-collab-pg-") as tmp:
            memory = MemoryStore(db_path=str(Path(tmp) / "mem.db"))
            mgr = WorkspaceManager(store=store, memory_store=memory)
            pid = "pg-collab-run"
            run_id = "pg-run-1"
            steps = [
                _step("development-review", "小克", "passed", "/p/dev-review.md"),
                _step("claude-review", "Claude", "failed", "/p/claude-review.md"),
            ]
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO pipeline_runs (run_id, pipeline_name, op, status,"
                    " started_at, snapshot, project_id)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (run_id, "full", "run", "completed", "2026-12-13T10:00:00",
                     json.dumps({"steps": steps}), pid),
                )
            conn.commit()
            run_ws = store.ensure_workspace_for_project(pid)

            def _ask() -> str:
                res = mgr.ask_question(run_ws["id"], "Claude", "为什么判失败？")
                assert res["grounded"] is True, res
                assert res["citations"][0]["artifact"] == "/p/claude-review.md", res
                stored = store.list_collab_messages(
                    run_ws["id"], run_id=run_id, kind="answer")
                assert len(stored) == 1, stored
                assert stored[0]["role"] == "architect"
                return f"{res['context_mode']}, 1 citation"

            rep.run("ask_question grounded", _ask)

            def _conflicts() -> str:
                first = mgr.detect_conflicts(run_ws["id"])
                assert len(first["conflicts"]) == 1, first
                again = mgr.detect_conflicts(run_ws["id"])
                assert len(again["conflicts"]) == 1, "detect not idempotent"
                c = again["conflicts"][0]
                assert c["status"] == "open", c["status"]
                assert {x["verdict"] for x in c["claims"]} == {"pass", "fail"}
                return "1 open conflict, idempotent"

            rep.run("detect_conflicts", _conflicts)

            def _resolve() -> str:
                c = mgr.detect_conflicts(run_ws["id"])["conflicts"][0]
                out = mgr.resolve_conflict(
                    run_ws["id"], c["id"], "accept_fail", "接口不兼容",
                    user={"email": "lead@yuleosh.com"})
                assert out["conflict"]["status"] == "resolved", out
                assert out["conflict"]["resolution"]["by"] == "lead@yuleosh.com"
                left = [x for x in mgr.detect_conflicts(run_ws["id"])["conflicts"]
                        if x["status"] == "open"]
                assert left == [], left
                return "resolved by lead@yuleosh.com"

            rep.run("resolve_conflict", _resolve)

            def _filters() -> str:
                only_run = store.list_collab_messages(run_ws["id"], run_id=run_id)
                only_q = store.list_collab_messages(run_ws["id"], kind="question")
                assert len(only_run) == 3, [m["kind"] for m in only_run]
                assert [m["kind"] for m in only_q] == ["question"], only_q
                return "run_id / kind filters"

            rep.run("list_collab_messages filters", _filters)

            def _api_route() -> str:
                """真实路由层：handle_workspaces → manager → PG，独立连接读回。"""
                import yuleosh.api.workspaces as wsapi

                pid2 = "api-e2e"
                wid2 = store.ensure_workspace_for_project(pid2)["id"]
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO pipeline_runs (run_id, pipeline_name, op, status,"
                        " started_at, snapshot, project_id)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        ("api-run", "full", "run", "completed", "2026-12-13T10:00:00",
                         json.dumps({"steps": [_step("qa", "小马", "failed",
                                                     "/p/qa-report.md")]}), pid2),
                    )
                original = wsapi.get_workspace_manager
                wsapi.get_workspace_manager = lambda: mgr
                try:
                    posted, status = wsapi.handle_workspaces(
                        "POST", f"{wid2}/questions",
                        {"agent": "小马", "question": "这一步为什么判失败？",
                         "project_id": pid2},
                        {}, None)
                    assert status == 200, (status, posted)
                    assert posted["data"]["grounded"] is True, posted
                    replay, st2 = wsapi.handle_workspaces(
                        "GET", f"{wid2}/questions", {}, {"run_id": ["api-run"]}, None)
                    assert st2 == 200, (st2, replay)
                    payload = replay["data"]
                    msgs = payload.get("messages", []) if isinstance(payload, dict) else payload
                    kinds = [m["kind"] for m in msgs]
                    assert kinds == ["question", "answer"], kinds
                finally:
                    wsapi.get_workspace_manager = original

                schema = "public" if args.no_isolate else args.schema
                with raw.cursor() as cur:
                    cur.execute(
                        f'SELECT count(*) FROM "{schema}".collab_messages'
                        " WHERE workspace_id = %s",
                        (wid2,),
                    )
                    rows = cur.fetchone()[0]
                assert rows == 2, rows
                return f"POST/GET 200, {rows} rows 回读自 PG"

            rep.run("API 路由 → PG 落库", _api_route)

            memory.close()

    finally:
        if store is not None:
            try:
                store.close()
            except Exception as exc:  # noqa: BLE001
                print(f"WARNING: store.close() failed: {exc}")
            PostgresStore.reset()
        if not args.no_isolate and not args.keep:
            try:
                with raw.cursor() as cur:
                    cur.execute(f'DROP SCHEMA IF EXISTS "{args.schema}" CASCADE')
                print(f"Dropped schema: {args.schema}")
            except Exception as exc:  # noqa: BLE001
                print(f"WARNING: could not drop schema {args.schema}: {exc}")
        raw.close()

    return rep.summary()


if __name__ == "__main__":
    sys.exit(main())
