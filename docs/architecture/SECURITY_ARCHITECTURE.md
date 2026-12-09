# Security architecture — Phase 1 reference controls

**Status:** Proposed controls; no authentication or RBAC is implemented. Phase 1 expands the Phase 0 role sketch to sales, procurement, supplier management, finance, document review, logistics, customs coordination, management approval and system administration. The [RACI and permission model](../business-analysis/BUSINESS_ACTORS_AND_RACI.md) is a reference, pending client roster, identity provider, thresholds and delegations.

```mermaid
flowchart LR
  Browser -->|TLS, authenticated session| Edge[Trusted edge]
  Edge -->|action policy and organization scope| App[API trust boundary]
  App -->|RBAC and audit| Data[(PostgreSQL / MinIO)]
  App -->|short-lived identity| Secrets[OpenBao boundary]
  External[Supplier / carrier boundary] -->|signature or credentials, replay checks| App
```

Procurement may draft and route but material approval requires an authorized distinct actor under the proposed duty-separation policy. Finance clears monetary variance; document reviewers approve corrected extraction values while source bytes stay immutable; customs coordination checks completeness but does not delegate legal classification to software. Administrators may manage connectors and replay jobs but do not gain business approval authority by default. Every rejected authorization and material transition needs an append-only, redacted audit event.

Use approved authentication, TLS, CSRF protection if cookie sessions are chosen, scoped credentials, signed or equivalently authenticated webhooks, replay windows, rate limits, encrypted secret storage and backups, and least privilege. Treat PDFs/XLSX as untrusted input with size/MIME checks and isolated parsers. Client retention, residency, access, and delegation rules remain open. Phase 0 services bind to localhost and have no login; do not expose them publicly.
