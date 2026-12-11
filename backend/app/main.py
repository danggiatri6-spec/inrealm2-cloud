"""InRealm2 Cloud API entrypoint."""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.openapi.utils import get_openapi
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from .config import CORS_ALLOWED_ORIGINS, PUBLIC_VIEWER_BASE_URL, REDIS_URL
from .database import engine, init_db
from .routers import gateways, owners, preview, scenes, sl
from .schemas import ErrorBody, ErrorEnvelope
from .services.rate_limit import _get_redis
from .services.digest_lock import DigestLockUnavailable

app = FastAPI(title="InRealm2 Cloud API", version="1.0.0")


def _openapi_with_auth_schemes() -> dict:
    """Publish the real credential alternatives as OpenAPI security requirements."""
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
    schema.setdefault("components", {}).setdefault("securitySchemes", {}).update(
        {
            "OwnerApiKey": {
                "type": "apiKey",
                "in": "header",
                "name": "X-API-Key",
                "description": "Owner API key.",
            },
            "OwnerBearer": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "opaque",
                "description": "Owner API key supplied as a Bearer token.",
            },
            "ProvisioningKey": {
                "type": "apiKey",
                "in": "header",
                "name": "X-InRealm-Provisioning-Key",
                "description": "Privileged provisioning credential; server-side use only.",
            },
            "GatewayToken": {
                "type": "apiKey",
                "in": "header",
                "name": "X-InRealm-Gateway",
                "description": "SL region gateway credential.",
            },
        }
    )

    for path, path_item in schema.get("paths", {}).items():
        for method, operation in path_item.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue

            security = None
            if path.startswith("/api/v1/admin/owners"):
                security = [{"ProvisioningKey": []}]
            elif path == "/api/v1/sl/region-presence":
                security = [{"GatewayToken": []}]
            elif (
                path.startswith("/api/v1/scenes")
                or path.startswith("/api/v1/gateways")
                or path.startswith("/api/v1/bindings")
            ):
                # OpenAPI list entries are alternatives (OR), not cumulative (AND).
                security = [{"OwnerApiKey": []}, {"OwnerBearer": []}]

            if security is not None:
                operation["security"] = security
                operation["parameters"] = [
                    parameter
                    for parameter in operation.get("parameters", [])
                    if not (
                        parameter.get("in") == "header"
                        and parameter.get("name", "").lower()
                        in {
                            "authorization",
                            "x-api-key",
                            "x-inrealm-provisioning-key",
                            "x-inrealm-gateway",
                        }
                    )
                ]

    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = _openapi_with_auth_schemes

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    # Viewer uses explicit API headers, not cross-origin cookies.
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-API-Key",
        "X-InRealm-Gateway",
        "X-InRealm-Provisioning-Key",
    ],
)

app.include_router(owners.router)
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


@app.exception_handler(DigestLockUnavailable)
async def digest_lock_unavailable(request: Request, exc: DigestLockUnavailable):
    return JSONResponse(
        status_code=503,
        headers={"Retry-After": "1"},
        content=ErrorEnvelope(
            error=ErrorBody(
                code="digest_lock_unavailable",
                message="Asset is busy; retry the request shortly",
            )
        ).model_dump(),
    )


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/api/health/live")
@app.get("/api/health")
def health_live() -> dict:
    """Liveness only: confirms the API process can answer requests."""
    return {"status": "ok", "service": "inrealm2-cloud"}


@app.get("/api/health/ready")
def health_ready() -> dict:
    """Readiness: verify the database and configured distributed limiter."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Database is unavailable",
        ) from exc

    checks = {"database": "ok"}
    if REDIS_URL:
        try:
            client = _get_redis()
            if client is None or not client.ping():
                raise RuntimeError("Redis ping did not succeed")
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Rate limiting service is unavailable",
            ) from exc
        checks["redis"] = "ok"
    else:
        checks["redis"] = "not_configured"

    return {"status": "ready", "service": "inrealm2-cloud", "checks": checks}


@app.get("/preview/{ticket}", include_in_schema=False)
def preview_redirect(ticket: str):
    return RedirectResponse(url=f"{PUBLIC_VIEWER_BASE_URL}/preview/{ticket}", status_code=307)


@app.get("/")
def root():
    return {
        "name": "InRealm2 Cloud API",
        "docs": "/docs",
        "health": "/api/health",
        "readiness": "/api/health/ready",
        "viewer": "separately hosted client",
    }
