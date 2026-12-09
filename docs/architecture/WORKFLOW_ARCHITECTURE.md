# Workflow architecture — proposed sequences

## Document processing
```mermaid
sequenceDiagram
  actor User
  participant API
  participant DB
  participant Worker
  participant OCR
  User->>API: Upload supplier document
  API->>DB: Store metadata and job (idempotency key)
  API-->>User: 202 + job ID
  Worker->>OCR: Extract text and fields
  Worker->>DB: Persist normalized result and validation issues
  User->>API: Review/correct/approve
  API->>DB: Record decision and audit event
```
## Procurement
```mermaid
sequenceDiagram
  actor Buyer
  participant API
  participant Worker
  participant Supplier
  participant ERP
  Buyer->>API: Approve purchase order
  API->>Worker: Durable outbox event
  Worker->>Supplier: Route order with idempotency key
  Supplier-->>Worker: Confirmation / discrepancy
  Worker->>ERP: Synchronize accepted status
  Worker-->>API: Persist audit and alert
```
## Shipment webhook
```mermaid
sequenceDiagram
  participant Carrier
  participant API
  participant DB
  participant Worker
  Carrier->>API: Signed event
  API->>API: Verify signature and replay window
  API->>DB: Persist receipt and deduplicate
  API-->>Carrier: Acknowledge
  Worker->>DB: Normalize milestone and compare ETA
  Worker->>DB: Persist exception and notification intent
```

Each workflow needs a durable state machine, bounded retries, dead-letter review, and explicit manual correction. No sequence above is implemented in Phase 0.

## Phase 1 process refinement

The 28-step reference lifecycle, four formal state machines, 16 process diagrams, 24 operational exception cases and 22 synthetic scenario definitions now live in `docs/business-analysis/`. Sales inquiry and supplier quotation precede the procurement sequence above; FX reconciliation and weekly reporting follow shipment/delivery. The existing sequence diagrams remain proposed architecture and do not imply implementation. The process-specific state and validation rules are the current reference source for later engineering phases.
