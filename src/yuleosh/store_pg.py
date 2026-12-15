# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""yuleOSH PostgreSQL Store — production-grade multi-tenant storage.

Replaces SQLite Store when YULEOSH_DB_URL starts with postgresql://
Schema automatically migrated on first connect.
"""

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from yuleosh.store_interface import AbstractStore


class PostgresStore(AbstractStore):
    """PostgreSQL-backed persistent store. Thread-safe via per-thread connections."""

    _instances = {}
    _lock = threading.Lock()

    def __new__(cls, dsn: Optional[str] = None):
        key = dsn or "default"
        with cls._lock:
            if key not in cls._instances:
                instance = super().__new__(cls)
                resolved_dsn = dsn or os.environ.get("YULEOSH_DB_URL")
                if not resolved_dsn:
                    raise ValueError(
                        "PostgreSQL connection string is required. "
                        "Set the YULEOSH_DB_URL environment variable, e.g.:\n"
                        "  export YULEOSH_DB_URL=postgresql://user:password@host:5432/database\n"
                        "Or pass the dsn parameter to PostgresStore(dsn=...)"
                    )
                instance.dsn = resolved_dsn
                instance._local = threading.local()
                # CQ-P1-01: _migrate in __new__ is kept for backward compat;
                # call setup() explicitly to mitigate IO-during-creation risk.
                import logging
                logging.getLogger("yuleosh.store_pg").warning(
                    "_migrate() called from __new__ (CQ-P1-01). Consider calling PostgresStore.setup() explicitly instead."
                )
                instance._migrate()
                cls._instances[key] = instance
            return cls._instances[key]

    def setup(self):
        """Explicit async-safe initialization: runs migrations if needed.

        Call this after store creation to separate IO from object creation.
        """
        self._migrate()
        return self

    @classmethod
    def reset(cls):
        """Clear all instances (for testing)."""
        cls._instances = {}

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    @property
    def conn(self):
        """Get a database connection (per-thread, created on demand)."""
        import psycopg2
        # Each thread gets its own connection via threading.local()
        if not hasattr(self._local, 'conn') or self._local.conn is None or self._local.conn.closed:
            self._local.conn = psycopg2.connect(self.dsn)
            self._local.conn.autocommit = True
        return self._local.conn

    def close(self):
        """Close the current thread's connection."""
        if hasattr(self._local, 'conn') and self._local.conn and not self._local.conn.closed:
            self._local.conn.close()
            self._local.conn = None

    # ------------------------------------------------------------------
    # Schema & Migration
    # ------------------------------------------------------------------

    _MIGRATION_VERSION = 19  # v0.19: provider_secret_audit 审计表（SEC-PK P3）

    def _ensure_schema(self):
        """Create all tables if they don't exist."""
        with self.conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS _meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
            """)
        self.conn.commit()

    def _migrate(self):
        """Run all migrations. Uses _meta.migration_version for tracking."""
        with self.conn.cursor() as cur:
            # Meta table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS _meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
            """)

            # Core tables
            cur.execute("""
                CREATE TABLE IF NOT EXISTS pipelines (
                    id SERIAL PRIMARY KEY,
                    name TEXT UNIQUE NOT NULL,
                    spec_path TEXT, status TEXT DEFAULT 'created',
                    created_at TEXT, updated_at TEXT,
                    artifacts TEXT DEFAULT '{}', steps TEXT DEFAULT '[]',
                    errors TEXT DEFAULT '[]', org_id INTEGER
                );
                CREATE TABLE IF NOT EXISTS ci_runs (
                    id SERIAL PRIMARY KEY,
                    layer INTEGER NOT NULL, commit_hash TEXT,
                    status TEXT DEFAULT 'running',
                    started_at TEXT, completed_at TEXT,
                    stages TEXT DEFAULT '[]', coverage TEXT,
                    errors TEXT DEFAULT '[]', org_id INTEGER
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    id SERIAL PRIMARY KEY,
                    task_name TEXT NOT NULL, decision TEXT,
                    status TEXT DEFAULT 'running',
                    created_at TEXT, data TEXT DEFAULT '{}', org_id INTEGER
                );
                CREATE TABLE IF NOT EXISTS evidence (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL, type TEXT, path TEXT,
                    size INTEGER, created_at TEXT, org_id INTEGER
                );
                CREATE TABLE IF NOT EXISTS projects (
                    id SERIAL PRIMARY KEY,
                    name TEXT UNIQUE NOT NULL, description TEXT,
                    spec_path TEXT,
                    created_at TEXT, updated_at TEXT,
                    pipeline_run_count INTEGER DEFAULT 0,
                    last_active_at TEXT,
                    org_id INTEGER
                );

                -- Multi-tenant tables
                CREATE TABLE IF NOT EXISTS organizations (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    slug TEXT UNIQUE NOT NULL,
                    tier TEXT DEFAULT 'pro',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                    id SERIAL PRIMARY KEY,
                    org_id INTEGER NOT NULL REFERENCES organizations(id),
                    email TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'member',
                    password_hash TEXT DEFAULT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(org_id, email)
                );
                CREATE TABLE IF NOT EXISTS org_projects (
                    id SERIAL PRIMARY KEY,
                    org_id INTEGER NOT NULL REFERENCES organizations(id),
                    name TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(org_id, slug)
                );
                CREATE TABLE IF NOT EXISTS user_sessions (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    token TEXT UNIQUE NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS usage_log (
                    id SERIAL PRIMARY KEY,
                    org_id INTEGER NOT NULL REFERENCES organizations(id),
                    project_id INTEGER,
                    resource TEXT NOT NULL,
                    amount INTEGER NOT NULL DEFAULT 1,
                    recorded_at TEXT NOT NULL,
                    user_id INTEGER,
                    run_id TEXT,
                    user_email TEXT
                );
                CREATE TABLE IF NOT EXISTS subscriptions (
                    id SERIAL PRIMARY KEY,
                    org_id INTEGER NOT NULL UNIQUE REFERENCES organizations(id),
                    stripe_subscription_id TEXT,
                    stripe_customer_id TEXT,
                    tier TEXT NOT NULL DEFAULT 'community',
                    status TEXT NOT NULL DEFAULT 'active',
                    current_period_end TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS api_keys (
                    id SERIAL PRIMARY KEY,
                    key_hash TEXT UNIQUE NOT NULL,
                    label TEXT NOT NULL,
                    prefix TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS provider_secrets (
                    id SERIAL PRIMARY KEY,
                    org_id INTEGER NOT NULL DEFAULT 0,
                    provider TEXT NOT NULL,
                    key_name TEXT NOT NULL,
                    ciphertext TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_used_at TEXT,
                    UNIQUE(org_id, provider, key_name)
                );
                CREATE TABLE IF NOT EXISTS spec_cache (
                    spec_path TEXT NOT NULL,
                    mtime TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    cached_at TEXT NOT NULL,
                    PRIMARY KEY (spec_path, mtime)
                );
            """)
        self.conn.commit()

        # Workspace 地基 (v12, 2026-12-10): 与 SQLite store 对齐（硬约束：
        # 新表/迁移双后端同步）。PG 用 CREATE TABLE IF NOT EXISTS 幂等建表；
        # pipeline_runs 在 PG 此前未建，此处一并创建（含 project_id），并用
        # ADD COLUMN IF NOT EXISTS 守卫已有库的幂等迁移。
        with self.conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS workspaces (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'idle',
                    active_project_id TEXT,
                    memory_bank_id TEXT NOT NULL DEFAULT 'default',
                    created_at TEXT,
                    updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS workspace_projects (
                    workspace_id INTEGER NOT NULL REFERENCES workspaces(id),
                    project_id TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL DEFAULT 'primary',
                    joined_at TEXT,
                    PRIMARY KEY (workspace_id, project_id)
                );
                CREATE TABLE IF NOT EXISTS pipeline_runs (
                    run_id TEXT PRIMARY KEY,
                    pipeline_name TEXT NOT NULL,
                    op TEXT NOT NULL,
                    mode TEXT,
                    selected_steps TEXT,
                    status TEXT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    snapshot TEXT,
                    project_id TEXT
                );
                ALTER TABLE pipeline_runs ADD COLUMN IF NOT EXISTS project_id TEXT;

                -- v13: 租户归属（可空，历史行/CLI 写入为 NULL，视为非 demo）
                ALTER TABLE pipelines ADD COLUMN IF NOT EXISTS org_id INTEGER;
                ALTER TABLE ci_runs ADD COLUMN IF NOT EXISTS org_id INTEGER;
                ALTER TABLE reviews ADD COLUMN IF NOT EXISTS org_id INTEGER;
                ALTER TABLE evidence ADD COLUMN IF NOT EXISTS org_id INTEGER;
                -- v15: projects 租户归属（可空，历史/CLI 写入为 NULL，视为非 demo）
                ALTER TABLE projects ADD COLUMN IF NOT EXISTS org_id INTEGER;

                -- v16: 协作问答审计（ADR-003 P1）；与 SQLite 迁移 v16 等价
                CREATE TABLE IF NOT EXISTS collab_messages (
                    id            SERIAL PRIMARY KEY,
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
                -- v17: 冲突 claims / 裁决 resolution（JSON 文本，可回放）
                ALTER TABLE collab_messages ADD COLUMN IF NOT EXISTS payload TEXT;

                -- v18: provider_secrets 多租户隔离（SEC-PK P2）。
                -- 旧库 UNIQUE(provider, key_name) 约束名由 PG 自动生成为
                -- provider_secrets_provider_key_name_key，先删除再建
                -- (org_id, provider, key_name) 唯一索引。三条语句均幂等：
                -- 新库 CREATE TABLE 已含 org_id 列，ADD/DROP 为 no-op。
                ALTER TABLE provider_secrets ADD COLUMN IF NOT EXISTS org_id INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE provider_secrets DROP CONSTRAINT IF EXISTS provider_secrets_provider_key_name_key;
                CREATE UNIQUE INDEX IF NOT EXISTS ux_provider_secrets_org
                    ON provider_secrets (org_id, provider, key_name);

                -- v19: provider key 审计（SEC-PK P3）：仅标识符 + 动作，
                -- 绝不存明文/密文。两条语句均幂等。
                CREATE TABLE IF NOT EXISTS provider_secret_audit (
                    id SERIAL PRIMARY KEY,
                    actor TEXT NOT NULL,
                    org_id INTEGER NOT NULL DEFAULT 0,
                    provider TEXT NOT NULL,
                    key_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    changed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_provider_secret_audit_org
                    ON provider_secret_audit (org_id, changed_at);
            """)
            # reviews.task_name 是 save_review 的 ON CONFLICT 目标，必须有唯一
            # 索引，否则 PG 直接报 42P10（no unique or exclusion constraint
            # matching）。连接是 autocommit（见 conn property），语句彼此独立，
            # 因此历史库存在重复行时只告警，不会拖垮整个迁移。
            try:
                cur.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_reviews_task_name"
                    " ON reviews (task_name)"
                )
            except Exception as exc:  # noqa: BLE001
                import logging

                logging.getLogger("yuleosh.store_pg").warning(
                    "reviews.task_name 存在重复行，跳过唯一索引：%s", exc
                )
            # v14: 按 cloud-sync 路径回填 pipelines.org_id。建表/加列全程幂等，
            # 但回填是数据操作，用 _meta 版本门控，避免每次启动都全表扫描。
            cur.execute(
                "SELECT value FROM _meta WHERE key='migration_version'"
            )
            _prev = cur.fetchone()
            try:
                _prev_version = int(_prev[0]) if _prev else 0
            except (TypeError, ValueError):
                _prev_version = 0
            if _prev_version < 14:
                self._backfill_pipeline_org_id(cur)
            if _prev_version < 15:
                self._backfill_projects_org_id(cur)
            # PG 此前不写 _meta 版本号；这里对齐到 SQLite，使 get_migration_version
            # 与 SQLite 对称（PG 全程幂等建表，不依赖版本门控）。
            cur.execute(
                "INSERT INTO _meta (key, value) VALUES ('migration_version', %s) "
                "ON CONFLICT (key) DO UPDATE SET value=%s",
                (str(self._MIGRATION_VERSION), str(self._MIGRATION_VERSION)),
            )
        self.conn.commit()

    @staticmethod
    def _backfill_pipeline_org_id(cur) -> None:
        """Attribute ``pipelines.org_id`` from cloud-sync ``spec_path`` (v14).

        与 SQLite 的 ``_run_migration_v14`` 同口径：只回填能由路径确定租户的
        行，其余保持 NULL。
        """
        from yuleosh.store import org_id_from_spec_path

        cur.execute(
            "SELECT id, spec_path FROM pipelines"
            " WHERE org_id IS NULL AND spec_path IS NOT NULL AND spec_path <> ''"
        )
        updates = []
        for row in cur.fetchall():
            org_id = org_id_from_spec_path(row[1])
            if org_id is not None:
                updates.append((org_id, row[0]))
        for org_id, row_id in updates:
            cur.execute("UPDATE pipelines SET org_id=%s WHERE id=%s", (org_id, row_id))

    @staticmethod
    def _backfill_projects_org_id(cur) -> None:
        """Attribute ``projects.org_id`` from ``org_projects`` by name (v15).

        与 SQLite 的 ``_run_migration_v15`` 同口径：按 name 匹配回填，无法
        匹配的历史/CLI 行保持 NULL。
        """
        cur.execute(
            "UPDATE projects SET org_id = op.org_id"
            " FROM org_projects op"
            " WHERE op.name = projects.name AND projects.org_id IS NULL"
        )

    # ------------------------------------------------------------------
    # Multi-tenant: Organizations
    # ------------------------------------------------------------------

    def create_organization(self, name: str, slug: str) -> dict:
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO organizations (name, slug, created_at) VALUES (%s, %s, %s) RETURNING id",
                (name, slug, now)
            )
            row_id = cur.fetchone()[0]
        self.conn.commit()
        return {"id": row_id, "name": name, "slug": slug, "created_at": now}

    def get_organization(self, slug: str) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM organizations WHERE slug=%s", (slug,))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def get_organization_by_id(self, org_id: int) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM organizations WHERE id=%s", (org_id,))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def count_org_users(self, org_id: int) -> int:
        """Count users belonging to an org (Phase 9, billing usage)."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM users WHERE org_id=%s", (org_id,))
            row = cur.fetchone()
            return row[0] if row else 0

    def list_organizations(self) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM organizations ORDER BY created_at DESC")
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Multi-tenant: Users
    # ------------------------------------------------------------------

    def create_user(self, org_id: int, email: str, role: str = "member", password_hash: str = None) -> dict:
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (org_id, email, role, password_hash, created_at) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (org_id, email, role, password_hash, now)
            )
            row_id = cur.fetchone()[0]
        self.conn.commit()
        return {"id": row_id, "org_id": org_id, "email": email, "role": role,
                "password_hash": password_hash, "created_at": now}

    def get_user(self, org_id: int, email: str) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM users WHERE org_id=%s AND email=%s", (org_id, email)
            )
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def get_user_by_id(self, user_id: int) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE id=%s", (user_id,))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def list_users(self, org_id: int) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT id, email, role, created_at FROM users WHERE org_id=%s ORDER BY created_at",
                (org_id,)
            )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Multi-tenant: Org Projects
    # ------------------------------------------------------------------

    def create_org_project(self, org_id: int, name: str, slug: str, description: str = "") -> dict:
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO org_projects (org_id, name, slug, description, created_at) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (org_id, name, slug, description, now)
            )
            row_id = cur.fetchone()[0]
        self.conn.commit()
        return {"id": row_id, "org_id": org_id, "name": name, "slug": slug,
                "description": description, "created_at": now}

    def get_org_project(self, org_id: int, slug: str) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM org_projects WHERE org_id=%s AND slug=%s", (org_id, slug)
            )
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def get_org_project_by_id(self, project_id: int) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM org_projects WHERE id=%s", (project_id,))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def list_org_projects(self, org_id: int) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM org_projects WHERE org_id=%s ORDER BY created_at DESC", (org_id,)
            )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------

    def create_session(self, user_id: int, token: str, ttl_hours: int = 24) -> dict:
        now = datetime.now()
        expires = datetime.fromtimestamp(now.timestamp() + ttl_hours * 3600)
        now_str = now.isoformat()
        exp_str = expires.isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO user_sessions (user_id, token, created_at, expires_at) VALUES (%s, %s, %s, %s)",
                (user_id, token, now_str, exp_str)
            )
        self.conn.commit()
        return {"user_id": user_id, "token": token, "created_at": now_str, "expires_at": exp_str}

    def get_session(self, token: str) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM user_sessions WHERE token=%s AND expires_at > %s",
                (token, datetime.now().isoformat())
            )
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def delete_session(self, token: str):
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM user_sessions WHERE token=%s", (token,))
        self.conn.commit()

    def cleanup_expired_sessions(self):
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM user_sessions WHERE expires_at <= %s",
                        (datetime.now().isoformat(),))
        self.conn.commit()

    # ------------------------------------------------------------------
    # Spec cache
    # ------------------------------------------------------------------

    def cache_spec_parse(self, spec_path: str, mtime: float, result: dict):
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO spec_cache (spec_path, mtime, result_json, cached_at) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (spec_path, mtime) DO UPDATE SET result_json=%s, cached_at=%s",
                (spec_path, str(mtime), json.dumps(result), datetime.now().isoformat(),
                 json.dumps(result), datetime.now().isoformat())
            )
        self.conn.commit()

    def get_cached_spec_parse(self, spec_path: str, mtime: float) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT result_json FROM spec_cache WHERE spec_path=%s AND mtime=%s",
                (spec_path, str(mtime))
            )
            row = cur.fetchone()
            return json.loads(row[0]) if row else None

    # ------------------------------------------------------------------
    # API Keys
    # ------------------------------------------------------------------

    def create_api_key(self, key_hash: str, label: str, prefix: str) -> dict:
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO api_keys (key_hash, label, prefix, created_at) VALUES (%s, %s, %s, %s) RETURNING id",
                (key_hash, label, prefix, now)
            )
            row_id = cur.fetchone()[0]
        self.conn.commit()
        return {"id": row_id, "label": label, "prefix": prefix, "created_at": now, "revoked": 0}

    def get_api_key_by_hash(self, key_hash: str) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM api_keys WHERE key_hash=%s", (key_hash,))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def list_api_keys(self) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT id, label, prefix, created_at, last_used_at, revoked FROM api_keys ORDER BY created_at DESC"
            )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    def revoke_api_key(self, key_id: int) -> bool:
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE api_keys SET revoked=1 WHERE id=%s AND revoked=0", (key_id,)
            )
            affected = cur.rowcount
        self.conn.commit()
        return affected > 0

    def update_api_key_last_used(self, key_id: int):
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute("UPDATE api_keys SET last_used_at=%s WHERE id=%s", (now, key_id))
        self.conn.commit()

    # ── Encrypted provider secrets (SEC-PK) ────────────────────────────

    def set_provider_secret(self, provider: str, key_name: str,
                            ciphertext: str, org_id: int = 0) -> dict:
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO provider_secrets (org_id, provider, key_name, "
                "ciphertext, created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT(org_id, provider, key_name) DO UPDATE SET "
                "ciphertext=EXCLUDED.ciphertext, updated_at=EXCLUDED.updated_at "
                "RETURNING id, org_id, provider, key_name, created_at, updated_at, last_used_at",
                (org_id, provider, key_name, ciphertext, now, now),
            )
            row = cur.fetchone()
            record = self._row_to_dict(cur, row)
        self.conn.commit()
        return record

    def get_provider_secret_ciphertext(self, provider: str, key_name: str,
                                        org_id: int = 0,
                                        fallback: bool = True) -> Optional[str]:
        with self.conn.cursor() as cur:
            if fallback:
                # org's own key wins; fall back to the shared global (org_id=0)
                cur.execute(
                    "SELECT ciphertext FROM provider_secrets "
                    "WHERE provider=%s AND key_name=%s AND org_id IN (%s, 0) "
                    "ORDER BY CASE org_id WHEN %s THEN 0 ELSE 1 END LIMIT 1",
                    (provider, key_name, org_id, org_id),
                )
            else:
                cur.execute(
                    "SELECT ciphertext FROM provider_secrets "
                    "WHERE provider=%s AND key_name=%s AND org_id=%s",
                    (provider, key_name, org_id),
                )
            row = cur.fetchone()
            return row[0] if row else None

    def list_provider_secrets(self, org_id: int | None = None) -> list[dict]:
        with self.conn.cursor() as cur:
            if org_id is None:
                cur.execute(
                    "SELECT id, org_id, provider, key_name, created_at, updated_at, "
                    "last_used_at FROM provider_secrets ORDER BY org_id, provider, key_name"
                )
            else:
                cur.execute(
                    "SELECT id, org_id, provider, key_name, created_at, updated_at, "
                    "last_used_at FROM provider_secrets WHERE org_id=%s "
                    "ORDER BY provider, key_name",
                    (org_id,),
                )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    def delete_provider_secret(self, secret_id: int) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM provider_secrets WHERE id=%s", (secret_id,))
            affected = cur.rowcount
        self.conn.commit()
        return affected > 0

    def touch_provider_secret_used(self, provider: str, key_name: str,
                                   org_id: int = 0):
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE provider_secrets SET last_used_at=%s "
                "WHERE provider=%s AND key_name=%s AND org_id=%s",
                (now, provider, key_name, org_id),
            )
        self.conn.commit()

    def add_provider_secret_audit(self, actor: str, org_id: int,
                                  provider: str, key_name: str,
                                  action: str) -> dict:
        """Append one audit row (identifiers + action; never the secret)."""
        now = datetime.now().isoformat()  # noqa: DTZ005 — 与同文件其余时间戳一致
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO provider_secret_audit "
                "(actor, org_id, provider, key_name, action, changed_at) "
                "VALUES (%s, %s, %s, %s, %s, %s) "
                "RETURNING id, actor, org_id, provider, key_name, action, changed_at",
                (str(actor), int(org_id), str(provider), str(key_name),
                 str(action), now),
            )
            row = cur.fetchone()
            record = self._row_to_dict(cur, row)
        self.conn.commit()
        return record

    def list_provider_secret_audit(self, org_id: int | None = None) -> list[dict]:
        """Most recent audit rows (newest first), org-scoped or all.

        Never returns plaintext or ciphertext — the table stores none.
        """
        with self.conn.cursor() as cur:
            if org_id is None:
                cur.execute(
                    "SELECT id, actor, org_id, provider, key_name, action, changed_at "
                    "FROM provider_secret_audit ORDER BY changed_at DESC LIMIT 200"
                )
            else:
                cur.execute(
                    "SELECT id, actor, org_id, provider, key_name, action, changed_at "
                    "FROM provider_secret_audit WHERE org_id=%s "
                    "ORDER BY changed_at DESC LIMIT 200",
                    (int(org_id),),
                )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Pipelines
    # ------------------------------------------------------------------

    def save_pipeline(self, name: str, data: dict):
        with self.conn.cursor() as cur:
            cur.execute("""
                INSERT INTO pipelines (name, spec_path, status, created_at, updated_at, artifacts, steps, errors, org_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (name) DO UPDATE SET
                    spec_path=EXCLUDED.spec_path, status=EXCLUDED.status,
                    updated_at=EXCLUDED.updated_at, artifacts=EXCLUDED.artifacts,
                    steps=EXCLUDED.steps, errors=EXCLUDED.errors,
                    org_id=EXCLUDED.org_id
            """, (
                name, data.get("spec_path", ""), data.get("status", "created"),
                data.get("created_at", datetime.now().isoformat()),
                data.get("updated_at", datetime.now().isoformat()),
                json.dumps(data.get("artifacts", {})),
                json.dumps(data.get("steps", [])),
                json.dumps(data.get("errors", [])),
                data.get("org_id"),
            ))
        self.conn.commit()

    def get_pipeline(self, name: str) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM pipelines WHERE name=%s", (name,))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def list_pipelines(self) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT name,status,created_at,updated_at FROM pipelines ORDER BY created_at DESC"
            )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # CI Runs
    # ------------------------------------------------------------------

    def save_ci(self, data: dict):
        with self.conn.cursor() as cur:
            cur.execute("""
                INSERT INTO ci_runs (layer, commit_hash, status, started_at, completed_at, stages, coverage, errors, org_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (
                data.get("layer", 0), data.get("commit", ""),
                data.get("status", "running"),
                data.get("started_at", datetime.now().isoformat()),
                data.get("completed_at"),
                json.dumps(data.get("stages", [])),
                json.dumps(data.get("coverage")),
                json.dumps(data.get("errors", [])),
                data.get("org_id"),
            ))
        self.conn.commit()

    def list_ci(self, limit: int = 10) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM ci_runs ORDER BY started_at DESC LIMIT %s", (limit,)
            )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Reviews
    # ------------------------------------------------------------------

    def save_review(self, task_name: str, data: dict):
        with self.conn.cursor() as cur:
            cur.execute("""
                INSERT INTO reviews (task_name, decision, status, created_at, data, org_id)
                VALUES (%s,%s,%s,%s,%s,%s)
                ON CONFLICT (task_name) DO UPDATE SET
                    decision=EXCLUDED.decision, status=EXCLUDED.status,
                    data=EXCLUDED.data, org_id=EXCLUDED.org_id
            """, (
                task_name, data.get("decision"), data.get("status", "running"),
                data.get("created_at", datetime.now().isoformat()),
                json.dumps(data), data.get("org_id")
            ))
        self.conn.commit()

    def list_reviews(self, limit: int = 10) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT task_name,decision,status,created_at FROM reviews ORDER BY created_at DESC LIMIT %s",
                (limit,)
            )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Evidence
    # ------------------------------------------------------------------

    def log_evidence(self, name: str, type_: str, path: str, size: int = 0,
                     org_id: int | None = None):
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO evidence (name, type, path, size, created_at, org_id)"
                " VALUES (%s,%s,%s,%s,%s,%s)",
                (name, type_, path, size, now, org_id)
            )
        self.conn.commit()

    def list_evidence(self) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM evidence ORDER BY created_at DESC")
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Projects
    # ------------------------------------------------------------------

    def init_project(self, name: str, description: str = "", org_id: int | None = None):
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute("""
                INSERT INTO projects (name, description, created_at, updated_at, org_id)
                VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT (name) DO NOTHING
            """, (name, description, now, now, org_id))
        self.conn.commit()

    def get_project(self, name: str) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM projects WHERE name=%s", (name,))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    # ------------------------------------------------------------------
    # Usage & Subscription
    # ------------------------------------------------------------------

    def record_usage(self, org_id: int, project_id: int, resource: str, amount: int,
                     user_id: int | None = None, run_id: str | None = None,
                     user_email: str | None = None):
        from yuleosh.demo_cloud_sync import is_demo_org

        # Demo tenant is excluded from billing — drop its events at write time.
        if is_demo_org(self, org_id):
            return
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO usage_log (org_id, project_id, resource, amount, recorded_at,"
                " user_id, run_id, user_email) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (org_id, project_id, resource, amount, now, user_id, run_id, user_email)
            )
        self.conn.commit()

    def get_monthly_usage_by_user(self, org_id: int) -> list[dict]:
        from yuleosh.demo_cloud_sync import is_demo_org

        if is_demo_org(self, org_id):
            return []
        with self.conn.cursor() as cur:
            month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
            cur.execute(
                "SELECT user_id, user_email,"
                " SUM(CASE WHEN resource='llm_tokens' THEN amount ELSE 0 END) AS llm_tokens,"
                " SUM(CASE WHEN resource='pipeline_runs' THEN amount ELSE 0 END) AS pipeline_runs"
                " FROM usage_log"
                " WHERE org_id=%s AND recorded_at>=%s AND user_id IS NOT NULL"
                " GROUP BY user_id, user_email ORDER BY llm_tokens DESC",
                (org_id, month_start)
            )
            rows = cur.fetchall()
            return [{
                "user_id": r[0],
                "user_email": r[1] or "",
                "llm_tokens": r[2] or 0,
                "pipeline_runs": r[3] or 0,
            } for r in rows]

    def get_monthly_usage(self, org_id: int) -> dict:
        from yuleosh.demo_cloud_sync import is_demo_org

        if is_demo_org(self, org_id):
            return {"project_count": 0, "pipeline_runs": 0, "llm_tokens": 0, "storage_mb": 0}
        with self.conn.cursor() as cur:
            month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
            cur.execute(
                "SELECT resource, SUM(amount) FROM usage_log WHERE org_id=%s AND recorded_at>=%s GROUP BY resource",
                (org_id, month_start)
            )
            rows = cur.fetchall()
            usage = {"project_count": 0, "pipeline_runs": 0, "llm_tokens": 0, "storage_mb": 0}
            for resource, total in rows:
                usage[resource] = total
            cur.execute("SELECT COUNT(*) FROM org_projects WHERE org_id=%s", (org_id,))
            usage["project_count"] = cur.fetchone()[0]
        return usage

    def get_user_usage_summary(self, org_id: int, user_id) -> dict:
        """Single-user usage summary (mirrors the SQLite implementation).

        The demo tenant is excluded from billing → all-zero summary.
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
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM usage_log"
                " WHERE org_id=%s AND resource='pipeline_runs' AND CAST(user_id AS TEXT)=%s",
                (org_id, uid),
            )
            row = cur.fetchone()
            pipeline_runs = (row[0] if row else 0) or 0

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
            import logging

            logging.getLogger("yuleosh.store_pg").warning(
                "get_user_usage_summary llm log parse failed: %s", e
            )

        current_model = last_model
        if not current_model:
            getter = getattr(self, "get_org_llm_config", None)
            if callable(getter):
                try:
                    org_cfg = getter(org_id)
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

    def get_subscription(self, org_id: int) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM subscriptions WHERE org_id=%s", (org_id,))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def upsert_subscription(self, org_id: int, data: dict):
        existing = self.get_subscription(org_id)
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            if existing:
                # Use parameterized UPDATE with hardcoded column names (safe from injection)
                cur.execute("""
                    UPDATE subscriptions SET
                        stripe_subscription_id = %s,
                        stripe_customer_id = %s,
                        tier = COALESCE(%s, tier),
                        status = COALESCE(%s, status),
                        current_period_end = COALESCE(%s, current_period_end)
                    WHERE org_id = %s
                """, (
                    data.get("stripe_subscription_id", existing.get("stripe_subscription_id", "")),
                    data.get("stripe_customer_id", existing.get("stripe_customer_id", "")),
                    data.get("tier"),
                    data.get("status"),
                    data.get("current_period_end"),
                    org_id,
                ))
            else:
                cur.execute("""
                    INSERT INTO subscriptions (org_id, stripe_subscription_id, stripe_customer_id, tier, status, current_period_end, created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                """, (org_id, data.get("stripe_subscription_id", ""), data.get("stripe_customer_id", ""),
                      data.get("tier", "pro"), data.get("status", "active"),
                      data.get("current_period_end", ""), now))
        self.conn.commit()

    def update_org_tier(self, org_id: int, tier: str):
        with self.conn.cursor() as cur:
            cur.execute("UPDATE organizations SET tier=%s WHERE id=%s", (tier, org_id))
        self.conn.commit()

    def get_org_by_stripe_subscription(self, sub_id: str) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT org_id FROM subscriptions WHERE stripe_subscription_id=%s", (sub_id,)
            )
            row = cur.fetchone()
            if row:
                return self.get_organization_by_id(row[0])
        return None

    # ------------------------------------------------------------------
    # Usage Stats
    # ------------------------------------------------------------------

    def record_activity(self, project_name: str):
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE projects SET pipeline_run_count = COALESCE(pipeline_run_count, 0) + 1, last_active_at=%s WHERE name=%s",
                (now, project_name)
            )
        self.conn.commit()

    def get_total_users(self) -> int:
        with self.conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) as c FROM users")
            return cur.fetchone()[0]

    def get_total_projects(self) -> int:
        with self.conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM projects")
            legacy = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM org_projects")
            org = cur.fetchone()[0]
        return legacy + org

    def get_usage_stats(self, exclude_demo: bool = False) -> dict:
        """Return aggregated usage statistics.

        ``exclude_demo`` drops the demo tenant from every tenanted counter:
        organizations/users by slug/email, and pipelines/ci_runs/reviews/evidence
        by ``org_id``.  Rows written before the v13 migration (``org_id IS
        NULL``) and CLI writes (``org_id = 0``) count as non-demo.
        """
        demo_id = None
        if exclude_demo:
            from yuleosh.demo_cloud_sync import DEMO_ORG_SLUG

            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM organizations WHERE slug=%s", (DEMO_ORG_SLUG,)
                )
                row = cur.fetchone()
                demo_id = row[0] if row else None

        # Shared tenancy filter for the four org-scoped tables (table names are
        # literals, never user input).
        where, params = "", ()
        if demo_id is not None:
            where, params = " WHERE org_id IS NULL OR org_id <> %s", (demo_id,)

        with self.conn.cursor() as cur:
            def _count(table: str) -> int:
                cur.execute(f"SELECT COUNT(*) FROM {table}{where}", params)
                return cur.fetchone()[0]

            pipe = _count("pipelines")
            ci = _count("ci_runs")
            rv = _count("reviews")
            ev = _count("evidence")
            pj = _count("projects")

            if exclude_demo:
                from yuleosh.demo_cloud_sync import DEMO_EMAIL, DEMO_ORG_SLUG

                cur.execute(
                    "SELECT COUNT(*) FROM organizations WHERE slug <> %s",
                    (DEMO_ORG_SLUG,),
                )
                org = cur.fetchone()[0]
                cur.execute(
                    "SELECT COUNT(*) FROM users u"
                    " LEFT JOIN organizations o ON u.org_id = o.id"
                    " WHERE COALESCE(o.slug, '') <> %s AND u.email <> %s",
                    (DEMO_ORG_SLUG, DEMO_EMAIL),
                )
                user_count = cur.fetchone()[0]
            else:
                cur.execute("SELECT COUNT(*) FROM organizations")
                org = cur.fetchone()[0]
                user_count = self.get_total_users()

            cur.execute(
                f"SELECT status, COUNT(*) as c FROM pipelines{where} GROUP BY status",
                params,
            )
            pipe_statuses = {r[0]: r[1] for r in cur.fetchall()}
            cur.execute(
                f"SELECT layer, COUNT(*) as c FROM ci_runs{where} GROUP BY layer",
                params,
            )
            ci_layers = {str(r[0]): r[1] for r in cur.fetchall()}
        return {
            "total_pipelines": pipe, "total_ci_runs": ci,
            "total_reviews": rv, "total_evidence": ev,
            "total_projects": pj, "total_organizations": org,
            "total_users": user_count,
            "pipeline_statuses": pipe_statuses,
            "ci_by_layer": ci_layers,
        }

    # A4 (v3.8.0): Store interface methods — PG 同步实现（SHALL-A4.3）.

    def list_projects(self) -> list:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM projects ORDER BY created_at DESC")
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def update_project_spec_path(self, name: str, spec_path: str):
        with self.conn.cursor() as cur:
            cur.execute("UPDATE projects SET spec_path=%s WHERE name=%s",
                        (spec_path, name))
        self.conn.commit()

    def get_project_stats(self) -> dict:
        with self.conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM pipelines"); pipe = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM ci_runs"); ci = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM reviews"); rv = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM evidence"); ev = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM projects"); pj = cur.fetchone()[0]
            cur.execute("SELECT status, COUNT(*) as c FROM pipelines GROUP BY status")
            pipe_statuses = {r[0]: r[1] for r in cur.fetchall()}
        return {
            "projects": pj, "pipelines": pipe,
            "pipeline_statuses": pipe_statuses,
            "ci_runs": ci, "reviews": rv, "evidence_files": ev,
        }

    def count_ci_passed(self) -> int:
        try:
            with self.conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM ci_runs WHERE status='passed'")
                return cur.fetchone()[0]
        except Exception:
            return 0

    def get_pipeline_trend_rows(self, start_iso: str) -> list:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT created_at, status FROM pipelines "
                "WHERE created_at >= %s ORDER BY created_at", (start_iso,))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def get_ci_trend_rows(self, start_iso: str) -> list:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT started_at, status FROM ci_runs "
                "WHERE started_at >= %s ORDER BY started_at", (start_iso,))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def get_review_trend_rows(self, start_iso: str) -> list:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT created_at FROM reviews "
                "WHERE created_at >= %s ORDER BY created_at", (start_iso,))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Workspaces (多智能体协同空间, v12 / b1) — 与 SQLite Store 对齐
    # ------------------------------------------------------------------

    def ensure_workspace_for_project(self, project_id: str | int,
                                     name: str | None = None) -> dict:
        project_id = str(project_id)
        existing = self.get_workspace_by_project(project_id)
        if existing is not None:
            return existing
        now = datetime.now().isoformat()
        ws_name = name or f"项目 {project_id} 的协作空间"
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO workspaces (name, status, memory_bank_id, created_at, updated_at) "
                "VALUES (%s, 'idle', 'default', %s, %s) RETURNING id",
                (ws_name, now, now),
            )
            ws_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO workspace_projects (workspace_id, project_id, role, joined_at) "
                "VALUES (%s, %s, 'primary', %s) ON CONFLICT (project_id) DO NOTHING",
                (ws_id, project_id, now),
            )
            # v2: 新建 workspace 分配专属共享记忆 bank（ws:{id}）；bank 行由 manager 确保。
            cur.execute(
                "UPDATE workspaces SET memory_bank_id = %s WHERE id = %s",
                (f"ws:{ws_id}", ws_id),
            )
        self.conn.commit()
        self.set_active_project(ws_id, project_id)
        return self.get_workspace(ws_id)

    def get_workspace(self, workspace_id: int) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT id, name, status, active_project_id, memory_bank_id, "
                "created_at, updated_at FROM workspaces WHERE id = %s",
                (workspace_id,),
            )
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def get_workspace_by_project(self, project_id: str | int) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT w.id, w.name, w.status, w.active_project_id, w.memory_bank_id, "
                "w.created_at, w.updated_at "
                "FROM workspaces w JOIN workspace_projects wp ON w.id = wp.workspace_id "
                "WHERE wp.project_id = %s",
                (str(project_id),),
            )
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def list_workspace_projects(self, workspace_id: int) -> list[dict]:
        # 不 JOIN projects：桌面 project 是字符串 uuid、无 store projects 行，
        # 跨类型 JOIN 在 PG 会报错；project 名称由前端从工程列表补全（与 SQLite 对齐）。
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT workspace_id, project_id, role, joined_at "
                "FROM workspace_projects WHERE workspace_id = %s ORDER BY joined_at",
                (workspace_id,),
            )
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    def add_project_to_workspace(self, workspace_id: int, project_id: str | int,
                                 role: str = "member") -> None:
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO workspace_projects (workspace_id, project_id, role, joined_at) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (project_id) DO NOTHING",
                (workspace_id, str(project_id), role, now),
            )
        self.conn.commit()

    def remove_project_from_workspace(self, workspace_id: int,
                                      project_id: str | int) -> bool:
        with self.conn.cursor() as cur:
            cur.execute(
                "DELETE FROM workspace_projects WHERE workspace_id = %s AND project_id = %s",
                (workspace_id, str(project_id)),
            )
            removed = cur.rowcount == 1
        self.conn.commit()
        return removed

    def set_active_project(self, workspace_id: int, project_id: str | int) -> None:
        # None 表示 workspace 无活动项目，存 NULL（不要 str(None)='None'）。
        val = None if project_id is None else str(project_id)
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE workspaces SET active_project_id = %s, updated_at = %s WHERE id = %s",
                (val, now, workspace_id),
            )
        self.conn.commit()

    def set_workspace_status(self, workspace_id: int, status: str) -> None:
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE workspaces SET status = %s, updated_at = %s WHERE id = %s",
                (status, now, workspace_id),
            )
        self.conn.commit()

    # ── collab_messages（ADR-003 P1）─────────────────────────────────

    def add_collab_message(self, workspace_id: int, kind: str, text: str,
                           actor: str, role: str | None = None,
                           run_id: str | None = None, project_id: str | None = None,
                           status: str | None = None, artifact_ref: str | None = None,
                           evidence_id: str | None = None,
                           payload: str | None = None) -> dict:
        """追加一条协作消息；``seq`` 按 (workspace, run) 单调递增（与 SQLite 对齐）。"""
        now = datetime.now().isoformat()
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO collab_messages (workspace_id, project_id, run_id, seq, actor,"
                " role, kind, status, artifact_ref, evidence_id, text, created_at, payload)"
                " VALUES (%s, %s, %s, (SELECT COALESCE(MAX(seq), 0) + 1 FROM collab_messages"
                " WHERE workspace_id = %s AND run_id IS NOT DISTINCT FROM %s),"
                " %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (workspace_id, project_id, run_id, workspace_id, run_id, actor, role,
                 kind, status, artifact_ref, evidence_id, text, now, payload),
            )
            message_id = cur.fetchone()[0]
        self.conn.commit()
        return self.get_collab_message(message_id)

    def update_collab_message(self, message_id: int, status: str | None = None,
                              payload: str | None = None) -> Optional[dict]:
        """更新消息的 status / payload（P2 裁决用；权限在 manager 层校验）。"""
        sets, args = [], []
        if status is not None:
            sets.append("status = %s")
            args.append(status)
        if payload is not None:
            sets.append("payload = %s")
            args.append(payload)
        if not sets:
            return self.get_collab_message(message_id)
        args.append(int(message_id))
        with self.conn.cursor() as cur:
            cur.execute(
                f"UPDATE collab_messages SET {', '.join(sets)} WHERE id = %s", args
            )
        self.conn.commit()
        return self.get_collab_message(message_id)

    def get_collab_message(self, message_id: int) -> dict | None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM collab_messages WHERE id = %s", (int(message_id),))
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def list_collab_messages(self, workspace_id: int, run_id: str | None = None,
                             project_id: str | None = None, kind: str | None = None,
                             limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM collab_messages WHERE workspace_id = %s"
        args: list = [workspace_id]
        if run_id is not None:
            sql += " AND run_id IS NOT DISTINCT FROM %s"
            args.append(run_id)
        if project_id is not None:
            sql += " AND project_id = %s"
            args.append(str(project_id))
        if kind is not None:
            sql += " AND kind = %s"
            args.append(kind)
        sql += " ORDER BY seq ASC, id ASC LIMIT %s"
        args.append(int(limit))
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return [self._row_to_dict(cur, r) for r in cur.fetchall()]

    def get_latest_pipeline_run_for_project(self, project_id: str | int) -> Optional[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT run_id, pipeline_name, op, mode, selected_steps, status, "
                "started_at, finished_at, snapshot, project_id "
                "FROM pipeline_runs WHERE project_id = %s "
                "ORDER BY started_at DESC LIMIT 1",
                (str(project_id),),
            )
            row = cur.fetchone()
            return self._row_to_dict(cur, row) if row else None

    def get_migration_version(self) -> int:
        with self.conn.cursor() as cur:
            cur.execute("SELECT value FROM _meta WHERE key='migration_version'")
            row = cur.fetchone()
            return int(row[0]) if row else 0

    def is_wizard_completed(self) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("SELECT value FROM _meta WHERE key='wizard_completed'")
            row = cur.fetchone()
            return row is not None and row[0] == "1"

    def complete_wizard(self, org_id: int = 0):
        """Mark the first-run wizard as completed.

        Args:
            org_id: Organization ID for audit trail (default 0).
        """
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO _meta (key, value) VALUES ('wizard_completed', '1') "
                "ON CONFLICT (key) DO UPDATE SET value='1'"
            )
        self.conn.commit()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _row_to_dict(self, cursor, row) -> dict:
        """Convert a psycopg2 row to a dict using cursor description."""
        return {desc[0]: row[i] for i, desc in enumerate(cursor.description)}
