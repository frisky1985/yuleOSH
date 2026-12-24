# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""Content-addressed object storage for raw evidence bytes.

Blobs are addressed by their SHA-256 and written once.  ``put`` verifies the
digest before writing and refuses to replace existing bytes, ``lock`` marks a
blob as immutable, and ``delete`` refuses to remove locked blobs.  Signed
download URLs let an external reviewer fetch one artifact without a session;
the signature binds project, object, stream, digest and expiry.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable
from urllib.parse import parse_qs, urlencode, urlsplit

from yuleosh.evidence.workproduct_store import (
    IntegrityError,
    NotFoundError,
    _atomic_write,
    _fsync_dir,
)

_HEX = set("0123456789abcdef")


def _check_digest(sha256: str) -> str:
    value = str(sha256 or "").lower()
    if len(value) != 64 or any(ch not in _HEX for ch in value):
        raise ValueError(f"invalid SHA-256 address: {sha256!r}")
    return value


@runtime_checkable
class ObjectStore(Protocol):
    def put(self, sha256: str, data: bytes) -> str:
        ...

    def get(self, sha256: str) -> bytes:
        ...

    def exists(self, sha256: str) -> bool:
        ...

    def lock(self, sha256: str) -> None:
        ...

    def is_locked(self, sha256: str) -> bool:
        ...

    def delete(self, sha256: str) -> None:
        ...


class FileObjectStore:
    """Write-once blob store rooted at ``root`` with ``<ab>/<cd>/<sha256>`` layout."""

    def __init__(self, root: str | os.PathLike[str]):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.locks_dir = self.root / ".locks"
        self.locks_dir.mkdir(exist_ok=True)

    def _path(self, sha256: str) -> Path:
        digest = _check_digest(sha256)
        return self.root / digest[:2] / digest[2:4] / digest

    def _lock_path(self, sha256: str) -> Path:
        return self.locks_dir / f"{_check_digest(sha256)}.lock"

    def exists(self, sha256: str) -> bool:
        path = self._path(sha256)
        return path.is_file() and not path.is_symlink()

    def is_locked(self, sha256: str) -> bool:
        return self._lock_path(sha256).is_file()

    def lock(self, sha256: str) -> None:
        if not self.exists(sha256):
            raise NotFoundError(f"blob not found: {sha256}")
        marker = self._lock_path(sha256)
        if not marker.exists():
            _atomic_write(marker, _check_digest(sha256).encode("ascii"))
            _fsync_dir(self.locks_dir)

    def put(self, sha256: str, data: bytes) -> str:
        digest = _check_digest(sha256)
        if hashlib.sha256(data).hexdigest() != digest:
            raise IntegrityError(f"blob digest mismatch for {digest}")
        path = self._path(digest)
        with self._lock_path(digest).with_suffix(".guard").open("a+b") as guard:
            fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
            try:
                if path.exists():
                    if path.is_symlink() or path.read_bytes() != data:
                        raise IntegrityError(f"locked blob content mismatch: {digest}")
                else:
                    _atomic_write(path, data)
                if not self.is_locked(digest):
                    _atomic_write(self._lock_path(digest), digest.encode("ascii"))
                    _fsync_dir(self.locks_dir)
            finally:
                fcntl.flock(guard.fileno(), fcntl.LOCK_UN)
        return digest

    def get(self, sha256: str) -> bytes:
        path = self._path(sha256)
        if not self.exists(sha256):
            raise NotFoundError(f"blob not found: {sha256}")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != _check_digest(sha256):
            raise IntegrityError(f"blob digest mismatch on read: {sha256}")
        return raw

    def delete(self, sha256: str) -> None:
        digest = _check_digest(sha256)
        if self.is_locked(digest):
            raise PermissionError(f"blob is locked and cannot be deleted: {digest}")
        with contextlib.suppress(FileNotFoundError):
            self._path(digest).unlink()


class SignatureError(ValueError):
    """Signed URL is invalid, tampered with, or expired."""


@dataclass(frozen=True)
class ArtifactGrant:
    project_id: str
    object_id: str
    stream: str
    sha256: str


def _payload(grant: ArtifactGrant, expires_at: int) -> bytes:
    return "|".join((
        "v1", grant.project_id, grant.object_id, grant.stream,
        _check_digest(grant.sha256), str(int(expires_at)),
    )).encode("utf-8")


def build_artifact_url(secret: str, base_path: str, *, project_id: str, object_id: str,
                       stream: str, sha256: str, ttl_seconds: int,
                       now: float | None = None) -> str:
    """Return ``base_path?expires=...&sig=...`` bound to one artifact digest."""
    if not str(secret or ""):
        raise ValueError("a signing secret is required; unsigned download URLs are not allowed")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    expires_at = int((now if now is not None else time.time()) + ttl_seconds)
    grant = ArtifactGrant(project_id, object_id, stream, sha256)
    signature = hmac.new(
        str(secret).encode("utf-8"), _payload(grant, expires_at), hashlib.sha256,
    ).hexdigest()
    return f"{base_path}?{urlencode({'sha256': grant.sha256, 'expires': expires_at, 'sig': signature})}"


def verify_artifact_url(secret: str, url: str, *, project_id: str, object_id: str,
                        stream: str, sha256: str, now: float | None = None) -> None:
    """Verify a signed artifact URL; raises ``SignatureError`` on any mismatch."""
    if not str(secret or ""):
        raise SignatureError("a signing secret is required")
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    try:
        expires_at = int(query["expires"][0])
        signature = str(query["sig"][0])
    except (KeyError, IndexError, ValueError) as exc:
        raise SignatureError("signed URL is missing expires/sig") from exc
    current = now if now is not None else time.time()
    if expires_at <= int(current):
        raise SignatureError("signed URL has expired")
    grant = ArtifactGrant(project_id, object_id, stream, sha256)
    expected = hmac.new(
        str(secret).encode("utf-8"), _payload(grant, expires_at), hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise SignatureError("signed URL signature mismatch")
