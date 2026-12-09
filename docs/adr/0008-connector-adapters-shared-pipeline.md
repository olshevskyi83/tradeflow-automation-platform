# ADR-0008 — Connector adapters feeding one normalization pipeline

- Status: Accepted (Engineering Phase 5)
- Date: 2026-12-08
- Deciders: Platform engineering
- Related: ADR-0001 (modular monolith), ADR-0007 (document extraction engines)

## Context

Phase 5 must ingest supplier catalogs from REST APIs, SFTP drop folders and manual
spreadsheet uploads. The business outcome is identical for every transport: validated
records reconciled against the internal catalog with price and lead-time history.

Implementing reconciliation per transport would duplicate the most defect-prone logic
(decimal comparison, price revision handling, duplication rules) and would let the
transports drift apart.

## Decision

Transports are implemented as adapters behind one shared pipeline:

1. A connector resolves configuration and credentials into an immutable `ConnectorSpec`.
2. The adapter retrieves bytes or records (`FetchResult`) using real protocol libraries:
   `httpx` for REST, `paramiko` for SFTP.
3. API responses are rendered into the same CSV contract the file parsers consume, so a
   single parser, normalizer, validator and reconciler serves every transport.
4. Staging, reconciliation, discrepancy detection and application live in
   `backend/app/integrations/{parsers,normalization,validation,reconciliation,apply}.py`
   and are transport-agnostic.

Transport code may not write to catalog tables directly; the only path to `product`,
`supplier_product` and `product_price` is `staging.approve_batch`.

## Consequences

- One place to fix reconciliation or decimal handling; transports stay thin.
- REST retrieval incurs a CSV serialization step (measured at 12–14 ms for 150 records),
  accepted in exchange for a single parser contract.
- A new transport (for example EDI) is added by implementing retrieval only.
- Connector-specific validation (schema, host key, size limits) stays inside the adapter,
  where the protocol semantics live.
