"""Runtime configuration for InRealm2 Cloud."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("INREALM_DATA_DIR", ROOT / "data"))
STORAGE_DIR = DATA_DIR / "storage"
DB_PATH = DATA_DIR / "inrealm2.db"

# Local development fallback only. Production deployments must set a strong secret.
OWNER_API_KEY = os.getenv("INREALM_OWNER_API_KEY", "dev-owner-key-change-me")

# Public origins: API base for generated asset URLs, and separate viewer base for handoff.
PUBLIC_BASE_URL = os.getenv("INREALM_PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
PUBLIC_VIEWER_BASE_URL = os.getenv("INREALM_VIEWER_BASE_URL", PUBLIC_BASE_URL).rstrip("/")

# Explicit origins are required when credentials are enabled; never combine wildcard CORS with credentials.
CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "INREALM_CORS_ORIGINS",
        "http://127.0.0.1:3000,http://localhost:3000",
    ).split(",")
    if origin.strip()
]

PREVIEW_TICKET_TTL = int(os.getenv("INREALM_PREVIEW_TICKET_TTL", "300"))
ASSET_GRANT_TTL = int(os.getenv("INREALM_ASSET_GRANT_TTL", "300"))
REGION_PRESENCE_RATE_PER_MINUTE = int(os.getenv("INREALM_PRESENCE_RATE", "30"))
MAX_ASSET_BYTES = 64 * 1024 * 1024

STORAGE_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)
