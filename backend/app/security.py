"""Token hashing and simple auth helpers."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from .config import OWNER_API_KEY
from .database import get_db
from .models import GatewayCredential


def new_opaque_id(prefix: str = "", nbytes: int = 16) -> str:
    token = secrets.token_urlsafe(nbytes)
    return f"{prefix}{token}" if prefix else token


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def verify_token(raw: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_token(raw), expected_hash)


def require_owner(
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> str:
    """Local owner auth: Bearer <OWNER_API_KEY> or X-API-Key header."""
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_api_key:
        token = x_api_key.strip()
    if not token or not hmac.compare_digest(token, OWNER_API_KEY):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid owner credentials")
    return "local-owner"


def resolve_gateway(
    x_inrealm_gateway: Annotated[str | None, Header(alias="X-InRealm-Gateway")] = None,
    db: Session = Depends(get_db),
) -> GatewayCredential:
    if not x_inrealm_gateway:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing gateway credential")
    token_hash = hash_token(x_inrealm_gateway)
    gateway = db.query(GatewayCredential).filter(GatewayCredential.token_hash == token_hash).one_or_none()
    if gateway is None or gateway.revoked:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked gateway credential")
    return gateway