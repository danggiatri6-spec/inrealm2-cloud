"""Simple in-memory rate limiter for local development."""
from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import HTTPException, status

from ..config import REGION_PRESENCE_RATE_PER_MINUTE

_buckets: dict[str, deque[float]] = defaultdict(deque)


def check_rate(key: str, limit: int = REGION_PRESENCE_RATE_PER_MINUTE, window_s: int = 60) -> None:
    now = time.time()
    q = _buckets[key]
    while q and now - q[0] > window_s:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limit exceeded")
    q.append(now)