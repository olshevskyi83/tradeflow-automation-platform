# System architecture — Phase 1 reference design

**Status:** Design baseline. Only Phase 0 health API and landing shell are implemented. The platform is a modular monolith with independent asynchronous workers and isolated protocol simulators. The Phase 1 reference model adds sales inquiry, supplier catalog, finance, document review, customs coordination and management roles to the narrower Phase 0 context.

```mermaid
flowchart LR
  Sales[Sales] --> TF[TradeFlow]
  Buyer[Procurement] --> TF
  Finance[Finance] --> TF
  Doc[Document reviewer] --> TF
  Logistics[Logistics and customs coordinator] --> TF
  Management[Management and administrator] --> TF
  Supplier[Supplier REST/SFTP] <--> TF
  ERP[Client ERP] <--> TF
  Carrier[Ocean/air carriers] --> TF
  FX[Exchange-rate source] --> TF
  TF --> Mail[SMTP]
```

The API owns validation, authorization, synchronous reads and durable business commands. PostgreSQL is the planned source of truth; MinIO holds immutable source bytes; Redis/Celery carry retryable tasks. Workers perform OCR, connector calls, report generation and recovery. Outbox events are planned to bridge committed database changes to workers. External systems remain authoritative for their own data; field-level authority and conflict rules need client confirmation C-001/C-007.

Reference lifecycle, business state, roles, domains and exception paths are documented under `docs/business-analysis/`. Client-specific process audit, live interfaces, legal customs classification, and operational deployment have not occurred.
