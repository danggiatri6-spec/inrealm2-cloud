"""Read-only report of old content-addressed blobs with no database references."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def digest_from_storage_key(key: str, *, prefix: str = "") -> str | None:
    """Return a digest only for the exact two-level sharded key layout."""
    normalized = key
    clean_prefix = prefix.strip("/")
    if clean_prefix:
        expected = clean_prefix + "/"
        if not normalized.startswith(expected):
            return None
        normalized = normalized[len(expected):]
    parts = normalized.split("/")
    if len(parts) != 3:
        return None
    first, second, digest = parts
    if (
        not _SHA256_RE.fullmatch(digest)
        or first != digest[:2]
        or second != digest[2:4]
    ):
        return None
    return digest


def find_orphan_candidates(
    objects: Iterable[dict],
    referenced_digests: set[str],
    *,
    older_than: datetime,
    prefix: str = "",
) -> tuple[list[dict], int]:
    """Return old, unreferenced content-addressed objects; never deletes anything."""
    if older_than.tzinfo is None:
        older_than = older_than.replace(tzinfo=timezone.utc)
    candidates: list[dict] = []
    unrecognized = 0
    for item in objects:
        digest = digest_from_storage_key(str(item["key"]), prefix=prefix)
        if digest is None:
            unrecognized += 1
            continue
        modified = item["last_modified"]
        if isinstance(modified, str):
            modified = datetime.fromisoformat(modified.replace("Z", "+00:00"))
        if modified.tzinfo is None:
            modified = modified.replace(tzinfo=timezone.utc)
        if modified >= older_than or digest in referenced_digests:
            continue
        candidates.append(
            {
                "sha256": digest,
                "key": str(item["key"]),
                "size_bytes": int(item["size"]),
                "last_modified": modified.astimezone(timezone.utc).isoformat(),
            }
        )
    candidates.sort(key=lambda row: row["sha256"])
    return candidates, unrecognized
