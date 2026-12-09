# Business rule catalog

**Status:** Proposed reference rules BR-001–BR-026, not implemented. Severity `error` blocks the action, `warning` requires review, `critical` blocks and escalates, `info` records an idempotent result. Thresholds are client decisions. HS checks are data-quality aids, never legally authoritative classification.

![Exception workflow](diagrams/shipment_exception_management.svg)

| ID | Rule | Severity | Failure response | Entities | Requirements | Planned verification |
|---|---|---|---|---|---|---|
| BR-001 | Canonical SKU is nonempty, normalized and unique per organization | error | Block line; mapping task | Product,SupplierProduct | DOC-006 SUP-003 | Invalid/duplicate SKU fixture |
| BR-002 | Supplier product ID maps to exactly one active canonical product per supplier | error | Quarantine ambiguous mapping | SupplierProduct,Product | SUP-003 DOC-006 | Conflicting crosswalk fixture |
| BR-003 | HS reference contains at least six numeric digits and approved jurisdiction extension format | warning | Require qualified human review; never auto-classify | Product,TradeDocument | DOC-005 BPA-007 | Malformed HS and human sign-off fixture |
| BR-004 | Ordered and invoiced quantities are positive Decimal values | error | Block approval or document release | QuotationLine,PurchaseOrderLine,CommercialInvoiceLine | DOC-007 PRC-001 | Zero/negative quantity fixture |
| BR-005 | Units are explicit and convertible only by an approved conversion table | error | Hold comparison | Product,PurchaseOrderLine,PackingListItem | DOC-007 DOC-010 | Incompatible unit fixture |
| BR-006 | Unit price is nonnegative Decimal with currency and source | error | Quarantine line | ProductPrice,QuotationLine,PurchaseOrderLine | DOC-008 SUP-004 | Negative/float price fixture |
| BR-007 | Financial arithmetic uses Decimal and declared rounding policy | error | Block calculated output | PurchaseOrder,CommercialInvoice,ReconciliationRecord | FX-001 FX-003 | Repeating-decimal edge fixture |
| BR-008 | PO and quote comparison uses an approved currency pair and dated rate | error | Hold comparison | SupplierQuotation,ExchangeRate | FX-001 FX-002 | Missing pair fixture |
| BR-009 | Rate must be positive and within approved freshness window | error | Hold conversion and alert finance | ExchangeRate,ReconciliationRecord | FX-002 FX-003 | Stale/zero rate fixture |
| BR-010 | PO total equals rounded sum of line quantity times unit price plus explicit charges | error | Block dispatch | PurchaseOrder,PurchaseOrderLine | PRC-001 FX-003 | Independent total calculation fixture |
| BR-011 | Commercial invoice subtotal, charges, tax fields and total reconcile by currency | error | Block approval | CommercialInvoice,CommercialInvoiceLine | DOC-009 DOC-008 | Incorrect invoice total fixture |
| BR-012 | Packing list quantity by SKU and unit reconciles to approved shipment allocation | error | Block release | PackingList,PackingListItem,Shipment | DOC-010 DOC-007 | Short/extra package fixture |
| BR-013 | Document source hash and external source ID detect exact duplicates | info | Link existing record; no second job | TradeDocument,IntegrationExecution | DOC-001 DOC-002 | Duplicate upload fixture |
| BR-014 | PO external dispatch uses unique organization, PO ID and revision key | error | Return existing dispatch result | PurchaseOrder,IntegrationExecution | PRC-001 ORC-003 | Repeated dispatch fixture |
| BR-015 | Supplier confirmation differences in price, quantity or date create a case | warning | Hold affected line until authorized decision | SupplierConfirmation,PurchaseOrderLine | SUP-006 PRC-002 | Price/quantity discrepancy fixture |
| BR-016 | Mandatory document fields follow client-approved template and jurisdiction | error | Queue review; no generated approval | TradeDocument,ExtractedField | DOC-003 DOC-011 | Missing origin/buyer fixture |
| BR-017 | Only allowed state transitions with current revision are accepted | error | Reject with conflict and audit attempt | PurchaseOrder,TradeDocument,Shipment,WorkflowExecution | PRC-002 ORC-002 | Invalid transition fixture |
| BR-018 | Approval actor has role and threshold authority and respects duty separation | error | Reject and security audit | Approval,User,Role | BPA-003 SEC-003 | Self/unauthorized approval fixture |
| BR-019 | Shipment milestone state never regresses on late event | warning | Store raw event; keep current normalized state | Shipment,ShipmentEvent | SHP-004 | Out-of-order event fixture |
| BR-020 | Carrier event ID is unique within carrier and tracking reference | info | Acknowledge duplicate without new milestone | ShipmentEvent,Carrier | SHP-003 SHP-004 | Duplicate webhook fixture |
| BR-021 | Out-of-order events preserve event and receipt UTC separately | warning | Recompute chronology without reversing accepted state | ShipmentEvent,Shipment | SHP-004 | Late event fixture |
| BR-022 | Material ETA change exceeds client-agreed threshold | warning | Create alert with old/new ETA and source | Shipment,LogisticsException | SHP-007 | ETA shift fixture |
| BR-023 | Transit elapsed time exceeds mode/lane policy | warning | Create delay case | Shipment,LogisticsException | SHP-006 | Delayed ocean/air fixture |
| BR-024 | Customs hold event always creates a blocking exception until authorized clearance | critical | Alert logistics/customs and block closure | Shipment,LogisticsException | SHP-005 BPA-007 | Customs hold/clearance fixture |
| BR-025 | Missing carrier update beyond mode-specific window creates monitoring case | warning | Poll fallback then escalate | Shipment,IntegrationExecution | SHP-001 SHP-002 | Silent carrier fixture |
| BR-026 | Every material change and exception disposition emits an append-only audit event | critical | Fail closed or queue durable audit intent | AuditEvent,WorkflowExecution | PRC-003 OPS-001 | Audit coverage fixture |

Source: `business_rules.json`.
