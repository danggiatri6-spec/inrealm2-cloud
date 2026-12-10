# InRealm2 Cloud

Cloud-side backend for InRealm2. This repository is the canonical home for server implementation, persistence, authentication, asset delivery, Scene Pack processing, and Second Life region gateway services.

## Migration status

Initial repository bootstrap. Backend source migration from `danggiatri6-spec/inrealm2` is in progress; do not treat this repository as production-ready until the migration checklist and CI checks pass.

## Security

This repository is currently public by project decision. Never commit production credentials, API tokens, private signing keys, database passwords, customer data, or private commercial assets. Local development credentials must be documented as placeholders only and must be rotated before deployment.

## Architecture boundary

- `backend/`: FastAPI service and persistence layer.
- `packages/scene_pack/`: validated Scene Pack processing library.
- `integrations/secondlife/`: Second Life region gateway integration.
- `schemas/` and `docs/contracts/`: public protocol and data contracts shared with clients.
- `scripts/`: local development and maintenance utilities.
- `tests/`: backend and package tests.

The public `inrealm2` repository will retain client-facing code and public contracts after the migration is verified.