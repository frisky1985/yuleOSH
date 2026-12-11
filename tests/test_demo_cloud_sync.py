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
