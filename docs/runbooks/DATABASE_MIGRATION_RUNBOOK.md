# Database migrations

Alembic owns the physical schema. Application startup does not create, drop, or stamp tables. Set `TRADEFLOW_DATABASE_URL` through environment injection (or Compose), verify a backup and target database identity, then run `docker compose run --rm backend alembic current`, `... upgrade head`, and `... check`. The app readiness endpoint expects revision `0001_core_foundation`; revision changes require updating that gate in the same commit.

For new revisions, change SQLAlchemy models, run `alembic revision --autogenerate -m ...`, review every operation, and verify empty upgrade, populated upgrade/data preservation, downgrade/re-upgrade in a **disposable** database, and `alembic check`. Do not run destructive downgrade on the persistent development or client database. The initial local disposable `tradeflow_test` roundtrip is recorded in `evidence/deployment-logs/phase-02-migration-roundtrip.txt`; model/schema drift check passed.

The Docker volume is persistent. If credentials or initialization script change after first boot, initialization will **not** rerun. Migrate roles/databases deliberately; do not delete the volume as a routine repair. A failed migration leaves readiness 503 until fixed. Capture command, UTC time, revision, target database class, exit code, and sanitized logs for evidence.
