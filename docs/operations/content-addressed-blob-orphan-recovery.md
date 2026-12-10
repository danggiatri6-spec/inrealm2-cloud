# Content-addressed blob orphan recovery

## Scope

This runbook covers objects left in private object storage when an upload writes a
content-addressed blob successfully but the surrounding database transaction does
not commit. The upload flow currently registers the logical Asset and owner quota
inside a database transaction, writes the blob, and commits the transaction last.
A failed commit can therefore leave an object with no committed Asset row.

The same SHA-256 object can be referenced by multiple Scenes and multiple Owners.
An upload exception is not proof that the object is unreferenced.

## Safety rules

- Never delete a blob from an upload request's exception handler.
- Never infer that a blob is unused from the absence of one Scene/path reference.
- Treat both `assets.sha256` and immutable `revision_assets.sha256` as live
  references. Check across every owner and every Scene.
- Keep the orphan audit read-only. Its report is a candidate list, not deletion
  authorization.
- Do not enable bucket lifecycle expiration on the content-addressed prefix.
- Preserve object versioning/backup policy independently of application cleanup.

## Current safe operating procedure

1. Run `python scripts/audit_orphan_blobs.py` against the production database and
   the configured private object store. Save the timestamped JSON report.
2. Wait through an operational grace period of at least 7 days. Re-run the audit
   and compare candidates. A blob must remain unreferenced in both reports.
3. For each candidate, verify its SHA-256 key and object metadata/size. Confirm
   there is no active upload or deployment migration in progress.
4. Before deletion, pause asset uploads (or otherwise establish a maintenance
   window that prevents a concurrent upload from creating a reference to the
   same digest). Re-run the read-only audit while writes are paused.
5. Delete only individually reviewed candidate keys using the storage provider's
   administrative tooling. Do not bulk-delete by prefix. Record the digest, size,
   bucket/key, audit timestamps, operator, and deletion result.
6. Resume uploads and retain the audit reports and deletion log with the backup
   records.

If uploads cannot be paused, do not delete candidates. Escalate for a future
digest-level coordination mechanism that serializes object creation/reference
registration with garbage collection.

## Why the maintenance window matters

A read-only reference scan alone is subject to a race: after the scan observes no
database reference, a concurrent upload can register the digest and rely on the
already-existing object. Deleting that object after the scan would break the new
reference. The current implementation does not yet provide a database-backed
digest lock shared by upload writers and a garbage collector, nor a durable upload
intent state machine. Therefore automated deletion is intentionally unsupported.

## Future implementation requirements

A production-grade collector must not be implemented as a simple
`list objects → query references → delete` loop. It needs all of the following:

- A durable upload-intent record committed before writing the object, with explicit
  pending, stored, committed, and failed/retryable states and timestamps.
- A digest-scoped coordination primitive used by every upload/reference writer
  and the collector. PostgreSQL advisory locks or a dedicated digest-lock row
  are candidates; lock lifetime and transaction boundaries must be specified.
- A collector that obtains the same digest lock, checks all Asset and
  RevisionAsset references plus non-expired upload intents, and only then marks
  a candidate eligible for deletion.
- A grace period and idempotent recovery for process crashes at every state
  transition.
- Tests for concurrent same-digest uploads from different owners, collector vs
  upload races, object-store success followed by DB failure, retry after process
  crash, and immutable revision references.
- Provider-specific deletion/versioning behavior and audit logging.

Until those conditions and concurrency tests exist, the read-only audit plus
manual maintenance-window procedure is the supported recovery path.
