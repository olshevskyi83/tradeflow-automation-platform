# ADR-0010 — Reference integration simulators instead of live supplier accounts

- Status: Accepted (Engineering Phase 5)
- Date: 2026-12-08
- Deciders: Platform engineering, delivery management
- Related: ADR-0003 (reference workflow authority), TD-008

## Context

Supplier connectors must be verified against real protocol behaviour: HTTP status codes,
pagination, rate limits, and SSH host-key negotiation. No client supplier account, VPN or
private key is available for local engineering, and using production supplier systems for
testing is neither authorised nor safe.

Mocks at the library boundary would not exercise sockets, TLS/SSH negotiation or
container networking, and would make every protocol claim unverifiable.

## Decision

Two reference simulators run as separate Compose services in an opt-in `simulators` profile:

- `supplier-api-sim`: FastAPI service implementing the Phase 1 `supplier_catalog` contract,
  with 19 controllable scenarios (pagination, price changes, new and discontinued products,
  invalid SKU, duplicate identifier, malformed JSON, invalid schema, 401/403/429/500/503,
  delay, timeout, interrupted pagination, oversized payload).
- `supplier-sftp-sim`: a real SSH/SFTP server built on `paramiko` with generated Ed25519 host
  keys, password and public-key authentication, a read-only catalogue directory and twelve
  deterministic files including invalid, duplicate and corrupt variants.

Both are labelled as simulated reference environments in the UI, documentation and evidence.
Scenario control is isolated behind a token-protected `/_control` route, and the simulator
image is separate from the application image so no simulator code ships with the backend.

## Consequences

- Protocol behaviour is verified with real sockets and real SSH, and regression tests can
  reproduce failure modes deterministically.
- Simulator fidelity is not supplier fidelity: live integration and client acceptance remain
  external dependencies (TD-008), and no evidence claims otherwise.
- The simulator catalogue is capped at 150 products per supplier, so benchmark throughput
  figures describe the pipeline, not supplier capacity.
