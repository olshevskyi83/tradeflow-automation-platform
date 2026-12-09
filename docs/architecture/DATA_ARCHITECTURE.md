# Data architecture — Phase 1 reference design

**Status:** Conceptual design only; no database schema or migration exists. The canonical entity inventory is [`DOMAIN_MODEL.md`](../business-analysis/DOMAIN_MODEL.md) and [`DATA_DICTIONARY.md`](../specifications/DATA_DICTIONARY.md).

![Core domain flow](../business-analysis/diagrams/domain_flow.svg)

The full preliminary ER source and export are `docs/business-analysis/diagrams/domain_er.mmd` and `domain_er.svg`.

PostgreSQL is the planned transactional source of truth. Use organization-scoped UUIDs, Decimal money and quantities, UTC event and receipt timestamps, versioned business records, immutable original document object keys, unique external receipt/idempotency keys, and append-only audit entries. Separate extraction raw values from human corrections. Keep external identifiers as mappings, never primary keys. Determine actual cardinalities, indexes, tenancy, retention and cascading after client confirmation in Phase 2.
