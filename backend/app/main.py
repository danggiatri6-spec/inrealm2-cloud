"""InRealm2 local backend entrypoint."""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

# Allow importing packages.scene_pack from repo root
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from .database import init_db
from .routers import gateways, preview, scenes, sl
from .schemas import ErrorBody, ErrorEnvelope

app = FastAPI(title="InRealm2", version="0.1.0-local")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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
    # Keep contract-ish error envelope for unexpected failures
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
    return {"status": "ok", "service": "inrealm2"}


# Static assets
VIEWER_DIR = ROOT / "web" / "viewer"
OWNER_DIR = ROOT / "web" / "owner"
if VIEWER_DIR.is_dir():
    app.mount("/static/viewer", StaticFiles(directory=str(VIEWER_DIR)), name="viewer_static")
if OWNER_DIR.is_dir():
    app.mount("/owner", StaticFiles(directory=str(OWNER_DIR), html=True), name="owner_ui")


@app.get("/preview/{ticket}")
def preview_page(ticket: str):
    """Serve the Three.js viewer shell. Bootstrap JSON is at GET /api/v1/preview/{ticket}."""
    index = VIEWER_DIR / "index.html"
    if not index.is_file():
        return JSONResponse({"error": "viewer not built"}, status_code=503)
    return FileResponse(index)


@app.get("/")
def root():
    return {
        "name": "InRealm2",
        "docs": "/docs",
        "health": "/api/health",
        "owner_ui": "/owner/",
        "viewer": "/preview/<ticket>",
    }