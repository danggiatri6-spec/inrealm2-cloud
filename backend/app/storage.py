"""Content-addressed local filesystem storage."""
from __future__ import annotations

import hashlib
from pathlib import Path

from .config import MAX_ASSET_BYTES, STORAGE_DIR


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def storage_path(sha256: str) -> Path:
    # Two-level sharding: ab/cd/<fullhash>
    return STORAGE_DIR / sha256[:2] / sha256[2:4] / sha256


def put_bytes(data: bytes) -> str:
    if len(data) > MAX_ASSET_BYTES:
        raise ValueError(f"Asset exceeds {MAX_ASSET_BYTES} byte limit")
    digest = sha256_bytes(data)
    path = storage_path(digest)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return digest


def get_bytes(sha256: str) -> bytes | None:
    path = storage_path(sha256)
    if not path.is_file():
        return None
    return path.read_bytes()


def exists(sha256: str) -> bool:
    return storage_path(sha256).is_file()