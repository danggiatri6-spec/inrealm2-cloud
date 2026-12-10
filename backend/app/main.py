"""InRealm2 Cloud API entrypoint."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

# Allow importing packages.scene_pack from the repository root.
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from .config import CORS_ALLOWED_ORIGINS, PUBLIC_VIEWER_BASE_URL
from .database import init_db
from .routers import gateways, preview, scenes, sl
from .schemas import ErrorBody, ErrorEnvelope

app = FastAPI(title="InRealm2 Cloud API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-InRealm-Gateway"],
)

app.include_router(scenes.router)
app.include_router(gateways.router)
app.include_router(sl.router)
app.include_router(preview.router)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    from fastapi import HTTPException as FastAPIHTTPException
    from fastapi.exception_handlers import http_exception_handler

    if isinstance(exc, FastAPIHTTPException):
        return await http_exception_handler(request, exc)
    return JSONResponse(
        status_code=500,
        content=ErrorEnvelope(
            error=ErrorBody(code="internal_error", message="Temporary server failure")
        ).model_dump(),
    )


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "inrealm2-cloud"}


@app.get("/preview/{ticket}", include_in_schema=False)
def preview_redirect(ticket: str):
    """Redirect visitors to the separately hosted web viewer; this API serves no UI assets."""
    target = f"{PUBLIC_VIEWER_BASE_URL.rstrip('/')}/preview/{ticket}"
    return RedirectResponse(url=target, status_code=307)


@app.get("/")
def root():
    return {
        "name": "InRealm2 Cloud API",
        "docs": "/docs",
        "health": "/api/health",
        "viewer": "separately hosted client",
    }
