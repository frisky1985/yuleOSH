#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Real-PostgreSQL smoke test for the v13/v14/v15 tenancy migration.

The offline suite (``tests/test_store_pg_deep.py``) only asserts the DDL
strings handed to a *mocked* cursor.  This script runs the very same migration
against a live server, which is the only way to catch dialect-level problems:
``ADD COLUMN IF NOT EXISTS``, ``ON CONFLICT ... DO UPDATE SET org_id``,
``current_schema()`` scoping, integer coercion in the backfill, etc.

Checks
------
  1. ``migration_version`` reaches the current ``_MIGRATION_VERSION`` (15)
  2. ``pipelines`` / ``ci_runs`` / ``reviews`` / ``evidence`` / ``projects``
     all gain ``org_id``
  3. ``_migrate()`` is idempotent (called twice, no error, version unchanged)
  4. write paths persist ``org_id`` (save_pipeline / save_ci / save_review /
     log_evidence / init_project)
  5. v14 backfill attributes ``cloud-sync/<org_id>/<pid>/`` rows
  6. v14 backfill attributes legacy flat ``cloud-sync/<pid>/`` rows via
     ``project.json``'s ``org_id``
  7. v14 backfill leaves local rows and ambiguous flat-numeric project ids NULL
  8. ``get_usage_stats(exclude_demo=True)`` drops the demo tenant from the five
     counters and from the ``pipeline_statuses`` / ``ci_by_layer`` breakdowns

Usage::

    pip install "yuleosh[saas]"          # provides psycopg2-binary
    export YULEOSH_DB_URL=postgresql://user:pass@host:5432/dbname
    python3 scripts/verify-pg-tenancy.py

    # or pass the DSN explicitly / inspect the data afterwards
    python3 scripts/verify-pg-tenancy.py --dsn postgresql://... --keep

Isolation: by default the script creates a throw-away schema
(``yuleosh_tenancy_verify``), points ``search_path`` at it, and drops it at the
end — the target database's ``public`` schema is never touched.  Use
``--schema`` to rename it, ``--no-isolate`` to use the default ``search_path``,
and ``--keep`` to inspect the rows afterwards.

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

DEFAULT_SCHEMA = "yuleosh_tenancy_verify"
_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TABLES = ("pipelines", "ci_runs", "reviews", "evidence", "projects")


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


