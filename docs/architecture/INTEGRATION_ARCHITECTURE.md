# Integration architecture — proposed

Supplier REST uses HTTPX with explicit timeouts, pagination, schema validation, bounded retries, and idempotency keys. Supplier SFTP uses Paramiko with host-key pinning, atomic fetch/archive semantics, file hashes, and duplicate detection. ERP adapter maps canonical purchase orders and status events to client schemas. Carrier adapters normalize webhook and polling payloads. Currency provider stores source, publication timestamp, effective date, pair, and rate; never silently use stale rates.

All connectors use the same flow: receive raw payload, validate authentication and shape, persist receipt/hash, normalize, apply idempotent domain command, emit audit event, then acknowledge. On transient failures retry with jitter; on permanent schema/auth failures quarantine and alert. Simulators will expose real REST, SFTP, webhook, and SMTP protocols and support delay, malformed payload, duplicates, auth failure, and timeout modes. Live integration requires approved credentials, signed contracts, sandbox access, and client confirmation. See `docs/specifications/INTEGRATION_CONTRACTS.md`.

## Phase 1 contract refinement

The reference protocol endpoints, field schemas, JSON examples, SFTP conventions, webhook security, retry and conflict rules are now specified in [`INTEGRATION_PROCESS_SPECIFICATION.md`](../business-analysis/INTEGRATION_PROCESS_SPECIFICATION.md) and [`contracts/`](../specifications/contracts/). These are internally designed canonical envelopes, not third-party API confirmations. Actual quotas, authentication and field mappings remain client/partner dependencies.
