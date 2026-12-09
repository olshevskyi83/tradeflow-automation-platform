# ADR 0004 — PostgreSQL tenant keys and migration ownership

**Status:** Accepted for local Phase 2 implementation, subject to client policy review.

Use PostgreSQL 17, SQLAlchemy 2.0 models, and Alembic revisions. The application never creates tables on startup. A single physical schema contains organization-scoped rows; composite foreign keys guard tenant relationships. Application queries enforce row visibility. PostgreSQL RLS remains unconfigured because the current single-client deployment and privilege model have not been hardened for tenant-hostile direct database access. A later RLS decision must consider app role ownership, `FORCE ROW LEVEL SECURITY`, connection-pool tenant context, migration role, and test coverage.

The initial 19 tables represent behavior implemented now or durable metadata with a defined future use. Procurement, document, shipment, reconciliation, and reporting entities stay conceptual until their workflows are implemented. Migrations run explicitly and are tested in a separate disposable database. Commercial rows use soft deactivation; audit has no ordinary delete API. UUIDv4, Decimal precision, UTC timestamps, and restricted deletion are schema conventions.
