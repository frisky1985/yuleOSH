# @tests src/yuleosh/demo_cloud_sync.py
"""Unit tests for demo-tenant seeding and legacy migration helpers."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from yuleosh import demo_cloud_sync as dcs
from yuleosh.demo_cloud_sync import migrate_legacy, resolve_demo_org_id, seed


def _fixture(root: Path, project_id: str) -> Path:
    project = root / project_id
    project.mkdir(parents=True)
    (project / "project.json").write_text(
        json.dumps({"id": project_id, "name": project_id}), encoding="utf-8"
    )
    (project / "files").mkdir()
    (project / "files" / "a.txt").write_text("x", encoding="utf-8")
    return project


class TestSeed:
    def test_materialises_under_org_and_sets_org_id(self, tmp_path):
        fixtures = tmp_path / "fixtures"
        _fixture(fixtures, "p1")
        home = tmp_path / "home"

        results = seed(fixtures, home, "42")

        assert results[0]["status"] == "seeded"
        dest = home / "cloud-sync" / "42" / "p1"
        meta = json.loads((dest / "project.json").read_text(encoding="utf-8"))
        assert meta["org_id"] == "42"
        assert (dest / "files" / "a.txt").is_file()

    def test_idempotent_then_reset(self, tmp_path):
        fixtures = tmp_path / "fixtures"
        _fixture(fixtures, "p1")
        home = tmp_path / "home"

        seed(fixtures, home, "42")
        assert seed(fixtures, home, "42")[0]["status"] == "exists"
        assert seed(fixtures, home, "42", reset=True)[0]["status"] == "reset"

    def test_dry_run_writes_nothing(self, tmp_path):
        fixtures = tmp_path / "fixtures"
        _fixture(fixtures, "p1")
        home = tmp_path / "home"

        results = seed(fixtures, home, "42", apply=False)

        assert results[0]["status"] == "would-seed"
        assert not (home / "cloud-sync").exists()

    def test_invalid_org_rejected(self, tmp_path):
        with pytest.raises(ValueError):
            seed(tmp_path, tmp_path, "../evil")


class TestMigrateLegacy:
    def test_moves_flat_into_org(self, tmp_path):
        _fixture(tmp_path / "cloud-sync", "p1")

        results = migrate_legacy(tmp_path, "7")

        assert results[0]["status"] == "moved"
        assert (tmp_path / "cloud-sync" / "7" / "p1").is_dir()
        assert not (tmp_path / "cloud-sync" / "p1").exists()

    def test_conflict_skipped(self, tmp_path):
        _fixture(tmp_path / "cloud-sync", "p1")
        _fixture(tmp_path / "cloud-sync" / "7", "p1")

        assert migrate_legacy(tmp_path, "7")[0]["status"] == "conflict"


class TestResolveDemoOrg:
    def test_prefers_demo_user_org(self, tmp_path, monkeypatch):
        store = MagicMock()
        store.get_user_by_email.return_value = {"org_id": 99}
        monkeypatch.setattr(dcs, "_store_for", lambda home: store)

        assert resolve_demo_org_id(tmp_path) == "99"

    def test_falls_back_to_slug(self, tmp_path, monkeypatch):
        store = MagicMock()
        store.get_user_by_email.return_value = None
        store.get_organization.return_value = {"id": 5}
        monkeypatch.setattr(dcs, "_store_for", lambda home: store)

        assert resolve_demo_org_id(tmp_path) == "5"
        store.create_organization.assert_not_called()

    def test_creates_org_when_missing(self, tmp_path, monkeypatch):
        store = MagicMock()
        store.get_user_by_email.return_value = None
        store.get_organization.return_value = None
        store.create_organization.return_value = {"id": 6}
        monkeypatch.setattr(dcs, "_store_for", lambda home: store)

        assert resolve_demo_org_id(tmp_path) == "6"
        store.create_organization.assert_called_once()


class TestDemoExclusion:
    def test_matches_by_demo_user_org(self):
        store = MagicMock()
        store.get_user_by_email.return_value = {"org_id": 32}
        store.get_organization.return_value = {"id": 32}

        assert dcs.is_demo_org(store, "32") is True
        assert dcs.is_demo_org(store, 32) is True
        assert dcs.is_demo_org(store, "1") is False

    def test_matches_by_slug_when_user_missing(self):
        store = MagicMock()
        store.get_user_by_email.return_value = None
        store.get_organization.return_value = {"id": 7}

        assert dcs.is_demo_org(store, "7") is True

    def test_matches_by_slug_without_user_lookup(self):
        # PostgresStore has no get_user_by_email — slug fallback must work.
        store = MagicMock(spec=["get_organization"])
        store.get_organization.return_value = {"id": 8}

        assert dcs.is_demo_org(store, "8") is True
        assert dcs.is_demo_org(store, "9") is False


class TestWriteLayerExclusion:
    """The demo tenant must be dropped at the usage-log write layer.

    Read-side zeroing hides demo usage from the billing page, but raw
    ``usage_log`` query / export / analytics would still count it.  These
    tests assert the rows are never written at all.
    """

    @pytest.fixture
    def store(self, tmp_path):
        from yuleosh.store import Store

        Store.reset()
        s = Store(str(tmp_path / "test.db"))
        yield s
        s.close()
        Store.reset()

    @staticmethod
    def _usage_rows(store, org_id):
        return store.conn.execute(
            "SELECT COUNT(*) FROM usage_log WHERE org_id=?", (org_id,)
        ).fetchone()[0]

    def test_demo_record_usage_is_dropped(self, store):
        demo = store.create_organization("yuleosh Demo", "demo")

        store.record_usage(demo["id"], 1, "pipeline_runs", 1)

        assert self._usage_rows(store, demo["id"]) == 0

    def test_demo_record_pipeline_run_writes_nothing(self, store):
        from yuleosh.usage.metering import record_pipeline_run

        demo = store.create_organization("yuleosh Demo", "demo")

        record_pipeline_run(store, demo["id"], 0, llm_tokens=500)

        assert self._usage_rows(store, demo["id"]) == 0

    def test_non_demo_record_usage_still_persisted(self, store):
        acme = store.create_organization("Acme", "acme")

        store.record_usage(acme["id"], 1, "pipeline_runs", 3)

        assert self._usage_rows(store, acme["id"]) == 1
        assert store.get_monthly_usage(acme["id"])["pipeline_runs"] == 3


class TestBillingReadPaths:
    """P1/P2: demo tenant excluded from stats / trial / per-user usage."""

    @pytest.fixture
    def store(self, tmp_path):
        from yuleosh.store import Store

        Store.reset()
        s = Store(str(tmp_path / "test.db"))
        yield s
        s.close()
        Store.reset()

    @staticmethod
    def _add_user(store, org_id, email):
        store.conn.execute(
            "INSERT INTO users (org_id, email, role, created_at) VALUES (?,?,?,?)",
            (org_id, email, "admin", "2026-01-01T00:00:00"),
        )
        store.conn.commit()

    def test_usage_stats_excludes_demo(self, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        acme = store.create_organization("Acme", "acme")
        self._add_user(store, demo["id"], "demo@yuleosh.com")
        self._add_user(store, acme["id"], "dev@acme.com")

        full = store.get_usage_stats()
        filtered = store.get_usage_stats(exclude_demo=True)

        assert full["total_organizations"] == 2
        assert full["total_users"] == 2
        assert filtered["total_organizations"] == 1
        assert filtered["total_users"] == 1

    def test_usage_stats_excludes_demo_projects(self, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        acme = store.create_organization("Acme", "acme")

        # demo 项目：init_project 落 org_id（与 create_org_project 双写同 name）
        store.init_project("demo-proj", "d", demo["id"])
        store.create_org_project(demo["id"], "demo-proj", "demo-proj", "d")
        # 真实租户项目
        store.init_project("acme-proj", "d", acme["id"])
        store.create_org_project(acme["id"], "acme-proj", "acme-proj", "d")
        # 历史/CLI 项目（无 org 归属）—— 始终计入平台口径
        store.init_project("legacy-proj", "d")

        full = store.get_usage_stats()
        filtered = store.get_usage_stats(exclude_demo=True)

        assert full["total_projects"] == 3
        assert filtered["total_projects"] == 2  # demo-proj 被排除

    def test_trial_status_not_in_trial_for_demo(self, store):
        from yuleosh.usage.metering import get_trial_status

        demo = store.create_organization("yuleosh Demo", "demo")

        assert get_trial_status(store, demo["id"]) == {"in_trial": False, "days_left": 0}

    def test_user_usage_summary_zero_for_demo(self, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        self._add_user(store, demo["id"], "demo@yuleosh.com")
        # Insert a raw row to prove the READ-side guard (write layer drops it).
        store.conn.execute(
            "INSERT INTO usage_log (org_id, project_id, resource, amount,"
            " recorded_at, user_id) VALUES (?,?,?,?,?,?)",
            (demo["id"], 1, "pipeline_runs", 5, "2026-01-01T00:00:00", 1),
        )
        store.conn.commit()

        summary = store.get_user_usage_summary(demo["id"], 1)

        assert summary["pipeline_runs"] == 0
        assert summary["llm_calls"] == 0
        assert summary["cost"] == 0.0

    def test_legacy_billing_manager_rejects_demo(self, tmp_path):
        from yuleosh.billing.metering import BillingManager

        billing = BillingManager(data_root=str(tmp_path))
        result = billing.create_checkout_session("demo", "pro")

        assert "error" in result
        assert "not billable" in result["error"]


class TestTenancyMigration:
    """v13: pipelines/ci_runs/reviews/evidence 的 org_id 与 demo 过滤。

    这四张表原先没有租户归属，``get_usage_stats`` 只能做平台级统计。迁移后
    写入方带上 ``org_id``，读侧据此排除演示租户；迁移前的历史行（NULL）与
    CLI 写入（0）保持"非 demo"。
    """

    @pytest.fixture
    def store(self, tmp_path):
        from yuleosh.store import Store

        Store.reset()
        s = Store(str(tmp_path / "test.db"))
        yield s
        s.close()
        Store.reset()

    @staticmethod
    def _columns(store, table):
        return {r["name"] for r in store.conn.execute(f"PRAGMA table_info({table})")}

    def test_org_id_column_added_to_all_four_tables(self, store):
        for table in ("pipelines", "ci_runs", "reviews", "evidence"):
            assert "org_id" in self._columns(store, table)

    def test_demo_pipeline_excluded_from_stats(self, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        acme = store.create_organization("Acme", "acme")

        store.save_pipeline("demo-run", {"status": "completed", "org_id": demo["id"]})
        store.save_pipeline("acme-run", {"status": "completed", "org_id": acme["id"]})

        filtered = store.get_usage_stats(exclude_demo=True)
        assert filtered["total_pipelines"] == 1
        # 分组统计也必须同步过滤，否则明细会泄漏 demo 数据
        assert sum(filtered["pipeline_statuses"].values()) == 1

        assert store.get_usage_stats()["total_pipelines"] == 2

    def test_legacy_rows_without_org_id_count_as_non_demo(self, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        store.save_pipeline("legacy-run", {"status": "created"})  # org_id -> NULL
        store.save_pipeline("demo-run", {"status": "created", "org_id": demo["id"]})

        filtered = store.get_usage_stats(exclude_demo=True)

        assert filtered["total_pipelines"] == 1

    def test_ci_review_evidence_org_id_applied(self, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        store.save_ci({"layer": 1, "org_id": demo["id"]})
        store.save_review("task-demo", {"status": "done", "org_id": demo["id"]})
        store.log_evidence("e-demo", "log", "/tmp/e-demo", 10, org_id=demo["id"])

        stats = store.get_usage_stats(exclude_demo=True)

        assert stats["total_ci_runs"] == 0
        assert stats["total_reviews"] == 0
        assert stats["total_evidence"] == 0
        # 默认口径仍能看到这些行
        full = store.get_usage_stats()
        assert (full["total_ci_runs"], full["total_reviews"], full["total_evidence"]) == (1, 1, 1)

    def test_migration_is_idempotent_on_reopen(self, tmp_path):
        from yuleosh.store import Store

        path = str(tmp_path / "test.db")
        Store.reset()
        s = Store(path)
        demo = s.create_organization("yuleosh Demo", "demo")
        s.save_pipeline("demo-run", {"status": "completed", "org_id": demo["id"]})
        s.close()
        Store.reset()

        # 重新打开会再次执行 _migrate（含 v13），必须幂等且不丢数据
        Store.reset()
        s2 = Store(path)
        try:
            assert "org_id" in self._columns(s2, "pipelines")
            assert s2.get_usage_stats(exclude_demo=True)["total_pipelines"] == 0
            assert s2.get_usage_stats()["total_pipelines"] == 1
        finally:
            s2.close()
            Store.reset()


class TestTenancyBackfill:
    """v14: 历史 pipelines 行按 cloud-sync 路径回填 org_id。

    只回填能由路径/元数据确定租户的行；无法确定（CLI/桌面本地项目）保持
    NULL，继续计入平台口径。
    """

    @pytest.fixture
    def store(self, tmp_path):
        from yuleosh.store import Store

        Store.reset()
        s = Store(str(tmp_path / "test.db"))
        yield s
        s.close()
        Store.reset()

    @staticmethod
    def _org_id(store, name):
        row = store.conn.execute(
            "SELECT org_id FROM pipelines WHERE name=?", (name,)
        ).fetchone()
        return row["org_id"]

    @staticmethod
    def _seed_spec(tmp_path, *parts) -> str:
        spec = tmp_path.joinpath(*parts, "spec.md")
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text("x", encoding="utf-8")
        return str(spec)

    def test_nested_layout_attributed_and_excluded(self, tmp_path, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        spec = self._seed_spec(tmp_path, "cloud-sync", str(demo["id"]), "p1")
        store.save_pipeline("demo-run", {"status": "completed", "spec_path": spec})

        store._run_migration_v14()

        assert self._org_id(store, "demo-run") == demo["id"]
        assert store.get_usage_stats(exclude_demo=True)["total_pipelines"] == 0

    def test_legacy_flat_layout_uses_project_json(self, tmp_path, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        spec = self._seed_spec(tmp_path, "cloud-sync", "p1")
        (tmp_path / "cloud-sync" / "p1" / "project.json").write_text(
            json.dumps({"id": "p1", "org_id": str(demo["id"])}), encoding="utf-8"
        )
        store.save_pipeline("legacy-demo", {"status": "completed", "spec_path": spec})

        store._run_migration_v14()

        assert self._org_id(store, "legacy-demo") == demo["id"]

    def test_flat_numeric_id_is_not_treated_as_org(self, tmp_path, store):
        # cloud-sync/7/spec.md —— 7 也可能是 project id，不能当 org id 猜
        spec = self._seed_spec(tmp_path, "cloud-sync", "7")
        (tmp_path / "cloud-sync" / "7" / "project.json").write_text(
            json.dumps({"id": "7"}), encoding="utf-8"
        )
        store.save_pipeline("ambiguous", {"status": "completed", "spec_path": spec})

        store._run_migration_v14()

        assert self._org_id(store, "ambiguous") is None

    def test_local_project_path_stays_unattributed(self, tmp_path, store):
        spec = self._seed_spec(tmp_path, "work", "local-proj")
        store.save_pipeline("local-run", {"status": "completed", "spec_path": spec})

        store._run_migration_v14()

        assert self._org_id(store, "local-run") is None
        assert store.get_usage_stats(exclude_demo=True)["total_pipelines"] == 1

    def test_backfill_is_idempotent(self, tmp_path, store):
        demo = store.create_organization("yuleosh Demo", "demo")
        spec = self._seed_spec(tmp_path, "cloud-sync", str(demo["id"]), "p1")
        store.save_pipeline("demo-run", {"status": "completed", "spec_path": spec})

        store._run_migration_v14()
        store._run_migration_v14()

        assert self._org_id(store, "demo-run") == demo["id"]