def _make_cloud_spec(root: Path, *parts: str) -> str:
    """Create ``<root>/<parts...>/spec.md`` and return its absolute path."""
    spec = root.joinpath(*parts, "spec.md")
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# smoke\n", encoding="utf-8")
    return str(spec)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify the yuleOSH v13/v14/v15 tenancy migration on PostgreSQL."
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
        print('ERROR: psycopg2 is not installed. Run: pip install "yuleosh[saas]"')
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

    effective_dsn = (
        dsn if args.no_isolate else with_search_path(dsn, args.schema)
    )
    os.environ["YULEOSH_DB_URL"] = effective_dsn

    from yuleosh.store_pg import PostgresStore

    rep = Report()
    store = None

    try:
        PostgresStore.reset()
        store = PostgresStore(dsn=effective_dsn)
        conn = store.conn
        expected_version = PostgresStore._MIGRATION_VERSION

        acme = store.create_organization("Acme", "acme")
        demo = store.create_organization("yuleosh Demo", "demo")
        acme_id, demo_id = acme["id"], demo["id"]

        # ── 1. schema version ──────────────────────────────────────────
        def _version() -> str:
            got = store.get_migration_version()
            assert got == expected_version, (
                f"migration_version={got}, expected {expected_version}"
            )
            return f"v{got}"

        rep.run("migration_version", _version)

        # ── 2. org_id on all four tables ───────────────────────────────
        def _columns() -> str:
            missing = []
            for table in _TABLES:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM information_schema.columns"
                        " WHERE table_schema = current_schema()"
                        " AND table_name = %s AND column_name = 'org_id'",
                        (table,),
                    )
                    if cur.fetchone() is None:
                        missing.append(table)
            assert not missing, f"org_id missing on: {', '.join(missing)}"
            return f"{len(_TABLES)}/{len(_TABLES)} tables"

        rep.run("org_id column present", _columns)

        # ── 3. idempotent migration ────────────────────────────────────
        def _idempotent() -> str:
            store._migrate()
            store._migrate()
            got = store.get_migration_version()
            assert got == expected_version, f"version drifted to {got}"
            return "ran twice, unchanged"

        rep.run("_migrate() idempotent", _idempotent)

        # ── 4. write paths persist org_id ──────────────────────────────
        def _writes() -> str:
            store.save_pipeline("acme-run", {"status": "completed", "org_id": acme_id})
            store.save_ci({"layer": 1, "org_id": acme_id})
            store.save_review("acme-review", {"status": "done", "org_id": acme_id})
            store.log_evidence("acme-ev", "log", "/tmp/acme-ev", 1, org_id=acme_id)
            # v15: projects 写路径落 org_id
            store.init_project("acme-proj", "desc", acme_id)
            for table, key, value in (
                ("pipelines", "name", "acme-run"),
                ("ci_runs", "layer", 1),
                ("reviews", "task_name", "acme-review"),
                ("evidence", "name", "acme-ev"),
                ("projects", "name", "acme-proj"),
            ):
                with conn.cursor() as cur:
                    cur.execute(f"SELECT org_id FROM {table} WHERE {key}=%s", (value,))
                    row = cur.fetchone()
                assert row is not None, f"{table}: row not written"
                assert row[0] == acme_id, f"{table}: org_id={row[0]}, expected {acme_id}"
            return f"{len(_TABLES)}/{len(_TABLES)} write paths"

        rep.run("write paths persist org_id", _writes)

        def _org_of(name: str):
            with conn.cursor() as cur:
                cur.execute("SELECT org_id FROM pipelines WHERE name=%s", (name,))
                row = cur.fetchone()
            return None if row is None else row[0]

        def _force_backfill() -> None:
            """Pretend we are still on v13 so ``_migrate`` re-runs the backfill."""
            with conn.cursor() as cur:
                cur.execute("UPDATE _meta SET value='13' WHERE key='migration_version'")
            conn.commit()
            store._migrate()

        # ── 5-7. backfill attribution ──────────────────────────────────
        with tempfile.TemporaryDirectory(prefix="osh-tenancy-smoke-") as tmp:
            root = Path(tmp)

            nested = _make_cloud_spec(root, "cloud-sync", str(demo_id), "p1")
            store.save_pipeline(
                "demo-nested", {"status": "demo-only", "spec_path": nested}
            )

            legacy = _make_cloud_spec(root, "cloud-sync", "p2")
            (root / "cloud-sync" / "p2" / "project.json").write_text(
                json.dumps({"id": "p2", "org_id": str(demo_id)}), encoding="utf-8"
            )
            store.save_pipeline(
                "demo-legacy", {"status": "demo-only", "spec_path": legacy}
            )

            local = _make_cloud_spec(root, "work", "local-proj")
            store.save_pipeline(
                "local-run", {"status": "completed", "spec_path": local}
            )

            ambiguous = _make_cloud_spec(root, "cloud-sync", "7")
            (root / "cloud-sync" / "7" / "project.json").write_text(
                json.dumps({"id": "7"}), encoding="utf-8"
            )
            store.save_pipeline(
                "ambiguous-run", {"status": "completed", "spec_path": ambiguous}
            )

            _force_backfill()

            def _nested_check() -> str:
                got = _org_of("demo-nested")
                assert got == demo_id, f"org_id={got}, expected {demo_id}"
                return f"org_id={got}"

            rep.run("backfill: cloud-sync/<org>/<pid>/", _nested_check)

            def _legacy_check() -> str:
                got = _org_of("demo-legacy")
                assert got == demo_id, f"org_id={got}, expected {demo_id}"
                return f"org_id={got}"

            rep.run("backfill: legacy flat + project.json", _legacy_check)

            def _local_check() -> str:
                got = _org_of("local-run")
                assert got is None, f"local row was attributed to {got}"
                return "stays NULL"

            rep.run("backfill: local path untouched", _local_check)

            def _ambiguous_check() -> str:
                got = _org_of("ambiguous-run")
                assert got is None, f"flat numeric id misread as org {got}"
                return "stays NULL"

            rep.run("backfill: flat numeric id not an org", _ambiguous_check)

        # ── 8. demo exclusion in get_usage_stats ───────────────────────
        def _demo_rows() -> str:
            store.save_ci({"layer": 9, "org_id": demo_id})
            store.save_review("demo-review", {"status": "done", "org_id": demo_id})
            store.log_evidence("demo-ev", "log", "/tmp/demo-ev", 1, org_id=demo_id)
            # v15: demo 项目（init_project 落 org_id + org_projects 双写）
            store.init_project("demo-proj", "d", demo_id)
            store.create_org_project(demo_id, "demo-proj", "demo-proj", "d")
            return "ci/review/evidence/project"

        rep.run("seed demo rows", _demo_rows)

        def _stats() -> str:
            full = store.get_usage_stats()
            filtered = store.get_usage_stats(exclude_demo=True)

            # pipelines: acme-run + demo-nested + demo-legacy + local + ambiguous
            assert full["total_pipelines"] == 5, full["total_pipelines"]
            assert filtered["total_pipelines"] == 3, filtered["total_pipelines"]
            assert (full["total_ci_runs"], filtered["total_ci_runs"]) == (2, 1)
            assert (full["total_reviews"], filtered["total_reviews"]) == (2, 1)
            assert (full["total_evidence"], filtered["total_evidence"]) == (2, 1)
            # projects: acme-proj（check 4）+ demo-proj（check 8）
            assert full["total_projects"] == 2, full["total_projects"]
            assert filtered["total_projects"] == 1, filtered["total_projects"]
            assert "demo-only" in full["pipeline_statuses"], full["pipeline_statuses"]
            assert "demo-only" not in filtered["pipeline_statuses"], (
                filtered["pipeline_statuses"]
            )
            assert filtered["ci_by_layer"] == {"1": 1}, filtered["ci_by_layer"]
            return "5 counters + 2 breakdowns"

        rep.run("get_usage_stats(exclude_demo=True)", _stats)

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
