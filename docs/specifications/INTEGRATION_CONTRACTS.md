# Integration contracts — Phase 1 reference baseline

The canonical process and protocol specification is [`docs/business-analysis/INTEGRATION_PROCESS_SPECIFICATION.md`](../business-analysis/INTEGRATION_PROCESS_SPECIFICATION.md). Seven draft JSON Schemas and matching synthetic examples are stored in `contracts/`. They are internally designed reference envelopes, not confirmed supplier, ERP, carrier, FX, or SMTP specifications. Actual endpoint schemas, auth, quotas, field authority, and SLAs remain open client decisions C-003, C-006, C-007, C-008, C-010.

Adapters must validate input at the boundary, persist source provenance, use scoped idempotency keys, distinguish transient from permanent failures, and produce structured audit events. Protocol simulators will be implemented in later phases; no live integration exists in Phase 1.
