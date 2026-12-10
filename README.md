# InRealm2 Cloud

Cloud-side API and backend implementation for InRealm2.

## Status

The backend source has been imported to the `migration/backend-import` branch from `danggiatri6-spec/inrealm2`. This branch is a migration baseline, **not a production-ready deployment**. Review the migration notes before deploying.

## Responsibilities

- FastAPI Cloud API, owner/gateway authentication and persistence.
- Scene metadata, immutable revisions and asset storage/delivery.
- Scene Pack validation/import-export library and schema.
- Second Life region-presence gateway API and LSL integration.
- Shared protocol contracts, tests and operational scripts.

The Web Viewer and owner UI remain in the public `inrealm2` repository and are not served by this API.

## Local development

```bash
chmod +x scripts/run_local.sh
./scripts/run_local.sh
```

In another terminal:

```bash
source .venv/bin/activate
PYTHONPATH=$PWD python scripts/seed_demo.py
```

API docs: `http://127.0.0.1:8000/docs`  
Health: `http://127.0.0.1:8000/api/health`

The default owner key is a local-development placeholder only. Production mode refuses to start unless `INREALM_OWNER_API_KEY` is set. Do not deploy the development key.

## Cloud / Viewer configuration

- `INREALM_PUBLIC_BASE_URL`: public HTTPS Cloud API origin.
- `INREALM_VIEWER_BASE_URL`: separately hosted Viewer origin.
- `INREALM_CORS_ORIGINS`: comma-separated exact Viewer/browser origins.
- `INREALM_OWNER_API_KEY`: strong owner API credential.
- `INREALM_ENV=production`: enables production configuration checks.
- `INREALM_DATA_DIR`: persistent data directory.

See [Cloud Migration and Deployment Boundary](docs/operations/migration-and-deployment.md) for migration scope, deployment boundary, known limitations and deletion acceptance gates.
