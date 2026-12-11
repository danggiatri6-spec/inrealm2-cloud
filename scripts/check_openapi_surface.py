#!/usr/bin/env python3
"""Validate that the generated OpenAPI document retains the Viewer/Owner API surface."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REQUIRED_OPERATIONS = {
    "/api/v1/admin/owners": {"post"},
    "/api/v1/admin/owners/{credential_id}/revoke": {"post"},
    "/api/v1/scenes": {"get", "post"},
    "/api/v1/scenes/{scene_id}": {"get", "patch"},
    "/api/v1/scenes/{scene_id}/duplicate": {"post"},
    "/api/v1/scenes/{scene_id}/assets/{asset_path}": {"put"},
    "/api/v1/scenes/{scene_id}/revisions": {"post"},
    "/api/v1/scenes/{scene_id}/revisions/{revision_number}": {"get"},
    "/api/v1/gateways": {"get", "post"},
    "/api/v1/gateways/{gateway_id}/revoke": {"post"},
    "/api/v1/bindings": {"get", "post"},
    "/api/v1/sl/region-presence": {"post"},
    "/api/v1/preview/{ticket}": {"get"},
    "/api/v1/delivery/assets/{grant}": {"get"},
    "/api/health/live": {"get"},
    "/api/health/ready": {"get"},
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("openapi_json", type=Path)
    args = parser.parse_args()

    try:
        document = json.loads(args.openapi_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Cannot read OpenAPI JSON: {exc}", file=sys.stderr)
        return 2

    if not str(document.get("openapi", "")).startswith("3."):
        print("Expected an OpenAPI 3.x document", file=sys.stderr)
        return 1
    if document.get("info", {}).get("title") != "InRealm2 Cloud API":
        print("Unexpected OpenAPI API title", file=sys.stderr)
        return 1

    paths = document.get("paths", {})
    missing = []
    for path, methods in REQUIRED_OPERATIONS.items():
        actual = {method.lower() for method in paths.get(path, {})}
        for method in sorted(methods - actual):
            missing.append(f"{method.upper()} {path}")

    if missing:
        print("Required API operations missing from OpenAPI:", file=sys.stderr)
        for operation in missing:
            print(f"  - {operation}", file=sys.stderr)
        return 1

    print(f"OpenAPI surface check passed ({len(REQUIRED_OPERATIONS)} required paths).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
