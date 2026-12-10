"""Runtime configuration for local development."""
from __future__ import annotations

import os
from pathlib import Path

# Project root (…/inrealm2)
ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("INREALM_DATA_DIR", ROOT / "data"))
STORAGE_DIR = DATA_DIR / "storage"
DB_PATH = DATA_DIR / "inrealm2.db"

# Owner API key for local use (change in production)
OWNER_API_KEY = os.getenv("INREALM_OWNER_API_KEY", "dev-owner-key-change-me")

# Public base URL used when minting preview links
PUBLIC_BASE_URL = os.getenv("INREALM_PUBLIC_BASE_URL", "http://127.0.0.1:8000")

# Ticket / grant lifetimes (seconds)
PREVIEW_TICKET_TTL = int(os.getenv("INREALM_PREVIEW_TICKET_TTL", "300"))
ASSET_GRANT_TTL = int(os.getenv("INREALM_ASSET_GRANT_TTL", "300"))

# Rate limits (simple in-memory for local)
REGION_PRESENCE_RATE_PER_MINUTE = int(os.getenv("INREALM_PRESENCE_RATE", "30"))

# Asset limits (aligned with Scene Pack v1)
MAX_ASSET_BYTES = 64 * 1024 * 1024

STORAGE_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)