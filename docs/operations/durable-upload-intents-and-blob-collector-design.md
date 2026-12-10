# Durable upload intents and safe blob collection

Status: design only; **not implemented**. The current upload path still registers quota/Asset rows in a transaction, writes the content-addressed object, then commits. A process crash or commit failure after the object write can leave an unreferenced object. The read-only orphan audit and manual recovery runbook remain the only supported recovery controls.

This document specifies the minimum safe design before adding an automated collector. It deliberately does not authorize deletion of any existing object.

## Invariants

1. A blob is live if it is referenced by either `assets.sha256` or `revision_assets.sha256`. Both tables must be checked; historical revision references are immutable and remain live even when the current Scene asset mapping changes.
2. An active upload intent is a temporary live reference. A collector must not delete a digest while any non-expired intent for that digest exists.
3. Every operation that can create a new reference to a digest and every operation that can delete its object must participate in the same digest-scoped coordination primitive.
4. The object key is derived from a validated SHA-256 digest. The collector must verify the key layout and, where practical, verify object bytes/hash before deletion.
5. Upload failures must never perform best-effort object deletion. A digest may be shared by multiple Owners and Scenes.
6. The collector is disabled by default. It must be explicitly enabled only after migrations, concurrency tests, and operational safeguards are deployed.

## Upload-intent state machine

Proposed durable table: `blob_upload_intents`.

Minimum fields:

- `id`: opaque primary key.
- `sha256`: validated 64-character lowercase digest, indexed.
- `owner_id`, `scene_id`, `asset_path`: upload scope.
- `size_bytes`, `media_type`: validated metadata.
- `state`: `pending`, `stored`, `committed`, or `failed`.
- `created_at`, `updated_at`, `expires_at`.
- Optional `failure_code` for operational diagnosis; never store raw credentials or uploaded content.

Allowed transitions:

- `pending -> stored`: object write completed and verified.
- `stored -> committed`: Asset row, owner quota ledger, and intent state committed in one database transaction.
- `pending|stored -> failed`: explicit terminal failure after the request has stopped; retain the row for a bounded diagnostic period.
- A retry may create a new intent for the same digest. Do not revive an expired intent without re-establishing the digest lock.

`committed` intents may be pruned after a short retention period. `failed` and expired intents may be pruned only after the collector has made its decision under the digest lock.

## Required upload protocol

1. Validate request size, media type, logical asset path, and calculate SHA-256 before any object-store write.
2. Acquire a **dedicated PostgreSQL session-level advisory lock** derived from the digest. Keep the exact database connection checked out until the operation finishes. Do not acquire the lock through a short-lived ORM transaction that commits and returns the connection to the pool.
3. With the digest lock held, create and commit a `pending` intent using a durable DB transaction. If this fails, do not write the object.
4. Write the content-addressed object and verify the storage result (including hash/size where supported). Then update the intent to `stored`.
5. In one DB transaction, perform the existing owner quota registration and Asset insertion, and transition the intent to `committed`. The quota ledger and Asset row must remain atomic.
6. Release the advisory lock in a `finally` block, then return the response. If the process crashes, PostgreSQL releases the session lock automatically; the durable intent remains for recovery.

The lock connection must not be returned to the pool while the advisory lock is held. Set a bounded lock wait/statement timeout and return a retryable service error rather than allowing unbounded request queues.

## Required collector protocol

For each candidate digest:

1. Acquire the exact same dedicated PostgreSQL digest lock used by uploaders.
2. Re-read the intent rows and both reference tables **after acquiring the lock**.
3. Skip the digest if any `assets.sha256` reference exists, any `revision_assets.sha256` reference exists, or any unexpired `pending|stored` intent exists.
4. Require the candidate intent to be terminal/expired and older than a configurable grace period. The grace period must exceed the maximum request duration and account for operational recovery windows.
5. Re-check storage key layout, object size, and digest metadata. Record the candidate and decision before deletion.
6. Delete only the exact content-addressed key while still holding the digest lock. Make deletion idempotent; record success/failure and preserve an audit trail.
7. Release the lock. A crash after deletion but before recording completion must be safe to retry.

The collector must not rely on a prior orphan-audit report as authorization. It must re-check live references while holding the shared lock immediately before deletion.

## Concurrency and crash tests required before enablement

- Two simultaneous uploads of the same digest by the same Owner.
- Two simultaneous uploads of the same digest by different Owners.
- Upload racing with collection: collector waits or skips; it must never delete an object that the upload subsequently references.
- Collector racing with a revision publish that creates a `revision_assets` reference.
- Crash after intent commit but before object write.
- Crash after object write but before marking `stored`.
- DB failure after object write but before Asset/quota commit.
- Crash after Asset/quota commit but before response delivery.
- Collector crash after object deletion but before audit completion.
- Advisory-lock timeout and database connection loss release behavior.
- SQLite/unit-test behavior must not be mistaken for PostgreSQL lock correctness; lock-race tests must run against PostgreSQL in CI.

## Rollout and operational controls

- Ship schema and upload protocol before shipping any deletion code.
- Initially deploy the collector in report-only mode. Compare decisions against the existing read-only orphan audit.
- Require an explicit feature flag, dry-run default, bounded batch size, metrics, structured audit logs, and alerting.
- Keep automated deletion disabled until PostgreSQL race tests and a staging recovery drill pass.
- Never configure object-store lifecycle expiration on the content-addressed prefix.
- Keep the existing manual recovery runbook as the fallback. If writes cannot be paused and the automated lock-aware collector is not deployed, do not manually delete candidates.

## Current implementation status

The current code does **not** have an upload-intent model, a digest-scoped writer/collector lock, or an automated collector. The existing upload ordering is `register_asset() -> storage.put_bytes() -> db.commit()`; this avoids quota-rejected writes but cannot make the database and object store one atomic transaction. This design is a prerequisite for a future implementation, not a claim that the failure window is already closed.
