# Scene Pack v2 terrain and water contract

This contract adds Scene Pack v2 terrain/water revisions without changing the v1
`manifest.json` importer or revision API. Existing v1 manifests remain accepted.

## Documents and binary assets

A v2 pack contains these required root-relative paths:

- `scene.json`: `version: 2`, terrain dimensions/range and map paths, water document path, and sky/weather metadata.
- `water/water.json`: backward-compatible ocean fields plus the `ocean`, `lakes`, and `streams` collections.
- `terrain/heightmap.png`: 8-bit grayscale PNG, square 256x256 or 512x512.
- `terrain/splatmap.png`: 8-bit RGB PNG at the same resolution (R beach, G grass, B rock).

The JSON contracts are in `schemas/scene-pack-v2-scene.schema.json` and
`schemas/scene-pack-v2-water.schema.json`. V1 remains defined by
`schemas/scene-pack-v1.schema.json`.

## Cloud revision upload

`POST /api/v1/scenes/{scene_id}/terrain-water`

Authentication: Owner API key in `X-API-Key`.

Content type: `multipart/form-data` with required file fields:

- `scene_json` — the exact `scene.json` document.
- `water_json` — the exact `water/water.json` document.
- `heightmap` — grayscale 8-bit PNG.
- `splatmap` — RGB 8-bit PNG.

The endpoint validates both JSON documents, their dimensions and enumerated
values, and the PNG IHDR encodings before uploading. It stores the four files
as immutable content-addressed assets and creates a new revision using the
same compare-and-swap revision counter as the regular revision API. Additional
files listed in `scene.json.assets` must first be uploaded using
`PUT /api/v1/scenes/{scene_id}/assets/{asset_path}`.

The upload creates a pending Revision only. `Scene.current_revision` tracks
the latest uploaded revision; `Scene.approved_revision` tracks the version
that SL region presence and public preview are allowed to serve. Uploading a
new revision never changes the approved pointer. A published scene continues
serving its previous approved revision until an InRealm administrator approves
the new one.

## InRealm moderation

Production must configure a separate `INREALM_REVIEW_API_KEY` (at least 32
characters) before enabling moderation. If it is absent, review endpoints fail
closed with HTTP 503 while the rest of the Cloud API remains available. It is
not an Owner API Key or the provisioning credential and must never be given to
Imago clients.

- `GET /api/v1/admin/scenes/pending-revisions` — list latest unreviewed revisions.
- `GET /api/v1/admin/scenes/{scene_id}/revisions/{revision_number}/reviews` — retrieve the append-only decision history and rejection reasons.
- `POST /api/v1/admin/scenes/{scene_id}/revisions/{revision_number}/approve` — approve the latest pending revision and advance `approved_revision`.
- `POST /api/v1/admin/scenes/{scene_id}/revisions/{revision_number}/reject` — reject the latest pending revision; a non-empty reason is required and recorded.

These endpoints use `X-InRealm-Review-Key`. Owner API requests cannot change
`Scene.status`; only the review workflow can publish a Scene. A rejected
revision is immutable and cannot be re-reviewed; the creator must upload a
new revision. The review history is append-only.

For browser uploads, production deployment must include the exact Imago web
origin in `INREALM_CORS_ORIGINS`. The API permits `X-API-Key` and
`X-InRealm-Review-Key` headers and does not use cross-origin cookies.

## Revision representation

The revision record stores a versioned envelope:

```json
{
  "format": "inrealm-scene-pack",
  "formatVersion": 2,
  "scene": { "id": "scene_id", "title": "Scene title" },
  "sceneDocument": { "version": 2, "terrain": {}, "water": "water/water.json", "environment": {} },
  "waterDocument": { "ocean": {}, "lakes": [], "streams": [] }
}
```

This envelope is the cloud revision representation; offline v2 ZIP packs use
`scene.json` and `water/water.json` directly and do not require a synthetic
`manifest.json`. The shared importer/exporter supports both archive layouts.
