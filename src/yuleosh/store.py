#!/usr/bin/env python3
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""yuleOSH Persistent Storage — auto-selects SQLite or PostgreSQL backend.

Usage:
    YULEOSH_DB_URL=postgresql://user:pass@host:5432/dbname  → PostgreSQL
    YULEOSH_DB=/path/to/store.db or unset                  → SQLite (default)
"""
import json, os, re, sqlite3, threading, logging
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from yuleosh.store_interface import AbstractStore

log = logging.getLogger(__name__)


def _session_token_hash(token: str) -> str:
    """Return the sha256 hexdigest of a session token (P1-6).

    The raw JWT is never persisted — only this hash, so a database leak
    does not yield usable bearer tokens.
    """
    import hashlib
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_CLOUD_SYNC_NESTED = re.compile(r"[/\\]cloud-sync[/\\](\d+)[/\\][^/\\]+[/\\]")
_CLOUD_SYNC_ANY = re.compile(r"[/\\]cloud-sync[/\\]")


def org_id_from_spec_path(spec_path: str | None) -> int | None:
    """Best-effort tenant attribution for a cloud-sync project path (v14).

    Cloud projects live at ``cloud-sync/<org_id>/<pid>/`` (current layout) or
    ``cloud-sync/<pid>/`` (legacy flat layout, before ``migrate_legacy``);
    legacy dirs carry ``org_id`` in their ``project.json``.

    Only deterministic matches are returned: the nested form requires a further
    path segment after the digits so that a *flat numeric* project id is never
    mistaken for an org id.  ``None`` means "cannot attribute" — callers keep
    the row NULL rather than guess.
    """
    if not spec_path:
        return None
    text = str(spec_path)
    nested = _CLOUD_SYNC_NESTED.search(text)
    if nested:
        return int(nested.group(1))
    if not _CLOUD_SYNC_ANY.search(text):
        return None
    for parent in list(Path(text).parents)[:5]:
        meta = parent / "project.json"
        if not meta.is_file():
            continue
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            return int(data.get("org_id"))
        except (TypeError, ValueError):
            return None
    return None


class Store(AbstractStore):
    """SQLite-backed persistent store. Thread-safe, testable.

    Falls back to PostgresStore when YULEOSH_DB_URL starts with postgresql://
    """

    _instances = {}
    _lock = threading.Lock()

    def __new__(cls, db_path: Optional[str] = None):
        db_url = os.environ.get("YULEOSH_DB_URL", "")
        if db_url.startswith("postgresql://"):
            from yuleosh.store_pg import PostgresStore
            return PostgresStore.__new__(PostgresStore, db_url)

        key = db_path or "default"
        with cls._lock:
            if key not in cls._instances:
                instance = super().__new__(cls)
                db = db_path or os.environ.get(
                    "YULEOSH_DB",
                    str(Path(os.environ.get("OSH_HOME", ".")) / ".yuleosh" / "store.db"),
                )
                Path(db).parent.mkdir(parents=True, exist_ok=True)
                instance.db_path = db
                instance._local = threading.local()
                instance._migrate()
                cls._instances[key] = instance
            return cls._instances[key]

    @classmethod
    def reset(cls):
        """Clear all instances (for testing)."""
        cls._instances = {}

    @property
    def conn(self):
        """Per-thread SQLite connection (the HTTP server is thread-per-request)."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=30000")
            self._local.conn = conn
        return conn

    @conn.setter
    def conn(self, value):
        """Allow tests to inject a mock connection (patch.object(store, "conn", ...))."""
        self._local.conn = value

    @conn.deleter
    def conn(self):
        """Allow tests to drop the per-thread connection cache."""
        if hasattr(self._local, "conn"):
            del self._local.conn

    # Current migration version — bump to trigger new table creation
    _MIGRATION_VERSION = 19  # v0.19: provider_secret_audit 审计表（SEC-PK P3）

    def _migrate(self):
        # Create or update meta table for tracking migration version
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS pipelines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                spec_path TEXT, status TEXT DEFAULT 'created',
                created_at TEXT, updated_at TEXT,
                artifacts TEXT DEFAULT '{}', steps TEXT DEFAULT '[]', errors TEXT DEFAULT '[]',
                org_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS ci_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                layer INTEGER NOT NULL, commit_hash TEXT, status TEXT DEFAULT 'running',
                started_at TEXT, completed_at TEXT,
                stages TEXT DEFAULT '[]', coverage TEXT, errors TEXT DEFAULT '[]',
                org_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_name TEXT NOT NULL, decision TEXT, status TEXT DEFAULT 'running',
                created_at TEXT, data TEXT DEFAULT '{}', org_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL, type TEXT, path TEXT, size INTEGER, created_at TEXT,
                org_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL, description TEXT, spec_path TEXT,
                created_at TEXT, updated_at TEXT,
                org_id INTEGER
            );
        """)
        self.conn.commit()

        # Multi-tenant auth tables (migration v2+)
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS _meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS organizations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                slug TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL,
                email TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                password_hash TEXT DEFAULT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                FOREIGN KEY (org_id) REFERENCES organizations(id),
                UNIQUE(org_id, email)
            );
            CREATE TABLE IF NOT EXISTS org_projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                slug TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (org_id) REFERENCES organizations(id),
                UNIQUE(org_id, slug)
            );
            CREATE TABLE IF NOT EXISTS user_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                token TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS usage_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL,
                project_id INTEGER,
                resource TEXT NOT NULL,
                amount INTEGER NOT NULL DEFAULT 1,
                recorded_at TEXT NOT NULL,
                FOREIGN KEY (org_id) REFERENCES organizations(id)
            );
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL UNIQUE,
                stripe_subscription_id TEXT,
                stripe_customer_id TEXT,
                tier TEXT NOT NULL DEFAULT 'community',
                status TEXT NOT NULL DEFAULT 'active',
                current_period_end TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (org_id) REFERENCES organizations(id)
            );
        """)
        self.conn.commit()

        # Session token hashing (P1-6 / S-P1-02): legacy plaintext JWT rows
        # (sha256 hexdigests are always exactly 64 chars) are migrated to
        # their sha256 hash so the DB never stores usable bearer tokens.
        #
        # W-4 (COR-W3 / Fix 7): the old ``WHERE length(token) != 64``
        # predicate assumed "64 chars == already hashed", but a plaintext JWT
        # whose payload happens to be exactly 64 characters (e.g. base64url
        # with ``-``/``_``) slipped through untouched.  Migration now checks
        # the token is a real sha256 hexdigest (``[0-9a-f]{64}``) and only
        # skips those; Python-side filtering avoids SQLite GLOB quirks and is
        # idempotent (already-hashed rows are untouched).
        legacy = self.conn.execute(
            "SELECT id, token FROM user_sessions"
        ).fetchall()
        _TOKEN_HEX64 = re.compile(r"[0-9a-f]{64}")
        for row in legacy:
            token = row["token"]
            # NULL/empty tokens: skip safely (W-4.4) — nothing to migrate.
            if not token or _TOKEN_HEX64.fullmatch(token):
                continue
            self.conn.execute(
                "UPDATE user_sessions SET token=? WHERE id=?",
                (_session_token_hash(token), row["id"]),
            )
        self.conn.commit()

        # API keys table (v4)
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key_hash TEXT UNIQUE NOT NULL,
                label TEXT NOT NULL,
                prefix TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_used_at TEXT,
                revoked INTEGER NOT NULL DEFAULT 0
            );
        """)
        self.conn.commit()

        # Encrypted provider secrets table (SEC-PK, v6; v18 adds org_id)
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS provider_secrets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL DEFAULT 0,
                provider TEXT NOT NULL,
                key_name TEXT NOT NULL,
                ciphertext TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_used_at TEXT,
                UNIQUE(org_id, provider, key_name)
            );
        """)
        self.conn.commit()

        # Provider-secret audit log (SEC-PK P3): identifiers + action only —
        # never plaintext or ciphertext. CREATE IF NOT EXISTS → idempotent.
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS provider_secret_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL,
                org_id INTEGER NOT NULL DEFAULT 0,
                provider TEXT NOT NULL,
                key_name TEXT NOT NULL,
                action TEXT NOT NULL,
                changed_at TEXT NOT NULL
            );
        """)
        self.conn.commit()

        # Spec parsing cache table (v5)
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS spec_cache (
                spec_path TEXT NOT NULL,
                mtime TEXT NOT NULL,
                result_json TEXT NOT NULL,
                cached_at TEXT NOT NULL,
                PRIMARY KEY (spec_path, mtime)
            );
        """)
        self.conn.commit()

        # Role × module permission matrix (v4.x dashboard): editable, seeded
        # from the design-doc defaults on first read (see api/members.py).
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS role_permissions (
                role TEXT NOT NULL,
                module TEXT NOT NULL,
                level TEXT NOT NULL,
                PRIMARY KEY (role, module)
            );
        """)
        self.conn.commit()

        # Permission-matrix audit log (v4.x dashboard, 2026-08-31): every
        # matrix edit writes one row per changed cell (who/when/old/new).
        # CREATE IF NOT EXISTS → safe to run on every migration pass.
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS role_permission_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL,
                role TEXT NOT NULL,
                module TEXT NOT NULL,
                old_level TEXT,
                new_level TEXT,
                changed_at TEXT NOT NULL
            );
        """)
        self.conn.commit()
        # Pipeline run history (v4.x dashboard): each run writes a record carrying a
        # full checkpoint snapshot so the dashboard can replay past runs.
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS pipeline_runs (
                run_id TEXT NOT NULL,
                pipeline_name TEXT NOT NULL,
                op TEXT NOT NULL,
                mode TEXT,
                selected_steps TEXT,
                status TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                snapshot TEXT,
                PRIMARY KEY (run_id)
            );
            CREATE INDEX IF NOT EXISTS idx_pipeline_runs_name ON pipeline_runs (pipeline_name, started_at);
        """)
        self.conn.commit()

        # Workspace 地基 (v12, 2026-12-10): 多智能体协同工作空间。
        # 表结构从第一天起按 b2 形态建（中间表含 role / workspaces.active_project_id），
        # b1→b2 零数据迁移、零改表。CREATE IF NOT EXISTS → 每次迁移幂等。
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS workspaces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'idle',
                active_project_id TEXT,
                memory_bank_id TEXT NOT NULL DEFAULT 'default',
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS workspace_projects (
                workspace_id INTEGER NOT NULL,
                project_id TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL DEFAULT 'primary',
                joined_at TEXT,
                PRIMARY KEY (workspace_id, project_id),
                FOREIGN KEY (workspace_id) REFERENCES workspaces(id)
            );
        """)
        self.conn.commit()

        # Migration v3 — add stat tracking columns
        version = self.get_migration_version()
        if version < 3:
            self._run_migration_v3()
        if version < 6:
            self._run_migration_v6()
        if version < 7:
            self._run_migration_v7()
        if version < 8:
            self._run_migration_v8()
        if version < 9:
            self._run_migration_v9()
        if version < 10:
            self._run_migration_v10()
        if version < 11:
            self._run_migration_v11()
        if version < 12:
            self._run_migration_v12()
        if version < 13:
            self._run_migration_v13()
        if version < 14:
            self._run_migration_v14()
        if version < 15:
            self._run_migration_v15()
        if version < 16:
            self._run_migration_v16()
        if version < 17:
            self._run_migration_v17()
        if version < 18:
            self._run_migration_v18()
        if version < 19:
            self._run_migration_v19()

        # reviews.task_name 是 save_review 的冲突键（INSERT OR REPLACE），必须
        # 有唯一索引；历史库缺这条索引会让"替换"退化成"追加"。若已有重复行，
        # 建索引会失败，此时只告警，不阻塞其余迁移。
        try:
            self.conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_reviews_task_name"
                " ON reviews (task_name)"
            )
        except sqlite3.Error as exc:
            log.warning("reviews.task_name 存在重复行，跳过唯一索引：%s", exc)

        # Record migration version
        self.conn.execute(
            "INSERT OR REPLACE INTO _meta (key, value) VALUES ('migration_version', ?)",
            (str(self._MIGRATION_VERSION),)
        )
        self.conn.commit()

    # ------------------------------------------------------------------
    # Migration helpers
    # ------------------------------------------------------------------

    def _run_migration_v3(self):
        """Migration v3: add pipeline_run_count and last_active_at to projects."""
        from sqlite3 import OperationalError
        try:
            self.conn.execute(
                "ALTER TABLE projects ADD COLUMN pipeline_run_count INTEGER DEFAULT 0"
            )
        except OperationalError:
            pass
        try:
            self.conn.execute(
                "ALTER TABLE projects ADD COLUMN last_active_at TEXT"
            )
        except OperationalError:
            pass
        self.conn.commit()

    def _run_migration_v6(self):
        """Migration v6: add password_hash column to users (v0.8.0)."""
        from sqlite3 import OperationalError
        try:
            self.conn.execute(
                "ALTER TABLE users ADD COLUMN password_hash TEXT DEFAULT NULL"
            )
        except OperationalError:
            pass
        self.conn.commit()

    def _run_migration_v7(self):
        """Migration v7: add tier to organizations (v0.9.0)."""
        from sqlite3 import OperationalError
        try:
            self.conn.execute(
                "ALTER TABLE organizations ADD COLUMN tier TEXT DEFAULT 'pro'"
            )
        except OperationalError:
            pass
        self.conn.commit()

    def _run_migration_v8(self):
        """Migration v8: usage_log user attribution (Portal billing, 2026-08-10).

        Adds user_id / run_id / user_email columns so LLM token consumption
        can be attributed to the triggering user (audit / per-user split)
        without affecting historical rows (NULL).
        """
        from sqlite3 import OperationalError
        for sql in (
            "ALTER TABLE usage_log ADD COLUMN user_id INTEGER",
            "ALTER TABLE usage_log ADD COLUMN run_id TEXT",
            "ALTER TABLE usage_log ADD COLUMN user_email TEXT",
        ):
            try:
                self.conn.execute(sql)
            except OperationalError:
                pass
        self.conn.commit()

    def _run_migration_v9(self):
        """Migration v9: per-org LLM provider/model config (Portal usage + model picker, 2026-08-30).

        Adds llm_provider / llm_model columns to organizations so the tenant
        can pin a default model. Idempotent (guarded by OperationalError).
        """
        from sqlite3 import OperationalError
        for sql in (
            "ALTER TABLE organizations ADD COLUMN llm_provider TEXT",
            "ALTER TABLE organizations ADD COLUMN llm_model TEXT",
        ):
            try:
                self.conn.execute(sql)
            except OperationalError:
                pass
        self.conn.commit()

    def _run_migration_v10(self):
        """Migration v10: users.status (pending/active) for the invite-accept flow (2026-08-31).

        New invites land as ``pending`` and flip to ``active`` on first sign-in.
        Idempotent (guarded by OperationalError; existing rows keep their value).
        """
        from sqlite3 import OperationalError
        try:
            self.conn.execute("ALTER TABLE users ADD COLUMN status TEXT DEFAULT 'active'")
        except OperationalError:
            pass
        # 旧行 status 为 NULL 时统一视为 active
        try:
            self.conn.execute("UPDATE users SET status='active' WHERE status IS NULL")
        except OperationalError:
            pass
        self.conn.commit()

    def _run_migration_v11(self):
        """Migration v11: role_permission_audit log table (2026-08-31).

        The table is created idempotently in ``_migrate`` already; this hook
        exists so the migration version advances cleanly and future additive
        columns can be added here (guarded by OperationalError).
        """
        from sqlite3 import OperationalError
        try:
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS role_permission_audit ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " actor TEXT NOT NULL, role TEXT NOT NULL, module TEXT NOT NULL,"
                " old_level TEXT, new_level TEXT, changed_at TEXT NOT NULL)"
            )
        except OperationalError:
            pass
        self.conn.commit()

    def _run_migration_v12(self):
        """Migration v12: pipeline_runs.project_id (workspace 地基, 2026-12-10).

        workspaces / workspace_projects 表已在 ``_migrate`` 用 CREATE IF NOT
        EXISTS 幂等创建；此处只给 pipeline_runs 补 project_id 列（可空，
        历史数据 NULL → 不被任何 workspace 纳入）。OperationalError 守卫
        保证重复执行幂等（与 v3/v10 同模式）。
        """
        from sqlite3 import OperationalError
        try:
            self.conn.execute("ALTER TABLE pipeline_runs ADD COLUMN project_id TEXT")
        except OperationalError:
            pass
        self.conn.commit()

    def _run_migration_v13(self):
        """Migration v13: org_id on pipelines / ci_runs / reviews / evidence.

        这些表此前是全局（CLI/桌面）口径，没有租户归属。补 ``org_id`` 后可把
        演示租户写入的行从 ``get_usage_stats`` 的平台统计中排除。列为可空：
        历史行与 CLI 写入（org_id=0/NULL）保持"非 demo"，只有显式落库的
        租户 id 才能被过滤。OperationalError 守卫保证重复执行幂等。
        """
        from sqlite3 import OperationalError
        for table in ("pipelines", "ci_runs", "reviews", "evidence"):
            try:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN org_id INTEGER")
            except OperationalError:
                pass
        self.conn.commit()

    def _run_migration_v14(self):
        """Migration v14: backfill ``pipelines.org_id`` from cloud-sync paths.

        v13 只补了列；云上项目的目录固定为 ``cloud-sync/<org_id>/<pid>/``，
        所以历史行可以按 ``spec_path`` 确定归属（与 ``api/evidence.py`` 的租户
        目录口径一致）。反推不出来的行（CLI/桌面本地项目）保持 NULL —— 它们
        本来就不属于任何租户，继续计入平台口径。

        ``ci_runs`` / ``reviews`` / ``evidence`` 没有路径列，无法反推，只能
        从新写入开始归因。
        """
        rows = self.conn.execute(
            "SELECT id, spec_path FROM pipelines"
            " WHERE org_id IS NULL AND spec_path IS NOT NULL AND spec_path <> ''"
        ).fetchall()
        updates = []
        for row in rows:
            org_id = org_id_from_spec_path(row["spec_path"])
            if org_id is not None:
                updates.append((org_id, row["id"]))
        if updates:
            self.conn.executemany(
                "UPDATE pipelines SET org_id=? WHERE id=?", updates
            )
        self.conn.commit()

    def _run_migration_v15(self):
        """Migration v15: org_id on projects, backfilled from org_projects.

        ``projects`` 此前是全局口径（无 org_id）。demo 项目经 init_project +
        create_org_project 双写后只在 ``org_projects`` 有租户归属，导致
        ``get_usage_stats`` 的 ``total_projects`` 无法排除 demo。补列后按
        ``name`` 回填：与 ``org_projects`` 同名的行继承其 org_id；无法匹配的
        历史/CLI 行保持 NULL，继续计入平台口径。OperationalError 守卫保证
        重复执行幂等。
        """
        from sqlite3 import OperationalError
        try:
            self.conn.execute("ALTER TABLE projects ADD COLUMN org_id INTEGER")
        except OperationalError:
            pass
        self.conn.execute(
            "UPDATE projects SET org_id = ("
            "  SELECT op.org_id FROM org_projects op"
            "  WHERE op.name = projects.name LIMIT 1"
            ") WHERE org_id IS NULL AND EXISTS ("
            "  SELECT 1 FROM org_projects op WHERE op.name = projects.name"
            ")"
        )
        self.conn.commit()

    def _run_migration_v16(self):
        """Migration v16: ``collab_messages``（ADR-003 P1 协作问答审计表）。

        只存"结构化意图 + 带引用的回答"，不存自由闲聊：``kind`` 是受控枚举
        （question/answer/interrupt/reject/approve/conflict），``text`` 必须由
        事件/工件字段确定性生成。P0 的时间线不需要本表（可由 run 快照重放），
        所以这里只是新增，不改动既有表。CREATE IF NOT EXISTS 保证幂等。
        """
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS collab_messages (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id  INTEGER NOT NULL,
                project_id    TEXT,
                run_id        TEXT,
                seq           INTEGER NOT NULL,
                actor         TEXT NOT NULL,
                role          TEXT,
                kind          TEXT NOT NULL,
                status        TEXT,
                artifact_ref  TEXT,
                evidence_id   TEXT,
                text          TEXT NOT NULL,
                created_at    TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_collab_ws_run
                ON collab_messages (workspace_id, run_id, seq);
        """)
        self.conn.commit()

    def _run_migration_v17(self):
        """Migration v17: ``collab_messages.payload``（ADR-003 P2）。

        冲突事件需要结构化的 claims 与人工裁决 ``resolution``。列用 TEXT 存
        JSON（不引入 JSON 类型，保持 SQLite/PG 一致）。OperationalError 守卫
        保证重复执行幂等。
        """
        from sqlite3 import OperationalError
        try:
            self.conn.execute("ALTER TABLE collab_messages ADD COLUMN payload TEXT")
        except OperationalError:
            pass
        self.conn.commit()

    def _run_migration_v18(self):
        """Migration v18: provider_secrets.org_id 多租户隔离（SEC-PK P2）。

        SQLite 不支持 DROP COLUMN / 修改 UNIQUE 约束，故用 rebuild：
        建 provider_secrets_new（含 org_id + 新唯一约束）→ 历史行
        org_id 填 0（全局命名空间）→ 删旧表 → 重命名。先探测 org_id
        列是否已存在，保证幂等（重复执行 / 半完成恢复都安全）。
        """
        cols = {
            r["name"]
            for r in self.conn.execute("PRAGMA table_info(provider_secrets)")
        }
        if "org_id" in cols:
            return  # 已迁移（或新库 CREATE TABLE 已带 org_id）
        self.conn.executescript("""
            CREATE TABLE provider_secrets_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id INTEGER NOT NULL DEFAULT 0,
                provider TEXT NOT NULL,
                key_name TEXT NOT NULL,
                ciphertext TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_used_at TEXT,
                UNIQUE(org_id, provider, key_name)
            );
            INSERT INTO provider_secrets_new
                (id, org_id, provider, key_name, ciphertext,
                 created_at, updated_at, last_used_at)
            SELECT id, 0, provider, key_name, ciphertext,
                   created_at, updated_at, last_used_at
            FROM provider_secrets;
            DROP TABLE provider_secrets;
            ALTER TABLE provider_secrets_new RENAME TO provider_secrets;
        """)
        self.conn.commit()

    def _run_migration_v19(self):
        """Migration v19: provider_secret_audit 审计表（SEC-PK P3）。

        只记录标识符 + 动作（actor/org_id/provider/key_name/action），
        绝不落明文或密文。新库主 schema 已建表；此 hook 保证历史库升级
        时补建并推进版本号。CREATE IF NOT EXISTS → 幂等。
        """
        from sqlite3 import OperationalError
        try:
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS provider_secret_audit ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " actor TEXT NOT NULL, org_id INTEGER NOT NULL DEFAULT 0,"
                " provider TEXT NOT NULL, key_name TEXT NOT NULL,"
                " action TEXT NOT NULL, changed_at TEXT NOT NULL)"
            )
        except OperationalError:
            pass
        self.conn.commit()

    # ------------------------------------------------------------------
    # Usage Statistics
    # ------------------------------------------------------------------
    def record_activity(self, project_name: str):
        """Increment pipeline_run_count and update last_active_at for a project."""
        now = datetime.now().isoformat()
        self.conn.execute(
            "UPDATE projects SET pipeline_run_count = COALESCE(pipeline_run_count, 0) + 1, last_active_at = ? WHERE name = ?",
            (now, project_name)
        )
        self.conn.commit()

    def get_total_users(self) -> int:
        """Return total users across all organizations."""
        cur = self.conn.execute("SELECT COUNT(*) as c FROM users")
        return cur.fetchone()["c"]

    def get_total_projects(self) -> int:
        """Return total projects (both legacy and org-scoped)."""
        legacy = self.conn.execute("SELECT COUNT(*) as c FROM projects").fetchone()["c"]
        org = self.conn.execute("SELECT COUNT(*) as c FROM org_projects").fetchone()["c"]
        return legacy + org

    def get_usage_stats(self, exclude_demo: bool = False) -> dict:
        """Return aggregated usage statistics.

        ``exclude_demo`` drops the demo tenant from every tenanted counter:
        organizations/users by slug/email, and pipelines/ci_runs/reviews/evidence
        by ``org_id``.  Rows written before the v13 migration (``org_id IS
        NULL``) and CLI writes (``org_id = 0``) count as non-demo.
        """
        conn = self.conn

        demo_id = None
        if exclude_demo:
            from yuleosh.demo_cloud_sync import DEMO_ORG_SLUG

            row = conn.execute(
                "SELECT id FROM organizations WHERE slug = ?", (DEMO_ORG_SLUG,)
            ).fetchone()
            demo_id = row["id"] if row else None

        # Shared tenancy filter for the four org-scoped tables (table names are
        # literals, never user input).
        where, params = "", ()
        if demo_id is not None:
            where, params = " WHERE org_id IS NULL OR org_id <> ?", (demo_id,)

        def _count(table: str) -> int:
            return conn.execute(
                f"SELECT COUNT(*) as c FROM {table}{where}", params
            ).fetchone()["c"]

        pipe_count = _count("pipelines")
        ci_count = _count("ci_runs")
        review_count = _count("reviews")
        ev_count = _count("evidence")
        proj_count = _count("projects")

        if exclude_demo:
            from yuleosh.demo_cloud_sync import DEMO_EMAIL, DEMO_ORG_SLUG

            org_count = conn.execute(
                "SELECT COUNT(*) as c FROM organizations WHERE slug <> ?",
                (DEMO_ORG_SLUG,),
            ).fetchone()["c"]
            user_count = conn.execute(
                "SELECT COUNT(*) as c FROM users u"
                " LEFT JOIN organizations o ON u.org_id = o.id"
                " WHERE COALESCE(o.slug, '') <> ? AND u.email <> ?",
                (DEMO_ORG_SLUG, DEMO_EMAIL),
            ).fetchone()["c"]
        else:
            org_count = conn.execute(
                "SELECT COUNT(*) as c FROM organizations"
            ).fetchone()["c"]
            user_count = self.get_total_users()

        # Aggregate pipeline statuses
        pipe_statuses = conn.execute(
            f"SELECT status, COUNT(*) as c FROM pipelines{where} GROUP BY status",
            params,
        ).fetchall()

        # Aggregate CI layer statistics
        ci_layers = conn.execute(
            f"SELECT layer, COUNT(*) as c FROM ci_runs{where} GROUP BY layer",
            params,
        ).fetchall()

        return {
            "total_pipelines": pipe_count,
            "total_ci_runs": ci_count,
            "total_reviews": review_count,
            "total_evidence": ev_count,
            "total_projects": proj_count,
            "total_organizations": org_count,
            "total_users": user_count,
            "pipeline_statuses": {r["status"]: r["c"] for r in pipe_statuses},
            "ci_by_layer": {str(r["layer"]): r["c"] for r in ci_layers},
        }

    # A4 (v3.8.0): Store interface methods — eliminate bare conn.execute
    # in api/project.py / api/stats.py (SHALL-A4.1/4.2).

    def list_projects(self) -> list:
        """SELECT * FROM projects ORDER BY created_at DESC (A4)."""
        cur = self.conn.execute(
            "SELECT * FROM projects ORDER BY created_at DESC")
        return [dict(r) for r in cur.fetchall()]

    def update_project_spec_path(self, name: str, spec_path: str):
        """UPDATE projects SET spec_path=? WHERE name=? (A4)."""
        self.conn.execute(
            "UPDATE projects SET spec_path=? WHERE name=?", (spec_path, name))
        self.conn.commit()

    def get_project_stats(self) -> dict:
        """Aggregate project statistics across all store tables (A4).

        Mirrors the v3.7.0 api/project.py _project_stats query exactly
        (SHALL-A4.4): counts + pipeline status distribution.
        """
        conn = self.conn
        pipe_count = conn.execute("SELECT COUNT(*) as c FROM pipelines").fetchone()["c"]
        ci_count = conn.execute("SELECT COUNT(*) as c FROM ci_runs").fetchone()["c"]
        review_count = conn.execute("SELECT COUNT(*) as c FROM reviews").fetchone()["c"]
        ev_count = conn.execute("SELECT COUNT(*) as c FROM evidence").fetchone()["c"]
        proj_count = conn.execute("SELECT COUNT(*) as c FROM projects").fetchone()["c"]
        pipe_statuses = conn.execute(
            "SELECT status, COUNT(*) as c FROM pipelines GROUP BY status"
        ).fetchall()
        return {
            "projects": proj_count,
            "pipelines": pipe_count,
            "pipeline_statuses": {r["status"]: r["c"] for r in pipe_statuses},
            "ci_runs": ci_count,
            "reviews": review_count,
            "evidence_files": ev_count,
        }

    def count_ci_passed(self) -> int:
        """SELECT COUNT(*) FROM ci_runs WHERE status='passed' (A4)."""
        try:
            cur = self.conn.execute(
                "SELECT COUNT(*) as c FROM ci_runs WHERE status='passed'")
            return cur.fetchone()["c"]
        except Exception:
            return 0

    def get_pipeline_trend_rows(self, start_iso: str) -> list:
        """Pipeline rows since a start timestamp (A4 — stats trends)."""
        cur = self.conn.execute(
            "SELECT created_at, status FROM pipelines WHERE created_at >= ? "
            "ORDER BY created_at", (start_iso,))
        return [dict(r) for r in cur.fetchall()]

    def get_ci_trend_rows(self, start_iso: str) -> list:
        """CI run rows since a start timestamp (A4 — stats trends)."""
        cur = self.conn.execute(
            "SELECT started_at, status FROM ci_runs WHERE started_at >= ? "
            "ORDER BY started_at", (start_iso,))
        return [dict(r) for r in cur.fetchall()]

    def get_review_trend_rows(self, start_iso: str) -> list:
        """Review rows since a start timestamp (A4 — stats trends)."""
        cur = self.conn.execute(
            "SELECT created_at FROM reviews WHERE created_at >= ? "
            "ORDER BY created_at", (start_iso,))
        return [dict(r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Multi-tenant: Organizations
    # ------------------------------------------------------------------

    def create_organization(self, name: str, slug: str) -> dict:
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            "INSERT INTO organizations (name, slug, created_at) VALUES (?, ?, ?)",
            (name, slug, now)
        )
        self.conn.commit()
        return {"id": cur.lastrowid, "name": name, "slug": slug, "created_at": now}

    def get_organization(self, slug: str) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM organizations WHERE slug=?", (slug,))
        row = cur.fetchone()
        return dict(row) if row else None

    def get_organization_by_id(self, org_id: int) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM organizations WHERE id=?", (org_id,))
        row = cur.fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Role × module permission matrix (dashboard 权限矩阵, editable)
    # ------------------------------------------------------------------

    def get_role_permissions(self) -> dict:
        """Return {role: {module: level}} from the role_permissions table.

        Empty dict when the table has not been seeded yet.
        """
        rows = self.conn.execute(
            "SELECT role, module, level FROM role_permissions"
        ).fetchall()
        result: dict = {}
        for r in rows:
            result.setdefault(r["role"], {})[r["module"]] = r["level"]
        return result

    def save_role_permissions(self, matrix: dict) -> None:
        """Replace the whole role_permissions table atomically.

        ``matrix`` shape: {role: {module: level}}.
        """
        with self.conn:  # implicit transaction + commit
            self.conn.execute("DELETE FROM role_permissions")
            for role, perms in matrix.items():
                if not isinstance(perms, dict):
                    continue
                for module, level in perms.items():
                    self.conn.execute(
                        "INSERT INTO role_permissions (role, module, level) VALUES (?, ?, ?)",
                        (str(role), str(module), str(level)),
                    )

    # ── Permission-matrix audit log (dashboard 矩阵批量改 + 审计) ──

    def add_permission_audit(self, actor: str, role: str, module: str,
                             old_level: str | None, new_level: str) -> None:
        """Append one audit row for a single cell change."""
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT INTO role_permission_audit (actor, role, module, old_level, new_level, changed_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (str(actor), str(role), str(module), old_level, str(new_level), now),
        )
        self.conn.commit()

    def list_permission_audit(self, limit: int = 50) -> list[dict]:
        """Return the most recent matrix-change audit rows (newest first)."""
        rows = self.conn.execute(
            "SELECT id, actor, role, module, old_level, new_level, changed_at "
            "FROM role_permission_audit ORDER BY changed_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Pipeline run history (dashboard 运行过程看板 → 多次运行回看)
    # ------------------------------------------------------------------

    def record_pipeline_run(
        self,
        run_id: str,
        pipeline_name: str,
        op: str,
        mode: str | None,
        selected_steps: str | None,
        status: str,
        started_at: str,
        project_id: str | int | None = None,
    ) -> None:
        # project_id (v12, b1): 可空；历史调用不传 → NULL，不被任何 workspace 纳入。
        # 统一存 TEXT：桌面是字符串 uuid、云端是整数 id，coerce 后双后端一致。
        pid = str(project_id) if project_id is not None else None
        self.conn.execute(
            "INSERT INTO pipeline_runs (run_id, pipeline_name, op, mode, selected_steps, "
            "status, started_at, project_id) VALUES (?,?,?,?,?,?,?,?)",
            (run_id, pipeline_name, op, mode, selected_steps, status, started_at, pid),
        )
        self.conn.commit()

    def finish_pipeline_run(
        self, run_id: str, status: str, finished_at: str, snapshot: str | None = None
    ) -> None:
        if snapshot is not None:
            self.conn.execute(
                "UPDATE pipeline_runs SET status=?, finished_at=?, snapshot=? WHERE run_id=?",
                (status, finished_at, snapshot, run_id),
            )
        else:
            self.conn.execute(
                "UPDATE pipeline_runs SET status=?, finished_at=? WHERE run_id=?",
                (status, finished_at, run_id),
            )
        self.conn.commit()

    def list_pipeline_runs(self, pipeline_name: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT run_id, op, mode, status, started_at, finished_at, selected_steps "
            "FROM pipeline_runs WHERE pipeline_name=? ORDER BY started_at DESC LIMIT 50",
            (pipeline_name,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_pipeline_run(self, run_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT run_id, pipeline_name, op, mode, status, started_at, finished_at, snapshot "
            "FROM pipeline_runs WHERE run_id=?",
            (run_id,),
        ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Workspaces (多智能体协同空间, v12 / b1)
    # ------------------------------------------------------------------

    def ensure_workspace_for_project(self, project_id: str | int,
                                     name: str | None = None) -> dict:
        """幂等：project 已有关联 workspace 则返回之，否则建一个并绑定 role=primary."""
        project_id = str(project_id)
        existing = self.get_workspace_by_project(project_id)
        if existing is not None:
            return existing
        now = datetime.now().isoformat()
        ws_name = name or f"项目 {project_id} 的协作空间"
        cur = self.conn.execute(
            "INSERT INTO workspaces (name, status, memory_bank_id, created_at, updated_at) "
            "VALUES (?, 'idle', 'default', ?, ?)",
            (ws_name, now, now),
        )
        ws_id = cur.lastrowid
        self.conn.execute(
            "INSERT OR IGNORE INTO workspace_projects (workspace_id, project_id, role, joined_at) "
            "VALUES (?, ?, 'primary', ?)",
            (ws_id, project_id, now),
        )
        # v2: 新建 workspace 分配专属共享记忆 bank（ws:{id}）；bank 行由 manager 确保。
        self.conn.execute(
            "UPDATE workspaces SET memory_bank_id = ? WHERE id = ?",
            (f"ws:{ws_id}", ws_id),
        )
        self.conn.commit()
        self.set_active_project(ws_id, project_id)
        return self.get_workspace(ws_id)

    def get_workspace(self, workspace_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT id, name, status, active_project_id, memory_bank_id, "
            "created_at, updated_at FROM workspaces WHERE id = ?",
            (workspace_id,),
        ).fetchone()
        return dict(row) if row else None

    def get_workspace_by_project(self, project_id: str | int) -> dict | None:
        row = self.conn.execute(
            "SELECT w.id, w.name, w.status, w.active_project_id, w.memory_bank_id, "
            "w.created_at, w.updated_at "
            "FROM workspaces w JOIN workspace_projects wp ON w.id = wp.workspace_id "
            "WHERE wp.project_id = ?",
            (str(project_id),),
        ).fetchone()
        return dict(row) if row else None

    def list_workspace_projects(self, workspace_id: int) -> list[dict]:
        # 不 JOIN projects：桌面 project 是字符串 uuid、无 store projects 行，
        # 跨类型 JOIN 在 PG 会报错；project 名称由前端从工程列表补全。
        rows = self.conn.execute(
            "SELECT workspace_id, project_id, role, joined_at "
            "FROM workspace_projects WHERE workspace_id = ? ORDER BY joined_at",
            (workspace_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_project_to_workspace(self, workspace_id: int, project_id: str | int,
                                 role: str = "member") -> None:
        now = datetime.now().isoformat()
        # project_id UNIQUE：已属其它 workspace 时静默忽略（b2 迁移先删旧关联）。
        self.conn.execute(
            "INSERT OR IGNORE INTO workspace_projects (workspace_id, project_id, role, joined_at) "
            "VALUES (?, ?, ?, ?)",
            (workspace_id, str(project_id), role, now),
        )
        self.conn.commit()

    def remove_project_from_workspace(self, workspace_id: int,
                                      project_id: str | int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM workspace_projects WHERE workspace_id = ? AND project_id = ?",
            (workspace_id, str(project_id)),
        )
        self.conn.commit()
        return cur.rowcount == 1

    def set_active_project(self, workspace_id: int, project_id: str | int) -> None:
        # None 表示 workspace 无活动项目，存 NULL（不要 str(None)='None'）。
        val = None if project_id is None else str(project_id)
        self.conn.execute(
            "UPDATE workspaces SET active_project_id = ?, updated_at = ? WHERE id = ?",
            (val, datetime.now().isoformat(), workspace_id),
        )
        self.conn.commit()

    def set_workspace_status(self, workspace_id: int, status: str) -> None:
        self.conn.execute(
            "UPDATE workspaces SET status = ?, updated_at = ? WHERE id = ?",
            (status, datetime.now().isoformat(), workspace_id),
        )
        self.conn.commit()

    # ── collab_messages（ADR-003 P1）─────────────────────────────────

    def add_collab_message(self, workspace_id: int, kind: str, text: str,
                           actor: str, role: str | None = None,
                           run_id: str | None = None, project_id: str | None = None,
                           status: str | None = None, artifact_ref: str | None = None,
                           evidence_id: str | None = None,
                           payload: str | None = None) -> dict:
        """追加一条协作消息；``seq`` 按 (workspace, run) 单调递增。"""
        row = self.conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM collab_messages "
            "WHERE workspace_id = ? AND run_id IS ?",
            (workspace_id, run_id),
        ).fetchone()
        seq = int(row[0]) if row else 1
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            "INSERT INTO collab_messages (workspace_id, project_id, run_id, seq, actor,"
            " role, kind, status, artifact_ref, evidence_id, text, created_at, payload)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (workspace_id, project_id, run_id, seq, actor, role, kind, status,
             artifact_ref, evidence_id, text, now, payload),
        )
        self.conn.commit()
        return self.get_collab_message(cur.lastrowid)

    def update_collab_message(self, message_id: int, status: str | None = None,
                              payload: str | None = None) -> dict | None:
        """更新消息的 status / payload（P2 裁决用；权限在 manager 层校验）。"""
        sets, args = [], []
        if status is not None:
            sets.append("status = ?")
            args.append(status)
        if payload is not None:
            sets.append("payload = ?")
            args.append(payload)
        if not sets:
            return self.get_collab_message(message_id)
        args.append(int(message_id))
        self.conn.execute(
            f"UPDATE collab_messages SET {', '.join(sets)} WHERE id = ?", args
        )
        self.conn.commit()
        return self.get_collab_message(message_id)

    def get_collab_message(self, message_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM collab_messages WHERE id = ?", (int(message_id),)
        ).fetchone()
        return dict(row) if row else None

    def list_collab_messages(self, workspace_id: int, run_id: str | None = None,
                             project_id: str | None = None, kind: str | None = None,
                             limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM collab_messages WHERE workspace_id = ?"
        args: list = [workspace_id]
        if run_id is not None:
            sql += " AND run_id IS ?"
            args.append(run_id)
        if project_id is not None:
            sql += " AND project_id = ?"
            args.append(str(project_id))
        if kind is not None:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY seq ASC, id ASC LIMIT ?"
        args.append(int(limit))
        rows = self.conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def get_latest_pipeline_run_for_project(self, project_id: str | int) -> dict | None:
        """取该 project 最新一次 run（project_id IS NULL 的历史 run 不命中）。"""
        row = self.conn.execute(
            "SELECT run_id, pipeline_name, op, mode, selected_steps, status, "
            "started_at, finished_at, snapshot, project_id "
            "FROM pipeline_runs WHERE project_id = ? "
            "ORDER BY started_at DESC LIMIT 1",
            (str(project_id),),
        ).fetchone()
        return dict(row) if row else None

    def get_org_llm_config(self, org_id: int) -> dict:
        """Return the org's pinned LLM provider/model (v9).

        Returns {provider, model}; either may be None when unset, in which
        case the system falls back to env / task-route defaults.
        """
        try:
            row = self.conn.execute(
                "SELECT llm_provider, llm_model FROM organizations WHERE id=?",
                (org_id,)
            ).fetchone()
        except Exception:
            row = None
        if not row:
            return {"provider": None, "model": None}
        return {
            "provider": row["llm_provider"] or None,
            "model": row["llm_model"] or None,
        }

    def set_org_llm_config(self, org_id: int, provider: str | None = None,
                           model: str | None = None) -> dict:
        """Persist the org's pinned LLM provider/model (v9).

        None values are stored as NULL (meaning "use system default").
        """
        self.conn.execute(
            "UPDATE organizations SET llm_provider=?, llm_model=? WHERE id=?",
            (provider, model, org_id)
        )
        self.conn.commit()
        return self.get_org_llm_config(org_id)

    def count_org_users(self, org_id: int) -> int:
        """Count users belonging to an org (Phase 9, billing usage)."""
        row = self.conn.execute(
            "SELECT COUNT(*) FROM users WHERE org_id=?", (org_id,)
        ).fetchone()
        return row[0] if row else 0

    def list_organizations(self) -> list[dict]:
        cur = self.conn.execute("SELECT * FROM organizations ORDER BY created_at DESC")
        return [dict(r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Multi-tenant: Users
    # ------------------------------------------------------------------

    def create_user(self, org_id: int, email: str, role: str = "member", password_hash: str = None, status: str = "active") -> dict:
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            "INSERT INTO users (org_id, email, role, password_hash, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (org_id, email, role, password_hash, status, now)
        )
        self.conn.commit()
        return {"id": cur.lastrowid, "org_id": org_id, "email": email, "role": role, "password_hash": password_hash, "status": status, "created_at": now}

    def get_user(self, org_id: int, email: str) -> Optional[dict]:
        cur = self.conn.execute(
            "SELECT * FROM users WHERE org_id=? AND email=?", (org_id, email)
        )
        row = cur.fetchone()
        return dict(row) if row else None

    def update_user_password(self, org_id: int, email: str, password_hash: str) -> None:
        """Set/replace a user's bcrypt password_hash (used by demo seed)."""
        self.conn.execute(
            "UPDATE users SET password_hash=? WHERE org_id=? AND email=?",
            (password_hash, org_id, email),
        )
        self.conn.commit()

    def get_user_by_id(self, user_id: int) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM users WHERE id=?", (user_id,))
        row = cur.fetchone()
        return dict(row) if row else None

    def get_user_by_email(self, email: str) -> Optional[dict]:
        """Find a user by email across ALL organizations (signin semantics).

        Returns the first match or None.  Used by the demo-account seed so it
        can repair the documented credentials no matter which org the demo
        user happens to live in (e.g. org_id=86 instead of slug "demo").
        """
        cur = self.conn.execute(
            "SELECT * FROM users WHERE email=?", (email,)
        )
        row = cur.fetchone()
        return dict(row) if row else None

    def list_users(self, org_id: int) -> list[dict]:
        cur = self.conn.execute(
            "SELECT id, email, role, status, created_at FROM users WHERE org_id=? ORDER BY created_at",
            (org_id,)
        )
        return [dict(r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Multi-tenant: Org-scoped Projects
    # ------------------------------------------------------------------

    def create_org_project(self, org_id: int, name: str, slug: str, description: str = "") -> dict:
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            "INSERT INTO org_projects (org_id, name, slug, description, created_at) VALUES (?, ?, ?, ?, ?)",
            (org_id, name, slug, description, now)
        )
        self.conn.commit()
        return {"id": cur.lastrowid, "org_id": org_id, "name": name, "slug": slug,
                "description": description, "created_at": now}

    def get_org_project(self, org_id: int, slug: str) -> Optional[dict]:
        cur = self.conn.execute(
            "SELECT * FROM org_projects WHERE org_id=? AND slug=?", (org_id, slug)
        )
        row = cur.fetchone()
        return dict(row) if row else None

    def get_org_project_by_id(self, project_id: int) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM org_projects WHERE id=?", (project_id,))
        row = cur.fetchone()
        return dict(row) if row else None

    def list_org_projects(self, org_id: int) -> list[dict]:
        cur = self.conn.execute(
            "SELECT * FROM org_projects WHERE org_id=? ORDER BY created_at DESC", (org_id,)
        )
        return [dict(r) for r in cur.fetchall()]

    def update_org_project(self, org_id: int, slug: str, name: str = None,
                           new_slug: str = None, description: str = None):
        """UPDATE org_projects SET ... WHERE org_id=? AND slug=? (A4).

        Used to promote/rename a demo project in place without creating a
        duplicate row (the Dashboard lists projects by org_id + slug).
        """
        fields, params = [], []
        if name is not None:
            fields.append("name=?"); params.append(name)
        if new_slug is not None:
            fields.append("slug=?"); params.append(new_slug)
        if description is not None:
            fields.append("description=?"); params.append(description)
        if not fields:
            return
        params += [org_id, slug]
        self.conn.execute(
            "UPDATE org_projects SET " + ", ".join(fields) + " WHERE org_id=? AND slug=?",
            params,
        )
        self.conn.commit()

    def rename_project(self, old_name: str, new_name: str, new_description: str = None):
        """UPDATE projects SET name=?[, description=?] WHERE name=? (A4).

        Keeps the spec/pipeline chain (which resolves projects by name) pointing
        at the renamed project; spec_path is re-linked by the caller afterwards.
        """
        if new_description is not None:
            self.conn.execute(
                "UPDATE projects SET name=?, description=? WHERE name=?",
                (new_name, new_description, old_name),
            )
        else:
            self.conn.execute(
                "UPDATE projects SET name=? WHERE name=?", (new_name, old_name)
            )
        self.conn.commit()

    # ------------------------------------------------------------------
    # Multi-tenant: Sessions
    # ------------------------------------------------------------------

    def create_session(self, user_id: int, token: str, ttl_hours: int = 24) -> dict:
        now = datetime.now()
        expires = datetime.fromtimestamp(now.timestamp() + ttl_hours * 3600)
        # Use space separator (SQLite-compatible format) so that
        # comparisons against datetime('now') work correctly.
        # isoformat() with 'T' separator sorts differently from SQLite's space.
        now_str = now.isoformat(sep=" ")
        exp_str = expires.isoformat(sep=" ")
        # P1-6 (S-P1-02): store only sha256(token) — the raw JWT (which
        # embeds user identity and stays valid for the TTL) must never be
        # persisted in the DB where a leak would enable session hijacking.
        token_hash = _session_token_hash(token)
        self.conn.execute(
            "INSERT OR REPLACE INTO user_sessions (user_id, token, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (user_id, token_hash, now_str, exp_str)
        )
        self.conn.commit()
        return {"user_id": user_id, "token": token_hash, "created_at": now_str, "expires_at": exp_str}

    def get_session(self, token: str) -> Optional[dict]:
        token_hash = _session_token_hash(token)
        cur = self.conn.execute(
            "SELECT * FROM user_sessions WHERE token=? AND expires_at > datetime('now')",
            (token_hash,)
        )
        row = cur.fetchone()
        return dict(row) if row else None

    def delete_session(self, token: str):
        token_hash = _session_token_hash(token)
        self.conn.execute("DELETE FROM user_sessions WHERE token=?", (token_hash,))
        self.conn.commit()

    def cleanup_expired_sessions(self):
        self.conn.execute(
            "DELETE FROM user_sessions WHERE expires_at <= datetime('now')"
        )
        self.conn.commit()

    # ------------------------------------------------------------------
    # Spec parsing cache
    # ------------------------------------------------------------------

    def cache_spec_parse(self, spec_path: str, mtime: float, result: dict):
        """Cache spec parsing results keyed by path + mtime."""
        self.conn.execute(
            "INSERT OR REPLACE INTO spec_cache (spec_path, mtime, result_json, cached_at) VALUES (?, ?, ?, ?)",
            (spec_path, str(mtime), json.dumps(result), datetime.now().isoformat())
        )
        self.conn.commit()

    def get_cached_spec_parse(self, spec_path: str, mtime: float) -> Optional[dict]:
        """Return cached parse result if spec hasn't changed, else None."""
        cur = self.conn.execute(
            "SELECT result_json FROM spec_cache WHERE spec_path=? AND mtime=?",
            (spec_path, str(mtime))
        )
        row = cur.fetchone()
        if row:
            return json.loads(row["result_json"])
        return None

    def create_api_key(self, key_hash: str, label: str, prefix: str) -> dict:
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            "INSERT INTO api_keys (key_hash, label, prefix, created_at) VALUES (?, ?, ?, ?)",
            (key_hash, label, prefix, now)
        )
        self.conn.commit()
        return {"id": cur.lastrowid, "label": label, "prefix": prefix, "created_at": now, "revoked": 0}

    def get_api_key_by_hash(self, key_hash: str):
        cur = self.conn.execute(
            "SELECT * FROM api_keys WHERE key_hash=?", (key_hash,)
        )
        row = cur.fetchone()
        return dict(row) if row else None

    def list_api_keys(self) -> list[dict]:
        cur = self.conn.execute(
            "SELECT id, label, prefix, created_at, last_used_at, revoked FROM api_keys ORDER BY created_at DESC"
        )
        return [dict(r) for r in cur.fetchall()]

    def revoke_api_key(self, key_id: int) -> bool:
        cur = self.conn.execute(
            "UPDATE api_keys SET revoked=1 WHERE id=? AND revoked=0", (key_id,)
        )
        self.conn.commit()
        return cur.rowcount > 0

    def update_api_key_last_used(self, key_id: int):
        now = datetime.now().isoformat()
        self.conn.execute(
            "UPDATE api_keys SET last_used_at=? WHERE id=?", (now, key_id)
        )
        self.conn.commit()

    # ── Encrypted provider secrets (SEC-PK) ────────────────────────────

    def set_provider_secret(self, provider: str, key_name: str,
                            ciphertext: str, org_id: int = 0) -> dict:
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT INTO provider_secrets (org_id, provider, key_name, "
            "ciphertext, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(org_id, provider, key_name) DO UPDATE SET "
            "ciphertext=excluded.ciphertext, updated_at=excluded.updated_at",
            (org_id, provider, key_name, ciphertext, now, now),
        )
        self.conn.commit()
        cur = self.conn.execute(
            "SELECT id, org_id, provider, key_name, created_at, updated_at, "
            "last_used_at FROM provider_secrets "
            "WHERE org_id=? AND provider=? AND key_name=?",
            (org_id, provider, key_name),
        )
        return dict(cur.fetchone())

    def get_provider_secret_ciphertext(self, provider: str, key_name: str,
                                        org_id: int = 0,
                                        fallback: bool = True) -> Optional[str]:
        if fallback:
            # org's own key wins; fall back to the shared global (org_id=0)
            cur = self.conn.execute(
                "SELECT ciphertext FROM provider_secrets "
                "WHERE provider=? AND key_name=? AND org_id IN (?, 0) "
                "ORDER BY CASE org_id WHEN ? THEN 0 ELSE 1 END LIMIT 1",
                (provider, key_name, org_id, org_id),
            )
        else:
            cur = self.conn.execute(
                "SELECT ciphertext FROM provider_secrets "
                "WHERE provider=? AND key_name=? AND org_id=?",
                (provider, key_name, org_id),
            )
        row = cur.fetchone()
        return row["ciphertext"] if row else None

    def list_provider_secrets(self, org_id: int | None = None) -> list[dict]:
        if org_id is None:
            cur = self.conn.execute(
                "SELECT id, org_id, provider, key_name, created_at, updated_at, "
                "last_used_at FROM provider_secrets ORDER BY org_id, provider, key_name"
            )
        else:
            cur = self.conn.execute(
                "SELECT id, org_id, provider, key_name, created_at, updated_at, "
                "last_used_at FROM provider_secrets WHERE org_id=? "
                "ORDER BY provider, key_name",
                (org_id,),
            )
        return [dict(r) for r in cur.fetchall()]

    def delete_provider_secret(self, secret_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM provider_secrets WHERE id=?", (secret_id,)
        )
        self.conn.commit()
        return cur.rowcount > 0

    def touch_provider_secret_used(self, provider: str, key_name: str,
                                   org_id: int = 0):
        now = datetime.now().isoformat()
        self.conn.execute(
            "UPDATE provider_secrets SET last_used_at=? "
            "WHERE provider=? AND key_name=? AND org_id=?",
            (now, provider, key_name, org_id),
        )
        self.conn.commit()

    def add_provider_secret_audit(self, actor: str, org_id: int,
                                  provider: str, key_name: str,
                                  action: str) -> dict:
        """Append one audit row (identifiers + action; never the secret)."""
        now = datetime.now().isoformat()  # noqa: DTZ005 — 与同文件其余时间戳一致
        cur = self.conn.execute(
            "INSERT INTO provider_secret_audit "
            "(actor, org_id, provider, key_name, action, changed_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (str(actor), int(org_id), str(provider), str(key_name),
             str(action), now),
        )
        self.conn.commit()
        return {
            "id": cur.lastrowid,
            "actor": str(actor),
            "org_id": int(org_id),
            "provider": str(provider),
            "key_name": str(key_name),
            "action": str(action),
            "changed_at": now,
        }

    def list_provider_secret_audit(self, org_id: int | None = None) -> list[dict]:
        """Most recent audit rows (newest first), org-scoped or all.

        Never returns plaintext or ciphertext — the table stores none.
        """
        if org_id is None:
            cur = self.conn.execute(
                "SELECT id, actor, org_id, provider, key_name, action, changed_at "
                "FROM provider_secret_audit ORDER BY changed_at DESC LIMIT 200"
            )
        else:
            cur = self.conn.execute(
                "SELECT id, actor, org_id, provider, key_name, action, changed_at "
                "FROM provider_secret_audit WHERE org_id=? "
                "ORDER BY changed_at DESC LIMIT 200",
                (int(org_id),),
            )
        return [dict(r) for r in cur.fetchall()]

    def get_migration_version(self) -> int:
        cur = self.conn.execute("SELECT value FROM _meta WHERE key='migration_version'")
        row = cur.fetchone()
        return int(row["value"]) if row else 0

    # ------------------------------------------------------------------
    # First-run Wizard
    # ------------------------------------------------------------------

    def is_wizard_completed(self) -> bool:
        """Check if the first-run wizard has been completed."""
        cur = self.conn.execute("SELECT value FROM _meta WHERE key='wizard_completed'")
        row = cur.fetchone()
        return row is not None and row["value"] == "1"

    def complete_wizard(self, org_id: int = 0):
        """Mark the first-run wizard as completed.

        Args:
            org_id: Organization ID for audit trail (default 0).
        """
        self.conn.execute(
            "INSERT OR REPLACE INTO _meta (key, value) VALUES ('wizard_completed', '1')"
        )
        self.conn.commit()

    def save_pipeline(self, name: str, data: dict):
        self.conn.execute("""INSERT OR REPLACE INTO pipelines 
            (name, spec_path, status, created_at, updated_at, artifacts, steps, errors, org_id)
            VALUES (?,?,?,?,?,?,?,?,?)""", (
            name, data.get("spec_path",""), data.get("status","created"),
            data.get("created_at",datetime.now().isoformat()),
            data.get("updated_at",datetime.now().isoformat()),
            json.dumps(data.get("artifacts",{})), json.dumps(data.get("steps",[])),
            json.dumps(data.get("errors",[])), data.get("org_id"),
        ))
        self.conn.commit()

    def get_pipeline(self, name: str) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM pipelines WHERE name=?", (name,))
        row = cur.fetchone()
        return dict(row) if row else None

    def list_pipelines(self) -> list[dict]:
        cur = self.conn.execute("SELECT name,status,created_at,updated_at FROM pipelines ORDER BY created_at DESC")
        return [dict(r) for r in cur.fetchall()]

    def save_ci(self, data: dict):
        self.conn.execute("""INSERT INTO ci_runs 
            (layer, commit_hash, status, started_at, completed_at, stages, coverage, errors, org_id)
            VALUES (?,?,?,?,?,?,?,?,?)""", (
            data.get("layer",0), data.get("commit",""), data.get("status","running"),
            data.get("started_at",datetime.now().isoformat()), data.get("completed_at"),
            json.dumps(data.get("stages",[])), json.dumps(data.get("coverage")),
            json.dumps(data.get("errors",[])), data.get("org_id"),
        ))
        self.conn.commit()

    def list_ci(self, limit: int = 10) -> list[dict]:
        cur = self.conn.execute("SELECT * FROM ci_runs ORDER BY started_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in cur.fetchall()]

    def save_review(self, task_name: str, data: dict):
        self.conn.execute("""INSERT OR REPLACE INTO reviews
            (task_name, decision, status, created_at, data, org_id) VALUES (?,?,?,?,?,?)""",
            (task_name, data.get("decision"), data.get("status","running"),
             data.get("created_at",datetime.now().isoformat()), json.dumps(data),
             data.get("org_id")))
        self.conn.commit()

    def list_reviews(self, limit: int = 10) -> list[dict]:
        cur = self.conn.execute(
            "SELECT task_name,decision,status,created_at FROM reviews ORDER BY created_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in cur.fetchall()]

    def log_evidence(self, name: str, type_: str, path: str, size: int = 0,
                     org_id: int | None = None):
        self.conn.execute(
            "INSERT INTO evidence (name,type,path,size,created_at,org_id)"
            " VALUES (?,?,?,?,?,?)",
            (name, type_, path, size, datetime.now().isoformat(), org_id))
        self.conn.commit()

    def list_evidence(self) -> list[dict]:
        cur = self.conn.execute("SELECT * FROM evidence ORDER BY created_at DESC")
        return [dict(r) for r in cur.fetchall()]

    def init_project(self, name: str, description: str = "", org_id: int | None = None):
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT OR IGNORE INTO projects (name,description,created_at,updated_at,org_id)"
            " VALUES (?,?,?,?,?)",
            (name, description, now, now, org_id))
        self.conn.commit()

    def get_project(self, name: str) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM projects WHERE name=?", (name,))
        row = cur.fetchone()
        return dict(row) if row else None

    def setup(self):
        """Explicit initialization — runs migrations."""
        self._migrate()
        return self

    def close(self):
        self.conn.close()

    # ── v0.9.0: Usage & Subscription ─────────────────────────────────────────

    def record_usage(self, org_id: int, project_id: int, resource: str, amount: int,
                     user_id: int | None = None, run_id: str | None = None,
                     user_email: str | None = None):
        """Record a usage event.

        user_id / run_id / user_email (v8, 2026-08-10): optional user
        attribution so LLM token consumption can be split per user.
        Historical callers omit them → NULL columns, fully backward compatible.

        The demo tenant is excluded from billing: its events are dropped at
        the write layer so raw ``usage_log`` exports/analytics never count it.
        """
        from yuleosh.demo_cloud_sync import is_demo_org

        if is_demo_org(self, org_id):
            return
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT INTO usage_log (org_id, project_id, resource, amount, recorded_at,"
            " user_id, run_id, user_email) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (org_id, project_id, resource, amount, now, user_id, run_id, user_email)
        )
        self.conn.commit()

    def get_monthly_usage(self, org_id: int) -> dict:
        """Get aggregated usage for the current month.

        The demo tenant is excluded from billing/metrics.
        """
        from yuleosh.demo_cloud_sync import is_demo_org

        if is_demo_org(self, org_id):
            return {"project_count": 0, "pipeline_runs": 0, "llm_tokens": 0, "storage_mb": 0}
        month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
        rows = self.conn.execute(
            "SELECT resource, SUM(amount) FROM usage_log WHERE org_id=? AND recorded_at >= ? GROUP BY resource",
            (org_id, month_start)
        ).fetchall()
        usage = {"project_count": 0, "pipeline_runs": 0, "llm_tokens": 0, "storage_mb": 0}
        for resource, total in rows:
            usage[resource] = total
        # Count projects for this org
        proj_count = self.conn.execute(
            "SELECT COUNT(*) FROM org_projects WHERE org_id=?", (org_id,)
        ).fetchone()[0]
        usage["project_count"] = proj_count
        return usage

    def get_monthly_usage_by_user(self, org_id: int) -> list[dict]:
        """Per-user usage breakdown for the current month (v8, Portal billing).

        Returns rows: {user_id, user_email, llm_tokens, pipeline_runs}
        — only rows carrying user attribution (user_id NOT NULL); historical
        NULL rows are excluded from the per-user split (still counted in the
        org total via get_monthly_usage).
        """
        from yuleosh.demo_cloud_sync import is_demo_org

        if is_demo_org(self, org_id):
            return []
        month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
        rows = self.conn.execute(
            "SELECT user_id, user_email,"
            " SUM(CASE WHEN resource='llm_tokens' THEN amount ELSE 0 END) AS llm_tokens,"
            " SUM(CASE WHEN resource='pipeline_runs' THEN amount ELSE 0 END) AS pipeline_runs"
            " FROM usage_log"
            " WHERE org_id=? AND recorded_at >= ? AND user_id IS NOT NULL"
            " GROUP BY user_id, user_email"
            " ORDER BY llm_tokens DESC",
            (org_id, month_start)
        ).fetchall()
        return [{
            "user_id": r["user_id"],
            "user_email": r["user_email"] or "",
            "llm_tokens": r["llm_tokens"] or 0,
            "pipeline_runs": r["pipeline_runs"] or 0,
        } for r in rows]

    def get_user_usage_summary(self, org_id: int, user_id: Any) -> dict:
        """Single-user usage summary for the "我的用量" cockpit panel (v9).

        Aggregates, for ``user_id`` within ``org_id``:
          - pipeline_runs : count of pipeline invocations (usage_log)
          - llm_calls     : count of LLM/agent invocations (llm_calls.jsonl)
          - tokens_in/out : prompt/completion tokens (llm_calls.jsonl)
          - cost          : estimated USD cost (llm_calls.jsonl)
          - current_model : last model used by this user (or org default)

        user_id is matched as text (the dev user is the string "local-dev";
        real users carry an int id — SQLite stores both, so CAST avoids misses).
        """
        from yuleosh.demo_cloud_sync import is_demo_org

        if is_demo_org(self, org_id):
            return {
                "user_id": user_id,
                "pipeline_runs": 0,
                "llm_calls": 0,
                "tokens_in": 0,
                "tokens_out": 0,
                "cost": 0.0,
                "current_model": None,
            }
        uid = str(user_id)
        pipeline_runs = self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM usage_log"
            " WHERE org_id=? AND resource='pipeline_runs' AND CAST(user_id AS TEXT)=?",
            (org_id, uid)
        ).fetchone()[0] or 0

        llm_calls = 0
        tokens_in = 0
        tokens_out = 0
        cost = 0.0
        last_model = None
        try:
            from yuleosh.llm.cost import CostLogger
            log_path = CostLogger._ensure_log_path()
            if os.path.exists(log_path):
                with open(log_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                        except Exception:
                            continue
                        if str(rec.get("user_id")) != uid:
                            continue
                        llm_calls += 1
                        tokens_in += int(rec.get("tokens_in") or 0)
                        tokens_out += int(rec.get("tokens_out") or 0)
                        try:
                            cost += float(rec.get("cost") or 0)
                        except (TypeError, ValueError):
                            pass
                        if rec.get("model"):
                            last_model = rec.get("model")
        except Exception as e:  # noqa: BLE001
            log.warning("get_user_usage_summary llm log parse failed: %s", e)

        # current model: last used by user, else org-pinned default
        current_model = last_model
        if not current_model:
            try:
                org_cfg = self.get_org_llm_config(org_id)
                current_model = org_cfg.get("model") or org_cfg.get("provider")
            except Exception:
                pass

        return {
            "user_id": user_id,
            "pipeline_runs": int(pipeline_runs),
            "llm_calls": llm_calls,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cost": round(cost, 4),
            "current_model": current_model,
        }

    def get_subscription(self, org_id: int):
        """Get subscription info for an org."""
        row = self.conn.execute(
            "SELECT * FROM subscriptions WHERE org_id=?", (org_id,)
        ).fetchone()
        return dict(row) if row else None

    def upsert_subscription(self, org_id: int, data: dict):
        """Create or update subscription."""
        existing = self.get_subscription(org_id)
        now = datetime.now().isoformat()
        if existing:
            # Static parameterized UPDATE — all column names are hardcoded
            self.conn.execute(
                """UPDATE subscriptions SET
                    stripe_subscription_id = COALESCE(?, stripe_subscription_id),
                    stripe_customer_id = COALESCE(?, stripe_customer_id),
                    tier = COALESCE(?, tier),
                    status = COALESCE(?, status),
                    current_period_end = COALESCE(?, current_period_end)
                WHERE org_id = ?""",
                (data.get("stripe_subscription_id"), data.get("stripe_customer_id"),
                 data.get("tier"), data.get("status"),
                 data.get("current_period_end"), org_id)
            )
        else:
            self.conn.execute(
                "INSERT INTO subscriptions (org_id, stripe_subscription_id, stripe_customer_id, tier, status, current_period_end, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (org_id, data.get("stripe_subscription_id", ""), data.get("stripe_customer_id", ""),
                 data.get("tier", "pro"), data.get("status", "active"),
                 data.get("current_period_end", ""), now)
            )
        self.conn.commit()

    def update_org_tier(self, org_id: int, tier: str):
        """Update organization tier."""
        self.conn.execute("UPDATE organizations SET tier=? WHERE id=?", (tier, org_id))
        self.conn.commit()

    def get_org_by_stripe_subscription(self, sub_id: str):
        """Find organization by Stripe subscription ID."""
        row = self.conn.execute(
            "SELECT org_id FROM subscriptions WHERE stripe_subscription_id=?", (sub_id,)
        ).fetchone()
        if row:
            return self.get_organization_by_id(row["org_id"])
        return None
