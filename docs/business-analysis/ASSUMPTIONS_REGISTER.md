# Assumptions and decisions register

Every entry is an unverified reference assumption unless marked otherwise. Do not treat it as an observed client process.

| ID | Assumption / open decision | Impact if wrong | Confirmation owner / gate |
|---|---|---|---|
| A-001 | One trading organization may operate with multiple suppliers and customers | Tenant model and roles | Client sponsor, before Phase 2 |
| A-002 | Orders start from inquiry or replenishment request | Lifecycle entry points | Sales/procurement, Phase 1 review |
| A-003 | Supplier quote comparison considers price, lead time, validity and currency | Selection UI and model | Procurement, Phase 1 review |
| A-004 | Material PO approval requires a distinct approver | RBAC and audit | Management, before Phase 2 |
| A-005 | Supplier confirmations may be partial or discrepant | PO states and alerts | Procurement/suppliers, before Phase 6 |
| A-006 | Commercial invoice and packing list require human sign-off | Document state machine | Document/customs owners, before Phase 4 |
| A-007 | HS code checks are format/reference checks only | Customs liability boundary | Customs/broker, before Phase 4 |
| A-008 | USD, HKD, CNY and daily rates are needed | FX model and reconciliation | Finance, before Phase 6 |
| A-009 | Ocean container and air AWB tracking both apply | Carrier adapters | Logistics, before Phase 7 |
| A-010 | ERP is authoritative for accounting posting, TradeFlow for workflow state | Conflict rules | ERP owner, before Phase 2/6 |
| A-011 | Supplier and carrier endpoints support stable external IDs | Idempotency | Counterparties, before connectors |
| A-012 | Weekly management reports use a fixed UTC cut-off | KPI comparability | Management, before Phase 8 |
| A-013 | Audit and document retention periods are configurable | Storage/security | Legal/client, before Phase 2 |
| A-014 | Contractual Module 1 allocation is 8.5 planned active hours and USD 1,100; internal Phase 1 roadmap currently allocates 4 of 49 planned hours | Budget allocation and schedule cannot be reconciled without scope/time baseline | Client/contractor, next planning review |
