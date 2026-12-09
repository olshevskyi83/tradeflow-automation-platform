# Component architecture — Phase 1 reference design

**Status:** Proposed logical modules. Only Phase 0 health/configuration and frontend shell are implemented. The Phase 1 process model revealed customer inquiry and supplier product mapping boundaries absent from the Phase 0 component diagram; `sales` and `catalog` are now proposed logical modules for internal Phase 2, not deployed services.

```mermaid
flowchart TB
  API[Versioned FastAPI boundary] --> Auth[Security / roles]
  API --> Sales[Sales inquiry]
  API --> Catalog[Product and supplier catalog]
  API --> Procurement[Quotation, approval, PO]
  API --> Documents[Document intake and review]
  API --> Logistics[Shipment and exceptions]
  API --> Reporting[Reports and KPIs]
  Sales --> Procurement
  Catalog --> Procurement
  Procurement --> Outbox[Durable outbox and audit]
  Documents --> Outbox
  Logistics --> Outbox
  Outbox --> Workers[Celery workers]
  Workers --> Adapters[REST, SFTP, ERP, carriers, FX, SMTP]
```

Sales owns inquiry and product requirement; catalog owns canonical SKU and supplier-product crosswalk; procurement owns quote comparison, purchase request, approval, PO and confirmation; documents owns source/extraction/review/generation; logistics owns shipment and carrier events; reporting owns snapshot definitions. Security supplies action policy; integration adapters translate only protocol contracts. PostgreSQL transactions and a durable outbox are planned; no event broker or persistence exists yet. Cross-domain references use identifiers and explicit service interfaces, with organization scope. See the [domain catalog](../business-analysis/DOMAIN_MODEL.md) and [automation blueprint](../business-analysis/PROCESS_AUTOMATION_BLUEPRINT.md).
