# Ame No Me

Ontology-first platform: a living model of how an organisation works, which people and AI can act on.

## Layout

Add a top-level folder only when you have code for it:

- `ingest/` - landing-zone loaders and seed data scripts
- `pipelines/` - Dagster jobs and SQL transforms (Iceberg)
- `ontology/` - ontology API and Postgres schema
- `apps/` - user-facing apps
- `deploy/` - Docker Compose (local dev) and Kubernetes manifests

## How code gets in

1. Each thread works on its own branch and pushes there freely.
2. Open a pull request to `main` when the work is done.
3. CI must pass (secret scan now; tests as they are added).
4. The review thread checks the PR; nothing merges without the owner's OK.

Never commit secrets. AWS keys stay in `aws configure` on the owner's laptop, or in GitHub encrypted secrets for CI.
