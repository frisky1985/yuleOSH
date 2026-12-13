
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Workspace 地基层测试：迁移 v12 + 双后端一致性 + workspace 表/方法。

对应验收点 A1 / A2 / A3 / A4 / A5。
"""
import pytest

from yuleosh.store import Store
from yuleosh.store_interface import AbstractStore


WORKSPACE_METHODS = [
    "ensure_workspace_for_project",
    "get_workspace",
    "get_workspace_by_project",
    "list_workspace_projects",
    "add_project_to_workspace",
    "remove_project_from_workspace",
    "set_active_project",
    "set_workspace_status",
    "get_latest_pipeline_run_for_project",
    # ADR-003 P1：协作问答审计表
    "add_collab_message",
    "get_collab_message",
    "list_collab_messages",
]


@pytest.fixture()
def store(tmp_path):
    """Isolated SQLite store per test."""
    Store.reset()
    s = Store(str(tmp_path / "workspace.db"))
    yield s
    s.close()
    Store.reset()


def _table_cols(store, table):
    rows = store.conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [r["name"] for r in rows]


def _table_exists(store, table):
    row = store.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


# ── A1: 迁移 v12 ──────────────────────────────────────────────────────

def test_migration_version_is_16(store):
    assert store.get_migration_version() == 16


def test_pipeline_runs_has_project_id_column(store):
    assert "project_id" in _table_cols(store, "pipeline_runs")


def test_migration_v12_is_idempotent(store):
    # Re-running migrate must not raise (ALTER ADD COLUMN guarded).
    store._migrate()
    store._migrate()
    assert store.get_migration_version() == 16
    assert "project_id" in _table_cols(store, "pipeline_runs")


# ── A2: 新表 + UNIQUE 约束 ────────────────────────────────────────────

def test_workspace_tables_exist(store):
    assert _table_exists(store, "workspaces")
    assert _table_exists(store, "workspace_projects")


def test_workspace_project_columns(store):
    cols = _table_cols(store, "workspace_projects")
    for c in ("workspace_id", "project_id", "role", "joined_at"):
        assert c in cols, c


def test_workspace_projects_project_id_is_unique(store):
    import sqlite3
    store.conn.execute(
        "INSERT INTO workspaces (id, name) VALUES (1, 'w1')"
    )
    store.conn.execute(
        "INSERT INTO workspace_projects (workspace_id, project_id, role) VALUES (1, 7, 'primary')"
    )
    store.conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        store.conn.execute(
            "INSERT INTO workspace_projects (workspace_id, project_id, role) VALUES (1, 7, 'member')"
        )
        store.conn.commit()


# ── A3: AbstractStore 声明 + 双后端方法存在 ────────────────────────────

def test_abstract_store_declares_workspace_methods():
    for m in WORKSPACE_METHODS:
        assert hasattr(AbstractStore, m), f"AbstractStore missing {m}"


def test_sqlite_store_has_workspace_methods(store):
    for m in WORKSPACE_METHODS:
        assert hasattr(store, m), f"SQLite Store missing {m}"
        assert callable(getattr(store, m))


def test_postgres_store_class_has_workspace_methods():
    """PG 后端无需实例化（无 DSN）：断言类是具体类（实现了全部抽象方法），
    防单后端遗漏 —— 仅 hasattr 不够，因为抽象方法会被继承。"""
    import inspect
    from yuleosh.store_pg import PostgresStore
    assert not inspect.isabstract(PostgresStore), (
        "PostgresStore 仍是抽象类 —— 缺少 workspace 方法实现"
    )
    for m in WORKSPACE_METHODS:
        assert hasattr(PostgresStore, m), f"PostgresStore missing {m}"
        assert callable(getattr(PostgresStore, m))


def test_sqlite_store_is_concrete(store):
    import inspect
    assert not inspect.isabstract(type(store))


def test_store_pg_imports_cleanly():
    import importlib
    import yuleosh.store_pg as mod
    importlib.reload(mod)  # 重新导入不报错
    assert hasattr(mod, "PostgresStore")


# ── A4: ensure_workspace_for_project 幂等 ─────────────────────────────

def test_ensure_workspace_creates_and_is_idempotent(store):
    w1 = store.ensure_workspace_for_project(42)
    assert w1["id"] is not None
    assert w1["name"]

    # 中间表一条 role=primary
    rows = store.list_workspace_projects(w1["id"])
    assert len(rows) == 1
    assert rows[0]["project_id"] == str(42)
    assert rows[0]["role"] == "primary"

    # active_project_id 已设
    w1b = store.get_workspace(w1["id"])
    assert w1b["active_project_id"] == str(42)

    # 再调一次：幂等，返回同一个 workspace，不新建
    w2 = store.ensure_workspace_for_project(42)
    assert w2["id"] == w1["id"]
    assert len(store.list_workspace_projects(w1["id"])) == 1


def test_get_workspace_by_project(store):
    store.ensure_workspace_for_project(99)
    ws = store.get_workspace_by_project(99)
    assert ws is not None
    assert ws["active_project_id"] == str(99)
    assert store.get_workspace_by_project(123456) is None


def test_add_project_to_workspace_and_set_active(store):
    w = store.ensure_workspace_for_project(1)
    store.add_project_to_workspace(w["id"], 2, role="member")
    projects = store.list_workspace_projects(w["id"])
    pids = sorted(p["project_id"] for p in projects)
    assert pids == [str(1), str(2)]
    member = [p for p in projects if p["project_id"] == str(2)][0]
    assert member["role"] == "member"

    store.set_active_project(w["id"], 2)
    assert store.get_workspace(w["id"])["active_project_id"] == str(2)


def test_set_workspace_status(store):
    w = store.ensure_workspace_for_project(1)
    store.set_workspace_status(w["id"], "running")
    assert store.get_workspace(w["id"])["status"] == "running"


# ── A5: project_id IS NULL 的 run 不被纳入 ────────────────────────────

def _insert_run(store, run_id, project_id, started_at):
    store.conn.execute(
        "INSERT INTO pipeline_runs (run_id, pipeline_name, op, status, started_at, project_id) "
        "VALUES (?,?,?,?,?,?)",
        (run_id, "p", "run", "running", started_at, project_id),
    )
    store.conn.commit()


def test_latest_run_for_project_excludes_null_and_others(store):
    _insert_run(store, "r-null", None, "2026-01-01T00:00:00")
    _insert_run(store, "r-7a", 7, "2026-01-01T00:00:00")
    _insert_run(store, "r-7b", 7, "2026-01-02T00:00:00")
    _insert_run(store, "r-8", 8, "2026-01-03T00:00:00")

    got = store.get_latest_pipeline_run_for_project(7)
    assert got is not None
    assert got["run_id"] == "r-7b"
    assert got["project_id"] == str(7)

    # 无 run 的 project → None
    assert store.get_latest_pipeline_run_for_project(999) is None


# ── Task 6: record/finish_pipeline_run 写入 project_id（默认可空） ────────

def test_record_pipeline_run_tags_project_id(store):
    store.record_pipeline_run(
        "r-tag", "p", "run", None, None, "running", "2026-01-01T00:00:00",
        project_id=5,
    )
    got = store.get_latest_pipeline_run_for_project(5)
    assert got is not None
    assert got["run_id"] == "r-tag"
    assert got["project_id"] == str(5)


def test_record_pipeline_run_default_project_id_is_none(store):
    store.record_pipeline_run(
        "r-null", "p", "run", None, None, "running", "2026-01-01T00:00:00",
    )
    # 默认 None：不被任何 project 纳入
    assert store.get_latest_pipeline_run_for_project(5) is None


def test_finish_pipeline_run_preserves_project_id(store):
    store.record_pipeline_run(
        "r-fin", "p", "run", None, None, "running", "2026-01-01T00:00:00",
        project_id=5,
    )
    store.finish_pipeline_run("r-fin", "completed", "2026-01-01T01:00:00",
                              snapshot='{"steps":[]}')
    got = store.get_latest_pipeline_run_for_project(5)
    assert got is not None
    assert got["status"] == "completed"
    assert got["project_id"] == str(5)


# ── v2: remove_project_from_workspace + 专属 memory_bank_id ───────────

def test_remove_project_from_workspace_returns_true_when_member(store):
    ws = store.ensure_workspace_for_project("p1")
    store.add_project_to_workspace(ws["id"], "p2", role="member")
    assert store.remove_project_from_workspace(ws["id"], "p2") is True
    assert [p["project_id"] for p in store.list_workspace_projects(ws["id"])] == ["p1"]


def test_remove_project_from_workspace_returns_false_when_not_member(store):
    ws = store.ensure_workspace_for_project("p1")
    assert store.remove_project_from_workspace(ws["id"], "nope") is False


def test_ensure_workspace_sets_dedicated_memory_bank_id(store):
    ws = store.ensure_workspace_for_project("p1")
    assert ws["memory_bank_id"] == f"ws:{ws['id']}"
