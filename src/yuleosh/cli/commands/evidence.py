# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""``yuleosh evidence`` — engineering evidence library commands."""

from __future__ import annotations

import json


def cmd_evidence(args) -> int:
    sub = getattr(args, "evidence_sub", None)
    if sub == "migrate":
        return _migrate(args)
    print("usage: yuleosh evidence migrate --source DIR --project-id ID [--dsn DSN]")
    return 1


def _migrate(args) -> int:
    from yuleosh.evidence.migrate import migrate_local_to_postgres

    object_store = None
    if getattr(args, "object_store", None):
        from yuleosh.evidence.object_store import FileObjectStore

        object_store = FileObjectStore(args.object_store)
    try:
        summary = migrate_local_to_postgres(
            args.source, getattr(args, "dsn", None), args.project_id,
            object_store=object_store,
        )
    except Exception as exc:  # noqa: BLE001 — CLI reports the failure, never a fake success
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0
