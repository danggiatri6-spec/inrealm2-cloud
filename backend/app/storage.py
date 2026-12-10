"""Content-addressed asset storage with local and private S3-compatible backends."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .config import (
    MAX_ASSET_BYTES,
    S3_BUCKET,
    S3_ENDPOINT_URL,
    S3_PREFIX,
    S3_REGION,
    STORAGE_BACKEND,
    STORAGE_DIR,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_s3_client = None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_digest(sha256: str) -> None:
    if not _SHA256_RE.fullmatch(sha256):
        raise ValueError("Invalid SHA-256 digest")


def storage_path(sha256: str) -> Path:
    _validate_digest(sha256)
    # Two-level sharding: ab/cd/<fullhash>
    return STORAGE_DIR / sha256[:2] / sha256[2:4] / sha256


def storage_key(sha256: str) -> str:
    _validate_digest(sha256)
    suffix = f"{sha256[:2]}/{sha256[2:4]}/{sha256}"
    return f"{S3_PREFIX}/{suffix}" if S3_PREFIX else suffix


def _get_s3_client():
    global _s3_client
    if _s3_client is None:
        import boto3

        _s3_client = boto3.client(
            "s3",
            region_name=S3_REGION,
            endpoint_url=S3_ENDPOINT_URL,
        )
    return _s3_client


def put_bytes(data: bytes) -> str:
    if len(data) > MAX_ASSET_BYTES:
        raise ValueError(f"Asset exceeds {MAX_ASSET_BYTES} byte limit")
    digest = sha256_bytes(data)

    if STORAGE_BACKEND == "s3":
        _get_s3_client().put_object(
            Bucket=S3_BUCKET,
            Key=storage_key(digest),
            Body=data,
            Metadata={"sha256": digest},
        )
        return digest

    path = storage_path(digest)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return digest


def get_bytes(sha256: str) -> bytes | None:
    _validate_digest(sha256)
    if STORAGE_BACKEND == "s3":
        from botocore.exceptions import ClientError

        try:
            response = _get_s3_client().get_object(Bucket=S3_BUCKET, Key=storage_key(sha256))
            body = response["Body"]
            try:
                data = body.read(MAX_ASSET_BYTES + 1)
            finally:
                body.close()
            if len(data) > MAX_ASSET_BYTES:
                raise ValueError("Stored asset exceeds configured size limit")
            if sha256_bytes(data) != sha256:
                raise ValueError("Stored asset failed SHA-256 integrity check")
            return data
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"NoSuchKey", "404", "NotFound"}:
                return None
            raise

    path = storage_path(sha256)
    if not path.is_file():
        return None
    if path.stat().st_size > MAX_ASSET_BYTES:
        raise ValueError("Stored asset exceeds configured size limit")
    data = path.read_bytes()
    if sha256_bytes(data) != sha256:
        raise ValueError("Stored asset failed SHA-256 integrity check")
    return data


def exists(sha256: str) -> bool:
    _validate_digest(sha256)
    if STORAGE_BACKEND == "s3":
        from botocore.exceptions import ClientError

        try:
            _get_s3_client().head_object(Bucket=S3_BUCKET, Key=storage_key(sha256))
            return True
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"NoSuchKey", "404", "NotFound"}:
                return False
            raise

    return storage_path(sha256).is_file()
