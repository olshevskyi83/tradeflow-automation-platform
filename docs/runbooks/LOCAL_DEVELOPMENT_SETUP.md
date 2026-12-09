# Local Phase 2 setup

Requirements: Docker Engine/Compose, Python 3.12–3.14, and optional `uv` for host lint/docs. The local Compose stack contains PostgreSQL 17, FastAPI, and the Phase 0 React shell. PostgreSQL has a named volume and no published host port. Use only a disposable local environment; no client data is required.

1. Copy `.env.example` to `.env` and replace both database passwords with independently generated high-entropy values. `.env` is ignored by Git. Never place passwords in shell history or evidence logs.
2. `make infra-up` starts PostgreSQL. Verify `docker compose ps` shows `healthy`. The first boot creates a limited application login and UTF-8 `tradeflow` database using `infrastructure/postgres/init-app.sh`. Initialization runs only for an empty named volume; it does not recreate existing data.
3. `make migrate` applies Alembic `0001_core_foundation` explicitly. `docker compose run --rm backend alembic current` should show the revision. No app startup migration occurs.
4. `docker compose up -d --build backend frontend` starts the API and React shell. Readiness is 200 only after database connectivity and revision check; liveness only checks process availability. Swagger at `http://127.0.0.1:3021/docs` is enabled in Compose development configuration. The frontend is at port 3020.
5. `make bootstrap ORG_KEY=... ORG_NAME='...' ADMIN_EMAIL=...` prompts for an administrator password; no default password is committed. See [bootstrap](ADMINISTRATOR_BOOTSTRAP.md).
6. To seed fictional data, set `TRADEFLOW_SEED_ENABLED=true` only for `make seed` in an isolated development database. The command refuses production and existing synthetic organization keys. It does not expose reusable seed credentials.
7. `make backend-lint`, `make backend-unit`, `make frontend-check`, and `make compose-check` are host checks. Create a separate `tradeflow_test` PostgreSQL database owned by the app role before `make backend-test` or `make backend-integration`; the tests require a URL ending in `/tradeflow_test` and roll back per test. Do not point them at the persistent development database.
8. `make openapi-export` and `make schema-export` refresh versioned documentation/evidence. `make infra-down` stops containers but preserves the named volume.

The Compose app credentials are separate from PostgreSQL's administrative password. The app role owns its own database for migrations; it is not a read-only/RLS-restricted runtime role. Runtime/migration privilege separation and secrets injection require deployment design in a later infrastructure phase.
