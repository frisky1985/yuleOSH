"""Signed artifact URLs and content-addressed object storage on the online path."""

from __future__ import annotations

import base64
import hashlib
import io
import tempfile
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

pgserver = pytest.importorskip("pgserver")

_SERVER = None


def _dsn() -> str:
    global _SERVER
    if _SERVER is None:
        _SERVER = pgserver.get_server(tempfile.mkdtemp(prefix="yuleosh-pg-url-"))
    return _SERVER.get_uri()


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _seed_run(project_id: str, stdout: bytes) -> str:
    from yuleosh.api.evidence_workproducts import _service_for

    run_id = f"RUN-{uuid.uuid4().hex[:10]}"
    service = _service_for(project_id)
    artifacts = {"stdout": {
        "path": f"objects/{run_id}/artifacts/stdout.bin",
        "sha256": _digest(stdout), "size": len(stdout),
    }}
    service.store.create(
        "TestRun", {"title": "run", "content": "", "artifacts": artifacts},
        actor="runner", object_id=run_id, status="PASS",
        artifact_bytes={artifacts["stdout"]["path"]: stdout},
        event_type="test-executed",
    )
    return run_id


def _user():
    return {"user_id": "u-admin", "org_id": 7, "email": "admin@example.com", "role": "admin"}


@pytest.fixture
def signed_env(tmp_path, monkeypatch):
    from yuleosh.store import Store

    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("YULEOSH_EVIDENCE_DSN", _dsn())
    monkeypatch.setenv("YULEOSH_EVIDENCE_URL_SECRET", "test-secret")
    monkeypatch.delenv("YULEOSH_EVIDENCE_OBJECT_ROOT", raising=False)
    Store().init_project(project_id, org_id=7)
    stdout = f"signed stdout {uuid.uuid4().hex}\n".encode("utf-8")
    return project_id, _seed_run(project_id, stdout), stdout


def _issue(project_id: str, run_id: str, body: dict | None = None):
    from yuleosh.api.evidence import handle_evidence

    return handle_evidence(
        "POST", f"workproducts/{project_id}/test-runs/{run_id}/signed-url",
        body or {"stream": "stdout", "ttl_s": 60}, {}, current_user=_user(),
    )


def _consume(project_id: str, url: str, run_id: str, stream: str = "stdout",
             handler=None):
    from yuleosh.api.evidence_blob import handle_evidence_blob

    query = parse_qs(urlsplit(url).query)
    return handle_evidence_blob(
        "GET", f"{project_id}/{run_id}/{stream}", {}, query, handler=handler,
    )


def test_signed_url_downloads_exact_bytes(signed_env):
    project_id, run_id, stdout = signed_env
    payload, status = _issue(project_id, run_id)
    assert status == 200
    assert payload["sha256"] == _digest(stdout)
    assert payload["size"] == len(stdout)
    url = payload["url"]
    assert url.startswith(f"/api/v1/evidence-blob/{project_id}/{run_id}/stdout")

    response, status = _consume(project_id, url, run_id)
    assert status == 200
    assert base64.b64decode(response["content_base64"]) == stdout


def test_signed_url_is_served_without_a_session(signed_env):
    project_id, run_id, stdout = signed_env
    payload, _ = _issue(project_id, run_id)

    class _Handler:
        def __init__(self):
            self.status = None
            self.headers = {}
            self.wfile = io.BytesIO()

        def send_response(self, code):
            self.status = code

        def send_header(self, name, value):
            self.headers[name] = value

        def end_headers(self):
            pass

    handler = _Handler()
    assert _consume(project_id, payload["url"], run_id, handler=handler) is None
    assert handler.status == 200
    assert handler.wfile.getvalue() == stdout
    assert handler.headers["X-Evidence-SHA256"] == _digest(stdout)
    assert handler.headers["Content-Length"] == str(len(stdout))


def test_tampered_expired_and_mismatched_urls_fail_closed(signed_env):
    project_id, run_id, _ = signed_env
    payload, _ = _issue(project_id, run_id)
    url = payload["url"]
    query = parse_qs(urlsplit(url).query)
    tampered = url.replace(query["sig"][0], "0" * 64)

    response, status = _consume(project_id, tampered, run_id)
    assert status == 403

    response, status = _consume(project_id, url, run_id, stream="stderr")
    assert status == 404

    swapped = url.replace(query["sha256"][0], _digest(b"other"))
    response, status = _consume(project_id, swapped, run_id)
    assert status == 403

    from urllib.parse import urlencode

    no_sha = payload["url"].split("?")[0] + "?" + urlencode({
        key: values[0] for key, values in query.items() if key != "sha256"
    })
    response, status = _consume(project_id, no_sha, run_id)
    assert status == 403

    from yuleosh.evidence.object_store import SignatureError, verify_artifact_url

    with pytest.raises(SignatureError, match="expired"):
        verify_artifact_url(
            "test-secret", url, project_id=project_id, object_id=run_id,
            stream="stdout", sha256=query["sha256"][0], now=payload["expires_at"] + 1,
        )


def test_issuing_requires_a_signing_secret(signed_env, monkeypatch):
    project_id, run_id, _ = signed_env
    monkeypatch.delenv("YULEOSH_EVIDENCE_URL_SECRET", raising=False)
    response, status = _issue(project_id, run_id)
    assert status == 503
    assert "disabled" in response["error"]


def test_wrong_secret_cannot_consume(signed_env, monkeypatch):
    project_id, run_id, _ = signed_env
    payload, _ = _issue(project_id, run_id)
    monkeypatch.setenv("YULEOSH_EVIDENCE_URL_SECRET", "rotated-secret")
    response, status = _consume(project_id, payload["url"], run_id)
    assert status == 403


def test_online_artifacts_are_content_addressed_when_configured(tmp_path, monkeypatch):
    from yuleosh.store import Store

    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    object_root = tmp_path / "cas"
    stdout = f"cas stdout {uuid.uuid4().hex}\n".encode("utf-8")
    monkeypatch.setenv("OSH_HOME", str(tmp_path))
    monkeypatch.setenv("YULEOSH_EVIDENCE_DSN", _dsn())
    monkeypatch.setenv("YULEOSH_EVIDENCE_URL_SECRET", "test-secret")
    monkeypatch.setenv("YULEOSH_EVIDENCE_OBJECT_ROOT", str(object_root))
    Store().init_project(project_id, org_id=7)

    run_id = _seed_run(project_id, stdout)
    digest = _digest(stdout)
    assert (object_root / digest[:2] / digest[2:4] / digest).read_bytes() == stdout

    from yuleosh.api.evidence_workproducts import _service_for

    assert _service_for(project_id).read_raw(run_id, "stdout") == stdout

    import psycopg2

    conn = psycopg2.connect(_dsn())
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM evidence_blobs WHERE sha256 = %s", (digest,))
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT path, size FROM evidence_artifacts "
                "WHERE project_id = %s AND object_id = %s AND stream = 'stdout'",
                (project_id, run_id),
            )
            row = cur.fetchone()
            assert row[0] == f"objects/{run_id}/artifacts/stdout.bin"
            assert int(row[1]) == len(stdout)
    finally:
        conn.close()

    payload, status = _issue(project_id, run_id)
    assert status == 200
    response, status = _consume(project_id, payload["url"], run_id)
    assert status == 200
    assert base64.b64decode(response["content_base64"]) == stdout
    assert Path(object_root).is_dir()
