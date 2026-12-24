# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""PostgreSQL metadata backend for the centralised evidence library.

Authoritative bytes (revision records, current pointers, events, artifacts) are
stored verbatim as ``bytea`` so SHA-256 values recomputed after a round trip
match the local backend exactly.  Revision publication uses compare-and-set on
``evidence_objects.current_revision`` while holding a per-project advisory
lock, and the event log is append-only by database trigger.

Derived query surfaces (``evidence_baselines`` / ``evidence_reviews``) are
read-only views over the authoritative rows; they cannot drift because they
are never written.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterator

from yuleosh.evidence.object_store import ObjectStore
from yuleosh.evidence.workproduct_store import (
    OBJECT_TYPES,
    IntegrityError,
    NotFoundError,
    RevisionConflict,
    _actor_id,
    _canonical,
    _json_bytes,
    _now,
    _sha,
    build_new_object,
    build_new_revision,
    candidate_record,
    current_sha,
    event_sha,
    record_sha,
)

_FIXED_ARTIFACTS = {"stdout": "stdout.bin", "stderr": "stderr.bin", "execution": "execution.json"}

# Active (connection, cursor) for lock-scoped reads and validators.
_ACTIVE_TX: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "yuleosh_evidence_active_tx", default=None,
)

# Schema DDL is idempotent but takes catalog locks; run it once per DSN/process.
_SCHEMA_READY: set[str] = set()

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS evidence_projects (
        project_id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        event_head_sequence BIGINT NOT NULL DEFAULT 0,
        event_head_sha256 TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence_objects (
        project_id TEXT NOT NULL REFERENCES evidence_projects(project_id),
        object_id TEXT NOT NULL,
        object_type TEXT NOT NULL,
        current_revision INTEGER NOT NULL CHECK (current_revision >= 1),
        current_sha256 TEXT NOT NULL,
        current_bytes BYTEA NOT NULL,
        updated_at TEXT NOT NULL,
        updated_by TEXT NOT NULL,
        PRIMARY KEY (project_id, object_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence_revisions (
        project_id TEXT NOT NULL,
        object_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision >= 1),
        object_type TEXT NOT NULL,
        record_sha256 TEXT NOT NULL,
        record_bytes BYTEA NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (project_id, object_id, revision),
        FOREIGN KEY (project_id, object_id)
            REFERENCES evidence_objects(project_id, object_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence_events (
        project_id TEXT NOT NULL,
        sequence BIGINT NOT NULL CHECK (sequence >= 1),
        event_id TEXT NOT NULL,
        object_id TEXT NOT NULL,
        object_type TEXT NOT NULL,
        revision INTEGER NOT NULL,
        record_sha256 TEXT NOT NULL,
        actor TEXT NOT NULL,
        event_type TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        previous_event_sha256 TEXT NOT NULL,
        event_sha256 TEXT NOT NULL,
        event_bytes BYTEA NOT NULL,
        PRIMARY KEY (project_id, sequence)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence_blobs (
        sha256 TEXT PRIMARY KEY,
        size BIGINT NOT NULL,
        content BYTEA NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence_artifacts (
        project_id TEXT NOT NULL,
        object_id TEXT NOT NULL,
        stream TEXT NOT NULL,
        path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        size BIGINT NOT NULL,
        PRIMARY KEY (project_id, object_id, stream),
        FOREIGN KEY (project_id, object_id)
            REFERENCES evidence_objects(project_id, object_id)
    )
    """,
    """
    CREATE OR REPLACE FUNCTION evidence_reject_mutation() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'evidence rows are append-only: % on %', TG_OP, TG_TABLE_NAME;
    END;
    $$ LANGUAGE plpgsql
    """,
    "DROP TRIGGER IF EXISTS evidence_events_append_only ON evidence_events",
    """
    CREATE TRIGGER evidence_events_append_only
        BEFORE UPDATE OR DELETE ON evidence_events
        FOR EACH ROW EXECUTE FUNCTION evidence_reject_mutation()
    """,
    "DROP TRIGGER IF EXISTS evidence_revisions_immutable ON evidence_revisions",
    """
    CREATE TRIGGER evidence_revisions_immutable
        BEFORE UPDATE OR DELETE ON evidence_revisions
        FOR EACH ROW EXECUTE FUNCTION evidence_reject_mutation()
    """,
    """
    CREATE OR REPLACE VIEW evidence_baselines AS
    SELECT o.project_id, o.object_id AS baseline_id, o.current_revision AS revision,
           o.current_sha256 AS record_sha256,
           COALESCE(convert_from(r.record_bytes, 'UTF8')::jsonb -> 'members', '[]'::jsonb)
               AS members
    FROM evidence_objects o
    JOIN evidence_revisions r
      ON r.project_id = o.project_id AND r.object_id = o.object_id
     AND r.revision = o.current_revision
    WHERE o.object_type = 'Baseline'
    """,
    """
    CREATE OR REPLACE VIEW evidence_reviews AS
    SELECT o.project_id, o.object_id,
           o.current_revision AS revision,
           r.elem ->> 'id' AS review_id,
           r.elem ->> 'decision' AS decision,
           r.elem ->> 'actor_id' AS actor_id,
           r.elem ->> 'role' AS role,
           r.elem ->> 'reviewed_at' AS reviewed_at,
           r.elem ->> 'content_sha256' AS content_sha256,
           r.elem ->> 'record_sha256' AS record_sha256
    FROM evidence_objects o
    CROSS JOIN LATERAL jsonb_array_elements(
        COALESCE(convert_from(o.current_bytes, 'UTF8')::jsonb -> 'reviews', '[]'::jsonb)
    ) AS r(elem)
    """,
)


class PostgresBackend:
    """Evidence backend bound to one project inside PostgreSQL."""

    backend_name = "postgres"

    def __init__(self, dsn: str | None, project_id: str, *, connect: Any = None,
                 object_store: ObjectStore | None = None):
        if not str(project_id or "").strip():
            raise ValueError("project_id is required")
        self.project_id = str(project_id)
        self.object_store = object_store
        self.dsn = dsn or os.environ.get("YULEOSH_EVIDENCE_DSN", "")
        if not self.dsn and connect is None:
            raise ValueError("postgres DSN is required (pass dsn or set YULEOSH_EVIDENCE_DSN)")
        self._connect_override = connect
        schema_key = self.dsn or f"connect:{hex(id(connect))}"
        if schema_key not in _SCHEMA_READY:
            with self._connection() as conn:
                with conn.cursor() as cur:
                    # Serialise schema creation across processes: concurrent DDL
                    # on the same tables would otherwise deadlock on catalog locks.
                    cur.execute(
                        "SELECT pg_advisory_xact_lock(hashtext('yuleosh.evidence.schema'))"
                    )
                    for statement in _SCHEMA:
                        cur.execute(statement)
                conn.commit()
            _SCHEMA_READY.add(schema_key)
        with self._connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO evidence_projects(project_id, created_at) VALUES (%s, %s) "
                    "ON CONFLICT (project_id) DO NOTHING",
                    (self.project_id, _now()),
                )
            conn.commit()

    # -- connection plumbing -------------------------------------------------

    def _connect(self):
        if self._connect_override is not None:
            return self._connect_override()
        try:
            import psycopg2
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError("psycopg2 is required for the PostgreSQL backend") from exc
        return psycopg2.connect(self.dsn)

    @contextlib.contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextlib.contextmanager
    def _transaction(self) -> Iterator[Any]:
        """Project-wide writer serialisation, re-entrant inside one context.

        Any method called while this block is active (a validator, a
        lock-scoped read) reuses the same cursor instead of opening a second
        connection, which would self-deadlock on the advisory lock.
        """
        active = _ACTIVE_TX.get()
        if active is not None:
            yield active[1]
            return
        conn = self._connect()
        cur = conn.cursor()
        token = None
        try:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self.project_id,))
            token = _ACTIVE_TX.set((conn, cur))
            yield cur
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            if token is not None:
                _ACTIVE_TX.reset(token)
            cur.close()
            conn.close()

    def _with_cursor(self, fn):
        with self._transaction() as cur:
            return fn(cur)

    @contextlib.contextmanager
    def locked(self, recover: bool = False) -> Iterator["PostgresBackend"]:
        """Hold the project writer lock for the duration of the block."""
        with self._transaction():
            yield self

    # -- read helpers --------------------------------------------------------

    def _load_current(self, cur, object_id: str) -> dict:
        cur.execute(
            "SELECT current_bytes, current_sha256 FROM evidence_objects "
            "WHERE project_id = %s AND object_id = %s",
            (self.project_id, object_id),
        )
        row = cur.fetchone()
        if row is None:
            raise NotFoundError(f"Work product not found: {object_id}")
        current = json.loads(bytes(row[0]))
        if current.get("id") != object_id:
            raise IntegrityError("current pointer path identity mismatch")
        if current.get("current_sha256") != current_sha(current) or row[1] != current.get("current_sha256"):
            raise IntegrityError("current pointer SHA mismatch")
        if not isinstance(current.get("revision"), int) or current["revision"] < 1:
            raise IntegrityError("invalid current revision")
        record = self._load_record(cur, object_id, current["revision"])
        if current.get("object_type") != record.get("object_type"):
            raise IntegrityError("current/record type mismatch")
        if current.get("sha256") != record.get("record_sha256"):
            raise IntegrityError("current/record SHA mismatch")
        merged = copy.deepcopy(record)
        for key, value in current.items():
            if key not in ("sha256", "object_type", "id", "revision"):
                merged[key] = copy.deepcopy(value)
        merged["sha256"] = record["record_sha256"]
        merged["record_sha256"] = record["record_sha256"]
        merged["object_id"] = object_id
        merged["type"] = record["object_type"]
        return merged

    def _load_record(self, cur, object_id: str, revision: int) -> dict:
        cur.execute(
            "SELECT record_bytes, record_sha256 FROM evidence_revisions "
            "WHERE project_id = %s AND object_id = %s AND revision = %s",
            (self.project_id, object_id, revision),
        )
        row = cur.fetchone()
        if row is None:
            raise NotFoundError(f"Revision not found: {object_id}@{revision}")
        record = json.loads(bytes(row[0]))
        if record.get("id") != object_id or record.get("revision") != revision:
            raise IntegrityError("record path identity mismatch")
        if record.get("record_sha256") != record_sha(record) or row[1] != record.get("record_sha256"):
            raise IntegrityError(f"record SHA mismatch: {object_id}@{revision}")
        return record

    def _object_ids(self, cur) -> list[str]:
        cur.execute(
            "SELECT object_id FROM evidence_objects WHERE project_id = %s ORDER BY object_id",
            (self.project_id,),
        )
        return [row[0] for row in cur.fetchall()]

    def _read_events(self, cur) -> list[dict]:
        cur.execute(
            "SELECT event_bytes FROM evidence_events WHERE project_id = %s ORDER BY sequence",
            (self.project_id,),
        )
        events = [json.loads(bytes(row[0])) for row in cur.fetchall()]
        cur.execute(
            "SELECT event_head_sequence, event_head_sha256 FROM evidence_projects "
            "WHERE project_id = %s",
            (self.project_id,),
        )
        head = cur.fetchone()
        previous = ""
        for index, event in enumerate(events, 1):
            if not isinstance(event, dict) or event.get("sequence") != index:
                raise IntegrityError("event sequence truncation or reordering detected")
            if event.get("previous_event_sha256", "") != previous:
                raise IntegrityError("event hash chain is broken")
            if event.get("event_sha256") != event_sha(event):
                raise IntegrityError("event SHA mismatch")
            previous = event["event_sha256"]
        if head is None or int(head[0]) != len(events) or head[1] != previous:
            raise IntegrityError("event head indicates truncation or an incomplete commit")
        return events

    def _artifact_bytes(self, cur, object_id: str, stream: str, meta: dict) -> bytes:
        if self.object_store is not None:
            try:
                return self.object_store.get(meta["sha256"])
            except NotFoundError as exc:
                raise IntegrityError(f"execution artifact missing: {meta.get('path')}") from exc
        cur.execute(
            "SELECT b.content FROM evidence_artifacts a "
            "JOIN evidence_blobs b ON b.sha256 = a.sha256 "
            "WHERE a.project_id = %s AND a.object_id = %s AND a.stream = %s",
            (self.project_id, object_id, stream),
        )
        row = cur.fetchone()
        if row is None:
            raise IntegrityError(f"execution artifact missing: {meta.get('path')}")
        return bytes(row[0])

    def _verify_artifacts(self, cur, record: dict) -> None:
        artifacts = record.get("artifacts") or {}
        if not isinstance(artifacts, dict):
            raise IntegrityError("artifacts must be an object")
        object_id = record["id"]
        prefix = f"objects/{object_id}/artifacts/"
        for stream, meta in artifacts.items():
            if not isinstance(stream, str) or not isinstance(meta, dict):
                raise IntegrityError("unknown execution artifact")
            expected_rel = meta.get("path")
            if not isinstance(expected_rel, str) or not expected_rel.startswith(prefix):
                raise IntegrityError("execution artifact path identity mismatch")
            suffix = expected_rel[len(prefix):]
            if not suffix or "/" in suffix or "\\" in suffix or ".." in suffix:
                raise IntegrityError("execution artifact path identity mismatch")
            if stream in _FIXED_ARTIFACTS and suffix != _FIXED_ARTIFACTS[stream]:
                raise IntegrityError("execution artifact path identity mismatch")
            cur.execute(
                "SELECT path, sha256, size FROM evidence_artifacts "
                "WHERE project_id = %s AND object_id = %s AND stream = %s",
                (self.project_id, object_id, stream),
            )
            row = cur.fetchone()
            if row is None:
                raise IntegrityError(f"execution artifact missing: {expected_rel}")
            path, sha256, size = row[0], row[1], int(row[2])
            if path != expected_rel or sha256 != meta.get("sha256") or size != meta.get("size"):
                raise IntegrityError(f"execution artifact SHA/size mismatch: {expected_rel}")
            content = self._artifact_bytes(cur, object_id, stream, meta)
            if _sha(content) != sha256 or len(content) != size:
                raise IntegrityError(f"execution artifact SHA/size mismatch: {expected_rel}")

    def _verify_integrity(self, cur) -> dict:
        events = self._read_events(cur)
        ids = self._object_ids(cur)
        for object_id in ids:
            self._load_current(cur, object_id)
            cur.execute(
                "SELECT revision, record_bytes, record_sha256 FROM evidence_revisions "
                "WHERE project_id = %s AND object_id = %s ORDER BY revision",
                (self.project_id, object_id),
            )
            revisions = cur.fetchall()
            if not revisions:
                raise IntegrityError("object without revisions")
            for revision, _raw, stored_sha in revisions:
                record = self._load_record(cur, object_id, revision)
                if record.get("record_sha256") != stored_sha:
                    raise IntegrityError("revision SHA mismatch")
                self._verify_artifacts(cur, record)
        for event in events:
            object_id = str(event.get("object_id") or "")
            revision = event.get("revision")
            if object_id not in ids or not isinstance(revision, int):
                raise IntegrityError("event references a missing object/revision")
            record = self._load_record(cur, object_id, revision)
            if event.get("record_sha256") != record.get("record_sha256"):
                raise IntegrityError("event/record SHA mismatch")
        return {"ok": True, "objects": len(ids), "events": len(events)}

    # -- contract operations -------------------------------------------------

    def verify_integrity(self) -> dict:
        with self._transaction() as cur:
            return self._verify_integrity(cur)

    def get(self, object_id: str, revision: int | None = None) -> dict:
        with self._transaction() as cur:
            self._verify_integrity(cur)
            if revision is not None:
                record = self._load_record(cur, object_id, revision)
                current = self._load_current(cur, object_id)
                if current["revision"] == revision:
                    return current
                record["object_id"] = object_id
                record["type"] = record["object_type"]
                record["sha256"] = record["record_sha256"]
                record["status"] = "HISTORICAL"
                return record
            return self._load_current(cur, object_id)

    def list(self, object_type: str | None = None) -> list[dict]:
        with self._transaction() as cur:
            self._verify_integrity(cur)
            result = [self._load_current(cur, oid) for oid in self._object_ids(cur)]
        if object_type is not None:
            result = [item for item in result if item["object_type"] == object_type]
        return sorted(result, key=lambda item: (item.get("created_at", ""), item["id"]))

    def events(self, object_id: str | None = None) -> list[dict]:
        with self._transaction() as cur:
            events = self._read_events(cur)
            self._verify_integrity(cur)
        if object_id is not None:
            events = [event for event in events if event.get("object_id") == object_id]
        return events

    def _store_artifacts(self, cur, record: dict,
                         artifact_bytes: dict[str, bytes] | None) -> None:
        artifacts = record.get("artifacts")
        if not artifacts:
            return
        if not isinstance(artifacts, dict):
            raise IntegrityError("artifacts must be an object")
        prefix = f"objects/{record['id']}/artifacts/"
        for stream, meta in artifacts.items():
            if not isinstance(stream, str) or not isinstance(meta, dict):
                raise IntegrityError("unknown execution artifact")
            rel = meta.get("path")
            if not isinstance(rel, str) or not rel.startswith(prefix):
                raise IntegrityError("execution artifact path identity mismatch")
            suffix = rel[len(prefix):]
            if not suffix or "/" in suffix or "\\" in suffix or ".." in suffix:
                raise IntegrityError("execution artifact path identity mismatch")
            if stream in _FIXED_ARTIFACTS and suffix != _FIXED_ARTIFACTS[stream]:
                raise IntegrityError("execution artifact path identity mismatch")
            if artifact_bytes is None or rel not in artifact_bytes:
                raise IntegrityError(f"execution artifact bytes missing: {rel}")
            raw = artifact_bytes[rel]
            sha256 = _sha(raw)
            if meta.get("sha256") != sha256 or meta.get("size") != len(raw):
                raise IntegrityError(f"execution artifact SHA/size mismatch: {rel}")
            if self.object_store is not None:
                self.object_store.put(sha256, raw)
            else:
                cur.execute(
                    "INSERT INTO evidence_blobs(sha256, size, content) VALUES (%s, %s, %s) "
                    "ON CONFLICT (sha256) DO NOTHING",
                    (sha256, len(raw), raw),
                )
            cur.execute(
                "INSERT INTO evidence_artifacts(project_id, object_id, stream, path, sha256, size) "
                "VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (project_id, object_id, stream) DO UPDATE "
                "SET path = EXCLUDED.path, sha256 = EXCLUDED.sha256, size = EXCLUDED.size",
                (self.project_id, record["id"], stream, rel, sha256, len(raw)),
            )

    def _append_event(self, cur, entry: dict, record: dict, actor: Any,
                      sequence: int, previous: str) -> str:
        event = {
            "sequence": sequence,
            "event_id": os.urandom(16).hex(),
            "timestamp": _now(),
            "event_type": entry.get("event_type") or "updated",
            "object_id": record["id"],
            "object_type": record["object_type"],
            "revision": record["revision"],
            "record_sha256": record["record_sha256"],
            "actor": _actor_id(actor),
            "previous_event_sha256": previous,
            "details": entry.get("details") or {},
        }
        event["event_sha256"] = event_sha(event)
        raw = _canonical(event)
        cur.execute(
            "INSERT INTO evidence_events(project_id, sequence, event_id, object_id, object_type, "
            "revision, record_sha256, actor, event_type, timestamp, previous_event_sha256, "
            "event_sha256, event_bytes) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                self.project_id, event["sequence"], event["event_id"], event["object_id"],
                event["object_type"], event["revision"], event["record_sha256"],
                event["actor"], event["event_type"], event["timestamp"],
                event["previous_event_sha256"], event["event_sha256"], raw,
            ),
        )
        cur.execute(
            "UPDATE evidence_projects SET event_head_sequence = %s, event_head_sha256 = %s "
            "WHERE project_id = %s",
            (event["sequence"], event["event_sha256"], self.project_id),
        )
        return event["event_sha256"]

    def _write_entries(self, cur, entries: list[dict], actor: Any,
                       validator: Callable[[dict], Any] | None) -> list[dict]:
        """Two-pass commit: validate every candidate, then write all entries."""
        cur.execute(
            "SELECT event_head_sequence, event_head_sha256 FROM evidence_projects "
            "WHERE project_id = %s",
            (self.project_id,),
        )
        head_sequence, previous = cur.fetchone()
        prepared = []
        for entry in entries:
            record = entry["record"]
            current = copy.deepcopy(entry["current"])
            current["current_sha256"] = current_sha(current)
            candidate = candidate_record(record, current)
            if validator is not None:
                validator(copy.deepcopy(candidate))
            prepared.append((entry, record, current, candidate))
        sequence = int(head_sequence)
        for entry, record, current, candidate in prepared:
            cur.execute(
                "INSERT INTO evidence_objects(project_id, object_id, object_type, "
                "current_revision, current_sha256, current_bytes, updated_at, updated_by) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (project_id, object_id) DO UPDATE SET "
                "current_revision = EXCLUDED.current_revision, "
                "current_sha256 = EXCLUDED.current_sha256, "
                "current_bytes = EXCLUDED.current_bytes, "
                "updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by",
                (
                    self.project_id, record["id"], record["object_type"],
                    record["revision"], current["current_sha256"], _json_bytes(current),
                    record["updated_at"], record["updated_by"],
                ),
            )
            cur.execute(
                "INSERT INTO evidence_revisions(project_id, object_id, revision, object_type, "
                "record_sha256, record_bytes, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (project_id, object_id, revision) DO NOTHING",
                (
                    self.project_id, record["id"], record["revision"], record["object_type"],
                    record["record_sha256"], _json_bytes(record), record["created_at"],
                ),
            )
            if entry.get("artifact_bytes"):
                self._store_artifacts(cur, record, entry["artifact_bytes"])
            elif record.get("artifacts"):
                self._verify_artifacts(cur, record)
            sequence += 1
            previous = self._append_event(cur, entry, record, actor, sequence, previous)
        return [item[3] for item in prepared]

    def create(self, object_type: str, data: dict[str, Any], actor: Any = "",
               *, object_id: str | None = None, status: str = "DRAFT",
               artifact_bytes: dict[str, bytes] | None = None,
               event_type: str = "created", details: dict | None = None,
               validator: Callable[[dict], Any] | None = None) -> dict:
        with self._transaction() as cur:
            self._verify_integrity(cur)
            record = build_new_object(object_type, data, actor, object_id, status)
            cur.execute(
                "SELECT current_revision FROM evidence_objects "
                "WHERE project_id = %s AND object_id = %s FOR UPDATE",
                (self.project_id, record["id"]),
            )
            if cur.fetchone() is not None:
                raise RevisionConflict(f"Object already exists: {record['id']}")
            current = {
                "id": record["id"], "object_type": object_type, "revision": 1,
                "sha256": record["record_sha256"], "status": status,
                "machine_check": None, "reviews": [], "test_run_ids": [],
                "updated_at": record["updated_at"], "updated_by": record["updated_by"],
            }
            return self._write_entries(cur, [{
                "record": record, "current": current,
                "artifact_bytes": artifact_bytes or {},
                "event_type": event_type, "details": details,
            }], actor, validator)[0]

    def update_many(self, updates: list[dict[str, Any]], actor: Any = "",
                    validator: Callable[[dict], Any] | None = None) -> list[dict]:
        if not isinstance(updates, list) or not updates:
            raise ValueError("updates must be a non-empty list")
        with self._transaction() as cur:
            self._verify_integrity(cur)
            entries = []
            seen = set()
            for spec in updates:
                object_id = str(spec.get("object_id") or "")
                if object_id in seen:
                    raise ValueError(f"Duplicate object in transaction: {object_id}")
                seen.add(object_id)
                cur.execute(
                    "SELECT current_revision FROM evidence_objects "
                    "WHERE project_id = %s AND object_id = %s FOR UPDATE",
                    (self.project_id, object_id),
                )
                if cur.fetchone() is None:
                    raise NotFoundError(f"Work product not found: {object_id}")
                current_merged = self._load_current(cur, object_id)
                expected = spec.get("expected_revision")
                if expected is None or int(expected) != current_merged["revision"]:
                    raise RevisionConflict(
                        f"Revision conflict for {object_id}: expected {expected}, "
                        f"current {current_merged['revision']}"
                    )
                if current_merged["object_type"] == "Baseline":
                    raise ValueError("Baseline is immutable")
                data = spec.get("data")
                pointer = spec.get("pointer")
                if current_merged["object_type"] == "TestRun":
                    touched = set((data or {}).keys()) | set((pointer or {}).keys())
                    if touched - {"links"}:
                        raise ValueError("TestRun is immutable except for trace links")
                if (data is None) == (pointer is None):
                    raise ValueError("exactly one of data or pointer is required")
                if data is not None:
                    if not isinstance(data, dict):
                        raise ValueError("data must be an object")
                    record = build_new_revision(current_merged, data, actor)
                    cur.execute(
                        "SELECT 1 FROM evidence_revisions WHERE project_id = %s "
                        "AND object_id = %s AND revision = %s",
                        (self.project_id, object_id, record["revision"]),
                    )
                    if cur.fetchone() is not None:
                        raise RevisionConflict(
                            f"Revision publication conflict: {object_id}@"
                            f"{record['revision']} already exists"
                        )
                    current = {
                        "id": object_id, "object_type": record["object_type"],
                        "revision": record["revision"], "sha256": record["record_sha256"],
                        "status": spec.get("status") or current_merged.get("status") or "DRAFT",
                        "machine_check": spec["machine_check"] if "machine_check" in spec
                        else current_merged.get("machine_check"),
                        "reviews": copy.deepcopy(spec["reviews"]) if "reviews" in spec
                        else list(current_merged.get("reviews") or []),
                        "test_run_ids": copy.deepcopy(spec["test_run_ids"])
                        if "test_run_ids" in spec
                        else list(current_merged.get("test_run_ids") or []),
                        "updated_at": record["updated_at"], "updated_by": record["updated_by"],
                    }
                else:
                    if not isinstance(pointer, dict):
                        raise ValueError("pointer must be an object")
                    record = self._load_record(cur, object_id, current_merged["revision"])
                    current = {k: copy.deepcopy(v) for k, v in current_merged.items()
                               if k in ("status", "machine_check", "reviews", "test_run_ids")}
                    current.update({
                        "id": object_id, "object_type": record["object_type"],
                        "revision": record["revision"], "sha256": record["record_sha256"],
                        "updated_at": _now(), "updated_by": _actor_id(actor),
                    })
                    for key, value in pointer.items():
                        if key not in ("id", "object_type", "revision", "sha256"):
                            current[key] = copy.deepcopy(value)
                entries.append({
                    "record": record, "current": current,
                    "event_type": spec.get("event_type")
                    or ("updated" if data is not None else "transition"),
                    "details": spec.get("details"),
                })
            return self._write_entries(cur, entries, actor, validator)

    def update(self, object_id: str, data: dict[str, Any], expected_revision: int,
               actor: Any = "", *, event_type: str = "updated",
               validator: Callable[[dict], Any] | None = None) -> dict:
        return self.update_many([{
            "object_id": object_id, "expected_revision": expected_revision,
            "data": data, "event_type": event_type,
        }], actor, validator)[0]

    def transition(self, object_id: str, expected_revision: int, pointer: dict[str, Any],
                   actor: Any = "", *, event_type: str = "transition",
                   details: dict | None = None,
                   validator: Callable[[dict], Any] | None = None) -> dict:
        return self.update_many([{
            "object_id": object_id, "expected_revision": expected_revision,
            "pointer": pointer, "event_type": event_type, "details": details,
        }], actor, validator)[0]

    def read_raw(self, run_id: str, stream: str) -> bytes:
        with self._transaction() as cur:
            self._verify_integrity(cur)
            return self._read_raw(cur, run_id, stream)

    def _read_raw(self, cur, run_id: str, stream: str) -> bytes:
        run = self._load_current(cur, run_id)
        if run["object_type"] != "TestRun":
            raise NotFoundError(f"TestRun not found: {run_id}")
        meta = (run.get("artifacts") or {}).get(stream)
        if not isinstance(meta, dict):
            raise ValueError(f"unknown artifact stream: {stream}")
        prefix = f"objects/{run_id}/artifacts/"
        expected = meta.get("path")
        if not isinstance(expected, str) or not expected.startswith(prefix):
            raise IntegrityError("raw path identity mismatch")
        suffix = expected[len(prefix):]
        if not suffix or "/" in suffix or "\\" in suffix or ".." in suffix:
            raise IntegrityError("raw path identity mismatch")
        if stream in _FIXED_ARTIFACTS and suffix != _FIXED_ARTIFACTS[stream]:
            raise IntegrityError("raw path identity mismatch")
        cur.execute(
            "SELECT path, sha256, size FROM evidence_artifacts "
            "WHERE project_id = %s AND object_id = %s AND stream = %s",
            (self.project_id, run_id, stream),
        )
        row = cur.fetchone()
        if row is None or row[0] != expected:
            raise IntegrityError("raw artifact missing")
        raw = self._artifact_bytes(cur, run_id, stream, meta)
        if row[1] != meta.get("sha256") or int(row[2]) != meta.get("size"):
            raise IntegrityError("raw SHA/size mismatch")
        if _sha(raw) != row[1] or len(raw) != int(row[2]):
            raise IntegrityError("raw SHA/size mismatch")
        return raw

    # -- lock-scoped contract used by WorkProductService ---------------------

    def current(self, object_id: str) -> dict:
        return self._with_cursor(lambda cur: self._load_current(cur, object_id))

    def at_revision(self, object_id: str, revision: int) -> dict:
        return self._with_cursor(lambda cur: self._load_record(cur, object_id, revision))

    def object_ids(self) -> list[str]:
        return self._with_cursor(self._object_ids)

    def read_events(self) -> list[dict]:
        return self._with_cursor(self._read_events)

    def read_raw_unlocked(self, run_id: str, stream: str) -> bytes:
        return self._with_cursor(lambda cur: self._read_raw(cur, run_id, stream))

    def integrity(self) -> dict:
        return self._with_cursor(self._verify_integrity)

    def new_object(self, object_type: str, data: dict[str, Any], actor: Any,
                   object_id: str | None, status: str) -> dict:
        if object_id is not None and (
            not object_id or object_id in (".", "..") or any(c in object_id for c in "/\\")
        ):
            raise NotFoundError(f"Invalid object id: {object_id}")
        return build_new_object(object_type, data, actor, object_id, status)

    def commit_entries(self, entries: list[dict[str, Any]], actor: Any,
                       validator: Callable[[dict], Any] | None) -> list[dict]:
        return self._with_cursor(
            lambda cur: self._write_entries(cur, entries, actor, validator)
        )

    def staging_dir(self, run_id: str) -> Path:
        spool = Path(tempfile.gettempdir()) / (
            f"yuleosh-evidence-{_sha((self.dsn + '|' + self.project_id).encode())[:12]}"
        )
        return spool / "staging" / run_id

    def import_snapshot(self, files: dict[str, bytes]) -> dict:
        """Insert a validated byte-exact snapshot into an empty project."""
        from yuleosh.evidence.migrate import validate_snapshot

        summary = validate_snapshot(files)
        events = [
            json.loads(line) for line in files["events.jsonl"].splitlines() if line.strip()
        ]
        head = json.loads(files["event-head.json"])
        revisions: dict[str, list[int]] = {}
        for key in files:
            if key.startswith("objects/") and "/revisions/" in key:
                object_id = key[len("objects/"):].split("/", 1)[0]
                revision = int(key.rsplit("/", 1)[1].split(".")[0])
                revisions.setdefault(object_id, []).append(revision)
        with self._transaction() as cur:
            self._verify_integrity(cur)
            cur.execute(
                "SELECT count(*) FROM evidence_objects WHERE project_id = %s",
                (self.project_id,),
            )
            if int(cur.fetchone()[0]) != 0:
                raise RevisionConflict("target project already contains evidence")
            for object_id, numbers in sorted(revisions.items()):
                current_raw = files[f"objects/{object_id}/current.json"]
                current = json.loads(current_raw)
                cur.execute(
                    "INSERT INTO evidence_objects(project_id, object_id, object_type, "
                    "current_revision, current_sha256, current_bytes, updated_at, updated_by) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        self.project_id, object_id, current["object_type"],
                        current["revision"], current["current_sha256"], current_raw,
                        current["updated_at"], current["updated_by"],
                    ),
                )
                for revision in sorted(numbers):
                    record_raw = files[f"objects/{object_id}/revisions/{revision}.json"]
                    record = json.loads(record_raw)
                    cur.execute(
                        "INSERT INTO evidence_revisions(project_id, object_id, revision, "
                        "object_type, record_sha256, record_bytes, created_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (
                            self.project_id, object_id, revision, record["object_type"],
                            record["record_sha256"], record_raw, record["created_at"],
                        ),
                    )
                    self._store_artifacts(cur, record, {
                        meta["path"]: files[meta["path"]]
                        for meta in (record.get("artifacts") or {}).values()
                    })
            for event in events:
                raw = _canonical(event)
                cur.execute(
                    "INSERT INTO evidence_events(project_id, sequence, event_id, object_id, "
                    "object_type, revision, record_sha256, actor, event_type, timestamp, "
                    "previous_event_sha256, event_sha256, event_bytes) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        self.project_id, event["sequence"], event["event_id"],
                        event["object_id"], event["object_type"], event["revision"],
                        event["record_sha256"], event["actor"], event["event_type"],
                        event["timestamp"], event["previous_event_sha256"],
                        event["event_sha256"], raw,
                    ),
                )
            cur.execute(
                "UPDATE evidence_projects SET event_head_sequence = %s, event_head_sha256 = %s "
                "WHERE project_id = %s",
                (int(head["sequence"]), head["event_sha256"], self.project_id),
            )
        integrity = self.verify_integrity()
        if integrity["objects"] != summary["objects"] or integrity["events"] != summary["events"]:
            raise IntegrityError("imported evidence does not match the snapshot")
        return summary

    def export_files(self) -> dict[str, bytes]:
        """Complete byte-exact export (all revisions, pointers, events, artifacts)."""
        with self._transaction() as cur:
            self._verify_integrity(cur)
            events = self._read_events(cur)
            files: dict[str, bytes] = {
                "events.jsonl": b"".join(_canonical(event) + b"\n" for event in events),
                "event-head.json": _json_bytes({
                    "sequence": len(events),
                    "event_sha256": events[-1]["event_sha256"] if events else "",
                }),
            }
            for object_id in self._object_ids(cur):
                cur.execute(
                    "SELECT current_bytes FROM evidence_objects WHERE project_id = %s "
                    "AND object_id = %s",
                    (self.project_id, object_id),
                )
                files[f"objects/{object_id}/current.json"] = bytes(cur.fetchone()[0])
                cur.execute(
                    "SELECT revision, record_bytes FROM evidence_revisions "
                    "WHERE project_id = %s AND object_id = %s ORDER BY revision",
                    (self.project_id, object_id),
                )
                for revision, record_bytes in cur.fetchall():
                    record = json.loads(bytes(record_bytes))
                    files[f"objects/{object_id}/revisions/{revision}.json"] = bytes(record_bytes)
                    for stream, meta in (record.get("artifacts") or {}).items():
                        files[meta["path"]] = self._artifact_bytes(cur, object_id, stream, meta)
            return files

    def snapshot_files(self, baseline_id: str | None = None) -> dict[str, bytes]:
        with self._transaction() as cur:
            integrity = self._verify_integrity(cur)
            events = self._read_events(cur)
            files: dict[str, bytes] = {
                "events.jsonl": b"".join(_canonical(event) + b"\n" for event in events),
                "event-head.json": _json_bytes({
                    "sequence": len(events),
                    "event_sha256": events[-1]["event_sha256"] if events else "",
                }),
            }
            selected: set[tuple[str, int]] = set()
            if baseline_id:
                baseline = self._load_current(cur, baseline_id)
                if baseline["object_type"] != "Baseline":
                    raise NotFoundError(f"Baseline not found: {baseline_id}")
                selected.add((baseline_id, baseline["revision"]))
                for member in baseline.get("members", []):
                    selected.add((member["object_id"], int(member["revision"])))
            for object_id in self._object_ids(cur):
                current = self._load_current(cur, object_id)
                selected.add((object_id, current["revision"]))
            for object_id, revision in sorted(selected):
                cur.execute(
                    "SELECT record_bytes FROM evidence_revisions WHERE project_id = %s "
                    "AND object_id = %s AND revision = %s",
                    (self.project_id, object_id, revision),
                )
                row = cur.fetchone()
                if row is None:
                    raise IntegrityError("snapshot revision missing")
                files[f"objects/{object_id}/revisions/{revision}.json"] = bytes(row[0])
                cur.execute(
                    "SELECT current_bytes FROM evidence_objects WHERE project_id = %s "
                    "AND object_id = %s",
                    (self.project_id, object_id),
                )
                files[f"objects/{object_id}/current.json"] = bytes(cur.fetchone()[0])
                record = self._load_record(cur, object_id, revision)
                for stream, meta in (record.get("artifacts") or {}).items():
                    files[meta["path"]] = self._artifact_bytes(cur, object_id, stream, meta)
            files["snapshot-integrity.json"] = _json_bytes(integrity)
            return files
