# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""``yuleosh evidence`` — engineering evidence library commands."""

from __future__ import annotations

import json


def cmd_evidence(args) -> int:
    sub = getattr(args, "evidence_sub", None)
    if sub == "migrate":
        return _migrate(args)
    if sub == "backup":
        return _backup(args)
    if sub == "restore":
        return _restore(args)
    print("usage: yuleosh evidence migrate|backup|restore (see --help)")
    return 1


def _run(label, fn) -> int:
    """Print the JSON summary; failures are failures, never a silent success."""
    try:
        summary = fn()
    except Exception as exc:  # noqa: BLE001 — CLI reports the failure, never a fake success
        print(json.dumps({"ok": False, "command": label, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _object_store(args):
    if not getattr(args, "object_store", None):
        return None
    from yuleosh.evidence.object_store import FileObjectStore

    return FileObjectStore(args.object_store)


def _migrate(args) -> int:
    from yuleosh.evidence.migrate import migrate_local_to_postgres

    return _run("migrate", lambda: migrate_local_to_postgres(
        args.source, getattr(args, "dsn", None), args.project_id,
        object_store=_object_store(args),
    ))


def _backup(args) -> int:
    from yuleosh.evidence.migrate import backup_postgres_to_snapshot

    return _run("backup", lambda: backup_postgres_to_snapshot(
        getattr(args, "dsn", None), args.project_id, args.output,
    ))


def _restore(args) -> int:
    if getattr(args, "local_dir", None):
        from yuleosh.evidence.migrate import read_snapshot, restore_snapshot_to_local

        return _run("restore", lambda: restore_snapshot_to_local(
            read_snapshot(args.snapshot), args.local_dir,
        ))
    from yuleosh.evidence.migrate import restore_snapshot_to_postgres

    return _run("restore", lambda: restore_snapshot_to_postgres(
        args.snapshot, getattr(args, "dsn", None), args.project_id,
        object_store=_object_store(args),
    ))
