"""Content-addressed object storage, object locks and signed artifact URLs."""

from __future__ import annotations

import hashlib
import tempfile
import uuid

import pytest

from yuleosh.evidence.object_store import (
    FileObjectStore,
    SignatureError,
    build_artifact_url,
    verify_artifact_url,
)
from yuleosh.evidence.workproduct_store import IntegrityError, NotFoundError


def _store(tmp_path):
    return FileObjectStore(tmp_path / "objects")


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def test_put_is_content_addressed_and_write_once(tmp_path):
    store = _store(tmp_path)
    raw = b"real execution output"
    digest = store.put(_digest(raw), raw)
    assert digest == _digest(raw)
    assert store.exists(digest)
    assert store.get(digest) == raw
    # Identical bytes are accepted idempotently.
    assert store.put(digest, raw) == digest


def test_put_rejects_digest_mismatch_and_bad_addresses(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(IntegrityError):
        store.put(_digest(b"other"), b"real execution output")
    for bad in ("", "..", "../etc/passwd", "z" * 64, "a" * 63):
        with pytest.raises(ValueError):
            store.put(bad, b"x")


def test_put_and_get_detect_tampered_bytes(tmp_path):
    store = _store(tmp_path)
    raw = b"stdout"
    digest = store.put(_digest(raw), raw)
    path = store.root / digest[:2] / digest[2:4] / digest
    path.write_bytes(b"STDOUT")
    with pytest.raises(IntegrityError):
        store.get(digest)


def test_locked_blob_cannot_be_deleted(tmp_path):
    store = _store(tmp_path)
    digest = store.put(_digest(b"evidence"), b"evidence")
    assert store.is_locked(digest)

    with pytest.raises(PermissionError):
        store.delete(digest)
    assert store.get(digest) == b"evidence"

    with pytest.raises(NotFoundError):
        store.lock(_digest(b"missing"))


def test_signed_url_binds_every_field_and_expiry():
    secret = "test-secret"
    raw = b"stdout"
    sha = _digest(raw)
    url = build_artifact_url(
        secret, "/api/artifacts", project_id="p1", object_id="RUN-1",
        stream="stdout", sha256=sha, ttl_seconds=60, now=1_000,
    )
    verify_artifact_url(secret, url, project_id="p1", object_id="RUN-1",
                        stream="stdout", sha256=sha, now=1_030)

    for override in (
        {"project_id": "p2"}, {"object_id": "RUN-2"},
        {"stream": "stderr"}, {"sha256": _digest(b"other")},
    ):
        binding = {"project_id": "p1", "object_id": "RUN-1", "stream": "stdout", "sha256": sha}
        binding.update(override)
        with pytest.raises(SignatureError):
            verify_artifact_url(secret, url, now=1_030, **binding)

    with pytest.raises(SignatureError):
        verify_artifact_url("other-secret", url, project_id="p1", object_id="RUN-1",
                            stream="stdout", sha256=sha, now=1_030)
    with pytest.raises(SignatureError):
        verify_artifact_url(secret, url, project_id="p1", object_id="RUN-1",
                            stream="stdout", sha256=sha, now=1_060)
    with pytest.raises(SignatureError):
        verify_artifact_url(secret, "/api/artifacts", project_id="p1",
                            object_id="RUN-1", stream="stdout", sha256=sha)


def test_signing_requires_a_secret():
    with pytest.raises(ValueError):
        build_artifact_url("", "/api/artifacts", project_id="p1", object_id="RUN-1",
                           stream="stdout", sha256=_digest(b"x"), ttl_seconds=60)
    with pytest.raises(ValueError):
        build_artifact_url("secret", "/api/artifacts", project_id="p1", object_id="RUN-1",
                           stream="stdout", sha256=_digest(b"x"), ttl_seconds=0)


# -- integration with the PostgreSQL metadata backend -----------------------

pgserver = pytest.importorskip("pgserver")

from yuleosh.evidence.postgres_backend import PostgresBackend  # noqa: E402

_SERVER = None


def _dsn() -> str:
    global _SERVER
    if _SERVER is None:
        _SERVER = pgserver.get_server(tempfile.mkdtemp(prefix="yuleosh-pg-obj-"))
    return _SERVER.get_uri()


def _run_payload(run_id: str, stdout: bytes) -> tuple[dict, dict[str, bytes]]:
    artifacts = {
        "stdout": {
            "path": f"objects/{run_id}/artifacts/stdout.bin",
            "sha256": _digest(stdout),
            "size": len(stdout),
        },
    }
    data = {"title": "run", "content": "", "artifacts": artifacts}
    return data, {artifacts["stdout"]["path"]: stdout}


def test_postgres_backend_uses_object_store_instead_of_blob_table(tmp_path):
    store = _store(tmp_path)
    backend = PostgresBackend(_dsn(), f"proj-{uuid.uuid4().hex[:12]}", object_store=store)
    run_id = "RUN-OBJ-1"
    data, blobs = _run_payload(run_id, b"stdout bytes")
    backend.create("TestRun", data, actor="runner", object_id=run_id, status="PASS",
                   artifact_bytes=blobs, event_type="test-executed")

    assert store.exists(_digest(b"stdout bytes"))
    assert store.is_locked(_digest(b"stdout bytes"))
    assert backend.read_raw(run_id, "stdout") == b"stdout bytes"
    assert backend.verify_integrity() == {"ok": True, "objects": 1, "events": 1}
    assert "objects/RUN-OBJ-1/artifacts/stdout.bin" in backend.snapshot_files()

    import psycopg2

    conn = psycopg2.connect(_dsn())
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM evidence_blobs")
            assert cur.fetchone()[0] == 0
    finally:
        conn.close()


def test_postgres_backend_detects_artifact_missing_from_object_store(tmp_path):
    store = _store(tmp_path)
    backend = PostgresBackend(_dsn(), f"proj-{uuid.uuid4().hex[:12]}", object_store=store)
    run_id = "RUN-OBJ-2"
    data, blobs = _run_payload(run_id, b"stdout bytes")
    backend.create("TestRun", data, actor="runner", object_id=run_id, status="PASS",
                   artifact_bytes=blobs, event_type="test-executed")

    path = store.root / _digest(b"stdout bytes")[:2] / _digest(b"stdout bytes")[2:4] \
        / _digest(b"stdout bytes")
    path.unlink()
    with pytest.raises(IntegrityError):
        backend.verify_integrity()
    with pytest.raises(IntegrityError):
        backend.read_raw(run_id, "stdout")
