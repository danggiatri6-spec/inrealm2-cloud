# Cloud Migration and Deployment Boundary

## Repository ownership

- `inrealm2-cloud` is the canonical home for server implementation, persistence, authentication, Scene Pack processing, asset delivery, and the SL region-presence gateway API.
- `inrealm2` remains the public client/protocol repository. It retains the Web Viewer, owner UI, public schemas/contracts, and client integration material until Cloud migration and client cutover are verified.
- Do not delete backend implementation from `inrealm2` until the acceptance gates below are satisfied.

## Runtime boundary

The Cloud service is an API service only. It does not package or serve the Web Viewer or owner UI. The API redirects `/preview/{ticket}` to the separately hosted viewer using `INREALM_VIEWER_BASE_URL`.

| Variable | Purpose |
|---|---|
| `INREALM_PUBLIC_BASE_URL` | Public HTTPS origin of the Cloud API; used for asset-grant URLs returned by preview bootstrap. |
| `INREALM_VIEWER_BASE_URL` | Public HTTPS origin of the independently hosted Viewer; used for SL visitor handoff and preview redirects. |
| `INREALM_CORS_ORIGINS` | Comma-separated exact browser origins allowed to call the API. Do not use wildcard origins with credentials. |
| `INREALM_PROVISIONING_KEY` | Privileged server-side key for issuing and revoking owner credentials. Required in production; never expose to browsers. |
| `INREALM_REDIS_URL` | Redis connection URL for shared sliding-window rate limiting. Required in production. |
| `INREALM_ENV` | Set to `production` for deployed environments; defaults to `development`. |
| `INREALM_DATA_DIR` | Writable persistent data directory for local SQLite and content-addressed storage. |

Production deployments must use HTTPS for both public origins, a strong unique provisioning key, Redis with network access restricted to Cloud services, persistent storage, backups, and explicit CORS origins. Never commit production credentials or customer data.

## Owner credential model

Each owner has one or more independent API credentials. The database stores only a SHA-256 token hash, credential ID, owner ID, label, revocation state and timestamps. Owner API requests resolve the caller's `owner_id` from that credential; Scene, Gateway and Binding queries are scoped to this identity.

A privileged server-only `INREALM_PROVISIONING_KEY` protects:

- `POST /api/v1/admin/owners` — issue a new owner credential; raw API key is returned once.
- `POST /api/v1/admin/owners/{credential_id}/revoke` — revoke an individual credential.

The provisioning key must never be sent to a Viewer/browser or stored in client configuration. The legacy shared development key is accepted only outside production.

## Distributed rate limiting

SL region-presence requests use a Redis sorted-set sliding window with an atomic Lua script. All Cloud API instances share the same counter, and Redis failure returns HTTP 503 in production rather than silently disabling throttling. The process-local fallback exists only for development and tests.

## Migration inventory

Migrated from `inrealm2`:

- FastAPI application, routers, schemas, models, database and storage.
- Owner/gateway authentication helpers and rate-limit helper.
- Scene Pack library, JSON schema, example pack manifest and unit tests.
- Second Life LSL region gateway script and its API integration document.
- Local run/seed scripts and the existing GitHub Actions workflow.
- Shared API/data contracts.

The web client files are intentionally not migrated as backend code.

## Known limitations — not production-ready

This is a source migration baseline, not a production release. The following require remediation before public deployment:

1. Owner credentials now resolve to separate owner identities, but there is not yet an end-user login, email verification, OAuth/OIDC integration, or self-service credential rotation flow. Owner provisioning remains an operator action.
2. SQLite is the current persistence implementation; production database selection, schema migration tooling, backup/restore and concurrency testing remain open.
3. Redis-backed rate limiting is implemented, but Redis deployment, TLS/auth configuration, availability and load tests must be completed before production.
4. Preview-ticket single-use redemption now uses an atomic database update, but visitor/gateway/region scope, race behavior and replay rejection still need automated integration tests.
5. Upload handling, MIME validation, storage quotas, and full threat-model tests need a production audit.
6. CORS and URL origins must be configured for the actual deployed Viewer/API domains.
7. The Viewer must be changed to call the Cloud API origin explicitly and consume absolute asset-grant URLs.

## Acceptance gates before deleting backend code from `inrealm2`

- [ ] Cloud CI passes for all backend and Scene Pack tests.
- [ ] Cloud API starts independently without `web/viewer` or `web/owner` directories.
- [ ] Health, owner provisioning/auth/revocation, Scene CRUD, revisions, asset upload/delivery, gateway create/revoke, and SL presence handoff pass integration tests.
- [ ] Redis-backed rate-limit tests pass and production Redis connectivity/load tests are completed.
- [ ] Viewer uses configured HTTPS Cloud API base URL; no dependency on local FastAPI or same-origin relative API paths remains.
- [ ] LSL gateway uses the deployed HTTPS endpoint and a unique revocable gateway token.
- [ ] Persistent storage and database backup/restore are verified.
- [ ] Security audit closes the known limitations above or explicitly accepts documented residual risk.
- [ ] Cloud migration is merged and tagged; a rollback point exists.
- [ ] Only then remove migrated backend implementation from `inrealm2`, preserving public contracts, schemas, Viewer and client-facing examples.
