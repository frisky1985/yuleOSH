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


