"""Server-side work-product API: same dispatcher, different project root."""

from __future__ import annotations

import pytest


def _user(org_id=7, role="admin", user_id="u-admin", email="admin@example.com"):
    return {"user_id": user_id, "org_id": org_id, "email": email, "role": role}


@pytest.fixture
def server_env(tmp_path, monkeypatch):
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    from yuleosh.store import Store

    store = Store()
    store.init_project("proj-a", org_id=7)
    store.init_project("proj-b", org_id=8)
    store.init_project("proj-legacy")
    return tmp_path


def _call(method: str, tail: str, body: dict | None = None, *,
          user: dict | None = None, project: str = "proj-a"):
    from yuleosh.api.evidence import handle_evidence

    path = f"workproducts/{project}"
    if tail:
        path += f"/{tail}"
    return handle_evidence(method, path, body or {}, {}, current_user=user or _user())


def _create(title="REQ-S1", content="服务端证据正文"):
    response, status = _call("POST", "", {
        "object_type": "Requirement", "title": title, "content": content,
    })
    assert status == 201, response
    return response["workproduct"]


def test_create_list_update_and_events_via_server_route(server_env):
    created = _create()
    assert created["revision"] == 1
    stored = server_env / "projects" / "proj-a" / ".osh" / "workproducts"
    assert (stored / "objects" / created["id"] / "revisions" / "1.json").is_file()

    listed, status = _call("GET", "")
    assert status == 200
    assert [item["id"] for item in listed["workproducts"]] == [created["id"]]
    assert listed["total"] == 1

    fetched, status = _call("GET", created["id"])
    assert status == 200
    assert fetched["workproduct"]["title"] == "REQ-S1"

    updated, status = _call("PATCH", created["id"], {
        "expected_revision": 1, "title": "REQ-S2", "content": "更新后的正文",
    })
    assert status == 200
    assert updated["workproduct"]["revision"] == 2

    stale, status = _call("PATCH", created["id"], {
        "expected_revision": 1, "title": "REQ-S3", "content": "并发冲突",
    })
    assert status == 409

    events, status = _call("GET", f"{created['id']}/events")
    assert status == 200
    assert [event["event_type"] for event in events["events"]] == ["created", "content-updated"]

    # A second request sees the same authoritative state.
    again, _ = _call("GET", created["id"])
    assert again["workproduct"]["revision"] == 2


def test_projects_are_resolved_under_the_server_root(server_env):
    first = _create("REQ-A")
    other, status = _call("GET", "", project="proj-b")
    assert status == 200
    assert other["workproducts"] == []
    assert (server_env / "projects" / "proj-a" / ".osh" / "workproducts").is_dir()
    assert first["id"]


def test_missing_or_invalid_project_is_rejected(server_env):
    response, status = _call("GET", "", project="no-such-project")
    assert status == 404
    assert response["ok"] is False

    response, status = _call("GET", "", project="../etc")
    assert status == 400


def test_authentication_is_required(server_env):
    from yuleosh.api.evidence import handle_evidence

    response, status = handle_evidence(
        "GET", "workproducts/proj-a", {}, {}, current_user={},
    )
    assert status == 401
    assert response["ok"] is False


def test_strict_mode_enforces_project_ownership(server_env, monkeypatch):
    monkeypatch.setenv("YULEOSH_GOVERNANCE_STRICT", "1")

    other_org = _user(org_id=8, role="developer", user_id="u-8", email="dev@example.com")
    response, status = _call("GET", "", user=other_org)
    assert status == 403
    assert "another organization" in response["error"]

    same_org_non_member = _user(org_id=7, role="developer", user_id="u-7",
                                email="outsider@example.com")
    response, status = _call("GET", "", user=same_org_non_member)
    assert status == 403

    legacy = _user(org_id=7, role="developer", user_id="u-legacy", email="dev@example.com")
    response, status = _call("GET", "", user=legacy, project="proj-legacy")
    assert status == 403
    assert "legacy" in response["error"]

    admin, status = _call("GET", "", user=_user(org_id=99, role="admin"))
    assert status == 200


def test_server_route_delegates_to_the_desktop_dispatcher(server_env, monkeypatch):
    import yuleosh.api.desktop_domains.workproducts as desktop

    seen: dict = {}
    original = desktop._dispatch_workproducts

    def spy(project_id, method, parts, body, query, handler=None, **kwargs):
        seen["project_id"] = project_id
        seen["parts"] = parts
        seen["service"] = kwargs.get("service")
        seen["user"] = kwargs.get("user")
        seen["access_check"] = kwargs.get("access_check")
        return original(project_id, method, parts, body, query, handler, **kwargs)

    monkeypatch.setattr(desktop, "_dispatch_workproducts", spy)
    created = _create("REQ-SPY")

    assert seen["project_id"] == "proj-a"
    assert seen["parts"] == []
    assert seen["access_check"] is False
    assert seen["user"]["user_id"] == "u-admin"
    from yuleosh.evidence.workproduct_service import WorkProductService

    assert isinstance(seen["service"], WorkProductService)
    assert seen["service"].project_id == "proj-a"
    assert created["type"] == "Requirement"
