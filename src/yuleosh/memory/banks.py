# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT
"""Memory banks — isolated memory stores (Hindsight concept).

A bank is one isolated "brain": facts / observations / mental models are
scoped by ``bank_id``. The ``default`` bank always exists. Disposition
traits (skepticism / literalism / empathy, 1-5) shape reflection.

This module is additive: ``MemoryStore`` queries default to
``bank_id=None`` (no filter = all banks), preserving existing behavior.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime

DEFAULT_DISPOSITION = {"skepticism": 3, "literalism": 3, "empathy": 3}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _parse_disp(raw: str) -> dict:
    try:
        parsed = json.loads(raw or "{}")
    except (ValueError, TypeError):
        return dict(DEFAULT_DISPOSITION)
    if not isinstance(parsed, dict):
        return dict(DEFAULT_DISPOSITION)
    merged = dict(DEFAULT_DISPOSITION)
    for k, v in parsed.items():
        if k in DEFAULT_DISPOSITION:
            try:
                merged[k] = int(v)
            except (TypeError, ValueError):
                pass
    return merged


class BankManager:
    """Create / list / inspect memory banks and their disposition."""

    def __init__(self, store):
        self._store = store

    def _conn(self):
        return self._store._get_conn()

    def ensure(self, bank_id: str, name: str | None = None) -> dict:
        """Create the bank if missing; never overwrites an existing one."""
        conn = self._conn()
        conn.execute(
            "INSERT OR IGNORE INTO memory_banks "
            "(bank_id, name, disposition, created_at) VALUES (?, ?, ?, ?)",
            (bank_id, name or bank_id, json.dumps(DEFAULT_DISPOSITION), _now()),
        )
        conn.commit()
        return self.get(bank_id)

    def get(self, bank_id: str) -> dict | None:
        conn = self._conn()
        row = conn.execute(
            "SELECT * FROM memory_banks WHERE bank_id = ?", (bank_id,)
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["disposition"] = _parse_disp(d.get("disposition"))
        return d

    def list(self) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM memory_banks ORDER BY created_at"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["disposition"] = _parse_disp(d.get("disposition"))
            out.append(d)
        return out

    def set_disposition(self, bank_id: str, **traits) -> dict | None:
        """Update only the provided traits; others are preserved."""
        cur = {k: int(v) for k, v in traits.items() if k in DEFAULT_DISPOSITION}
        if not cur:
            return self.get(bank_id)
        existing = self.get(bank_id)
        if existing is None:
            return None
        merged = {**existing["disposition"], **cur}
        conn = self._conn()
        conn.execute(
            "UPDATE memory_banks SET disposition = ? WHERE bank_id = ?",
            (json.dumps(merged), bank_id),
        )
        conn.commit()
        return self.get(bank_id)
