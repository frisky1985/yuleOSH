# @tests src/yuleosh/api/desktop_sync.py
"""Tenant isolation for desktop → cloud project sync.

A logged-in user must only ever list/read/write/delete projects inside their
own org.  These tests pin that contract with two orgs.
"""

import os
from unittest.mock import patch

from yuleosh.api.desktop_sync import handle_desktop_sync

_ALICE = {"user_id": 1, "org_id": 10, "email": "alice@example.com", "role": "admin"}
_BOB = {"user_id": 2, "org_id": 20, "email": "bob@example.com", "role": "admin"}


def _sync(user, project_id, content="int main(void){return 0;}\n"):
    return handle_desktop_sync(
        "POST",
        "",
        {
            "project_id": project_id,
            "project": {"name": project_id},
            "artifacts": {},
            "mode": "full",
            "files": [{"path": "src/main.c", "content": content}],
            "synced_at": "2026-01-01T00:00:00",
        },
        {},
        current_user=user,
    )


class TestDesktopSyncIsolation:
    def test_storage_is_org_scoped(self, tmp_path):
        with patch.dict(os.environ, {"OSH_HOME": str(tmp_path)}):
            _, code = _sync(_ALICE, "p1")
        assert code == 201
        path = tmp_path / "cloud-sync" / "10" / "p1" / "files" / "src" / "main.c"
        assert path.is_file()

    def test_other_org_cannot_list_or_read(self, tmp_path):
        with patch.dict(os.environ, {"OSH_HOME": str(tmp_path)}):
            _sync(_ALICE, "p1")
            listed, code = handle_desktop_sync("GET", "", None, {}, current_user=_BOB)
            assert code == 200
            assert listed["projects"] == []

            _, code = handle_desktop_sync("GET", "p1", None, {}, current_user=_BOB)
            assert code == 404

            _, code = handle_desktop_sync(
                "GET", "p1/files/src/main.c", None, {}, current_user=_BOB
            )
            assert code == 404

    def test_other_org_cannot_delete(self, tmp_path):
        with patch.dict(os.environ, {"OSH_HOME": str(tmp_path)}):
            _sync(_ALICE, "p1")
            _, code = handle_desktop_sync("DELETE", "p1", None, {}, current_user=_BOB)
            assert code == 404
            path = tmp_path / "cloud-sync" / "10" / "p1" / "files" / "src" / "main.c"
            assert path.is_file()

    def test_same_id_in_two_orgs_does_not_clobber(self, tmp_path):
        with patch.dict(os.environ, {"OSH_HOME": str(tmp_path)}):
            _sync(_ALICE, "p1", content="/* alice */\n")
            _sync(_BOB, "p1", content="/* bob */\n")
            alice = tmp_path / "cloud-sync" / "10" / "p1" / "files" / "src" / "main.c"
            bob = tmp_path / "cloud-sync" / "20" / "p1" / "files" / "src" / "main.c"
            assert "alice" in alice.read_text(encoding="utf-8")
            assert "bob" in bob.read_text(encoding="utf-8")

    def test_owner_still_sees_project(self, tmp_path):
        with patch.dict(os.environ, {"OSH_HOME": str(tmp_path)}):
            _sync(_ALICE, "p1")
            listed, code = handle_desktop_sync("GET", "", None, {}, current_user=_ALICE)
        assert code == 200
        assert [p["id"] for p in listed["projects"]] == ["p1"]
        assert listed["projects"][0]["org_id"] == "10"

    def test_missing_org_fails_closed(self, tmp_path):
        with patch.dict(os.environ, {"OSH_HOME": str(tmp_path)}):
            res, code = handle_desktop_sync(
                "GET", "", None, {}, current_user={"user_id": 9}
            )
        assert code == 401
        assert "org_id" in res["error"]
