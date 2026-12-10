# Cloud Migration and Deployment Boundary

## Repository ownership

- `inrealm2-cloud` is the canonical home for server implementation, persistence, authentication, Scene Pack processing, asset delivery, and the SL region-presence gateway API.
- `inrealm2` remains the public client/protocol repository. It retains the Web Viewer, owner UI, public schemas/contracts, and client integration material until Cloud migration and client cutover are verified.
- Do not delete backend implementation from `inrealm2` until the acceptance gates below are satisfied.

## Runtime boundary

The Cloud service is an API service only. It does not package or serve the Web Viewer or owner UI. The API may redirect `/preview/{ticket}` to the separately hosted viewer using `INREALM_VIEWER_BASE_URL`.

The following origins have distinct purposes:

| Variable | Purpose |
|---|---|
| `INREALM_PUBLIC_BASE_URL` | Public HTTPS origin of the Cloud API; used for asset-grant URLs returned by preview bootstrap. |
| `INREALM_VIEWER_BASE_URL` | Public HTTPS origin of the independently hosted Web Viewer; used for SL visitor handoff and preview redirects. |
| `INREALM_CORS_ORIGINS` | Comma-separated exact browser origins allowed to call the API. Do not use wildcard origins with credentials. |
| `INREALM_OWNER_API_KEY` | Owner API credential. Required when `INREALM_ENV=production`. |
| `INREALM_ENV` | Set to `production` for deployed environments; defaults to `development`. |
| `INREALM_DATA_DIR` | Writable persistent data directory for local SQLite and content-addressed storage. |

Production deployments must use HTTPS, a strong unique owner credential, persistent storage, backups, and explicit CORS origins. Never commit production credentials or customer data.

## Migration inventory

Migrated from `inrealm2`:

- FastAPI application, routers, schemas, models, database and storage.
- Owner/gateway authentication helpers and rate-limit helper.
- Scene Pack library, JSON schema, example pack manifest and unit tests.
- Second Life LSL region gateway script and its API integration document.
- Local run/seed scripts and the existing Scene Pack GitHub Actions workflow.
- Shared API/data contracts.

The web client files are intentionally not migrated as backend code.

## Known limitations — not production-ready

This is a source migration baseline, not a production release. The following require remediation before public deployment:

1. Owner authentication is a single shared API key and maps all callers to one local owner identity; proper user identity, authorization, rotation and tenant isolation are not implemented.
2. SQLite is the current persistence implementation; production database selection, migrations, backup/restore and concurrency testing remain open.
3. Rate limiting is process-local and is not suitable for multiple Cloud instances.
4. Preview-ticket redemption/single-use semantics and visitor/gateway/region scope need explicit enforcement and tests; the current bootstrap handler marks a ticket redeemed but does not reject a previously redeemed ticket.
5. Upload handling, MIME validation, storage quotas, and full threat-model tests need a production audit.
6. CORS and URL origins must be configured for the actual deployed Viewer/API domains.
7. The Viewer must be changed to call the Cloud API origin explicitly and consume absolute asset-grant URLs.

## Acceptance gates before deleting backend code from `inrealm2`

- [ ] Cloud CI passes for all backend and Scene Pack tests.
- [ ] Cloud API starts independently without `web/viewer` or `web/owner` directories.
- [ ] Health, owner API, Scene CRUD, revisions, asset upload/delivery, gateway create/revoke, and SL presence handoff pass integration tests.
- [ ] Viewer uses configured HTTPS Cloud API base URL; no dependency on local FastAPI or same-origin relative API paths remains.
- [ ] LSL gateway uses the deployed HTTPS endpoint and a unique revocable gateway token.
- [ ] Persistent storage and database backup/restore are verified.
- [ ] Security audit closes the known limitations above or explicitly accepts documented residual risk.
- [ ] Cloud migration is merged and tagged; a rollback point exists.
- [ ] Only then remove migrated backend implementation from `inrealm2`, preserving public contracts, schemas, Viewer and client-facing examples.
