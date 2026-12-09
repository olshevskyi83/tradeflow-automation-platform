# State transition specifications

**Status:** Proposed reference state machines. No application domain state handling is implemented. All transitions require current revision, authorization, idempotency key and append-only audit. An invalid transition returns a conflict, preserves current state and records a rejected attempt. External events with older event time are retained but must not regress accepted state.

## Purchase Order

![Purchase Order state diagram](diagrams/state_purchase_order.svg)

States: Draft, Pending Approval, Approved, Sent, Awaiting Confirmation, Confirmed, Partially Confirmed, Discrepancy Detected, In Fulfillment, Shipped, Delivered, Closed, Cancelled.

| Source | Destination | Trigger | Preconditions | Authorized actor | Side effect | Audit | Idempotency / invalid handling |
|---|---|---|---|---|---|---|---|
| Draft | Pending Approval | Submit request | Valid lines and totals | Procurement | Freeze request revision and notify approver | po.submitted | Revision + event key; replay no-op; invalid = conflict + audit |
| Pending Approval | Draft | Return for change | Approver records reason | Management | Unlock new draft revision | po.returned | Revision + event key; replay no-op; invalid = conflict + audit |
| Pending Approval | Approved | Approve | Role and threshold; no self approval | Management | Record signed decision | po.approved | Revision + event key; replay no-op; invalid = conflict + audit |
| Approved | Sent | Dispatch accepted | Outbox key unused or prior result same | Worker | Store supplier dispatch receipt | po.sent | Revision + event key; replay no-op; invalid = conflict + audit |
| Sent | Awaiting Confirmation | Supplier delivery acknowledged | Authenticated supplier channel | Worker | Start confirmation SLA timer | po.awaiting_confirmation | Revision + event key; replay no-op; invalid = conflict + audit |
| Awaiting Confirmation | Confirmed | All lines accepted | Quantities, prices and dates match | Worker | Release fulfilment gate | po.confirmed | Revision + event key; replay no-op; invalid = conflict + audit |
| Awaiting Confirmation | Partially Confirmed | Some lines accepted | Accepted subset nonempty and valid | Worker | Hold unaccepted lines | po.partial | Revision + event key; replay no-op; invalid = conflict + audit |
| Awaiting Confirmation | Discrepancy Detected | Variance received | Line comparison fails policy | Worker | Open discrepancy case | po.discrepancy | Revision + event key; replay no-op; invalid = conflict + audit |
| Partially Confirmed | Confirmed | Remaining lines accepted | All lines now accepted | Procurement | Release fulfilment gate | po.confirmed | Revision + event key; replay no-op; invalid = conflict + audit |
| Partially Confirmed | Discrepancy Detected | Variance unresolved | Buyer review needed | Procurement | Open discrepancy case | po.discrepancy | Revision + event key; replay no-op; invalid = conflict + audit |
| Discrepancy Detected | Confirmed | Amendment accepted | Authorized PO/supplier revision aligned | Procurement | Close case and record decision | po.discrepancy_resolved | Revision + event key; replay no-op; invalid = conflict + audit |
| Confirmed | In Fulfillment | Supplier starts fulfilment | Confirmation current | Procurement | Create shipment allocation | po.fulfilment_started | Revision + event key; replay no-op; invalid = conflict + audit |
| In Fulfillment | Shipped | Dispatch proof received | Shipment linked | Logistics | Link dispatch event | po.shipped | Revision + event key; replay no-op; invalid = conflict + audit |
| Shipped | Delivered | Proof of delivery accepted | No open delivery dispute | Logistics | Record delivery reference | po.delivered | Revision + event key; replay no-op; invalid = conflict + audit |
| Delivered | Closed | Close order | Documents and finance reconciled; no blocking case | Procurement | Seal closure summary | po.closed | Revision + event key; replay no-op; invalid = conflict + audit |
| Draft | Cancelled | Cancel draft | No dispatch | Procurement | Release draft reservation | po.cancelled | Revision + event key; replay no-op; invalid = conflict + audit |
| Pending Approval | Cancelled | Withdraw request | Requester or approver authorized | Procurement | Void pending task | po.cancelled | Revision + event key; replay no-op; invalid = conflict + audit |
| Approved | Cancelled | Cancel before dispatch | No external submission | Management | Void outbox intent | po.cancelled | Revision + event key; replay no-op; invalid = conflict + audit |

## Trade Document

![Trade Document state diagram](diagrams/state_trade_document.svg)

States: Uploaded, Queued, Processing, Extracted, Validation Failed, Review Required, Approved, Rejected, Archived.

| Source | Destination | Trigger | Preconditions | Authorized actor | Side effect | Audit | Idempotency / invalid handling |
|---|---|---|---|---|---|---|---|
| Uploaded | Queued | Accept upload | MIME, size and hash valid | Document reviewer | Enqueue extraction | document.queued | Revision + event key; replay no-op; invalid = conflict + audit |
| Queued | Processing | Worker lease acquired | Lease valid | Worker | Start extraction attempt | document.processing | Revision + event key; replay no-op; invalid = conflict + audit |
| Processing | Extracted | Extraction complete | Fields and provenance persisted | Worker | Queue validation | document.extracted | Revision + event key; replay no-op; invalid = conflict + audit |
| Processing | Validation Failed | Extraction/parse failed | Failure recorded | Worker | Quarantine and alert reviewer | document.validation_failed | Revision + event key; replay no-op; invalid = conflict + audit |
| Extracted | Validation Failed | Rules fail | Blocking issue exists | Worker | Create validation results | document.validation_failed | Revision + event key; replay no-op; invalid = conflict + audit |
| Extracted | Review Required | Rules pass with uncertainty | Low confidence or material field | Worker | Assign reviewer | document.review_required | Revision + event key; replay no-op; invalid = conflict + audit |
| Validation Failed | Review Required | Corrected source/fields | Reviewer records correction | Document reviewer | Revalidate new revision | document.review_required | Revision + event key; replay no-op; invalid = conflict + audit |
| Review Required | Approved | Approve values | Reviewer authorized; no blocking issue | Document reviewer | Release generation gate | document.approved | Revision + event key; replay no-op; invalid = conflict + audit |
| Review Required | Rejected | Reject source | Reason recorded | Document reviewer | Request replacement | document.rejected | Revision + event key; replay no-op; invalid = conflict + audit |
| Approved | Archived | Archive approved version | Retention metadata set | Administrator | Lock active version | document.archived | Revision + event key; replay no-op; invalid = conflict + audit |
| Rejected | Archived | Archive rejected source | Retention metadata set | Administrator | Keep rejection evidence | document.archived | Revision + event key; replay no-op; invalid = conflict + audit |

## Shipment

![Shipment state diagram](diagrams/state_shipment.svg)

States: Planned, Booked, Awaiting Pickup, Picked Up, Loaded, Departed, In Transit, Arrived, Customs Hold, Customs Cleared, Out for Delivery, Delivered, Exception, Cancelled.

| Source | Destination | Trigger | Preconditions | Authorized actor | Side effect | Audit | Idempotency / invalid handling |
|---|---|---|---|---|---|---|---|
| Planned | Booked | Booking confirmed | Carrier and mode assigned | Logistics | Store booking reference | shipment.booked | Revision + event key; replay no-op; invalid = conflict + audit |
| Booked | Awaiting Pickup | Cargo ready | Approved shipping documents | Logistics | Schedule pickup | shipment.awaiting_pickup | Revision + event key; replay no-op; invalid = conflict + audit |
| Awaiting Pickup | Picked Up | Pickup proof | Carrier reference maps | Worker | Store event | shipment.picked_up | Revision + event key; replay no-op; invalid = conflict + audit |
| Picked Up | Loaded | Load event | Mode-specific cargo event valid | Worker | Store container/AWB detail | shipment.loaded | Revision + event key; replay no-op; invalid = conflict + audit |
| Loaded | Departed | Departure event | Authenticated carrier event | Worker | Set actual departure UTC | shipment.departed | Revision + event key; replay no-op; invalid = conflict + audit |
| Departed | In Transit | Transit event | Known tracking reference | Worker | Update milestone | shipment.in_transit | Revision + event key; replay no-op; invalid = conflict + audit |
| In Transit | Arrived | Arrival event | Event chronology valid | Worker | Set actual arrival UTC | shipment.arrived | Revision + event key; replay no-op; invalid = conflict + audit |
| In Transit | Customs Hold | Hold event | Authenticated event with reason | Worker | Open blocking case and alert | shipment.customs_hold | Revision + event key; replay no-op; invalid = conflict + audit |
| Arrived | Customs Hold | Hold event | Authenticated event with reason | Worker | Open blocking case and alert | shipment.customs_hold | Revision + event key; replay no-op; invalid = conflict + audit |
| Customs Hold | Customs Cleared | Clearance proof | Customs owner validates evidence | Customs coordinator | Resolve hold case | shipment.customs_cleared | Revision + event key; replay no-op; invalid = conflict + audit |
| Arrived | Customs Cleared | Clearance recorded | Clearance applicable | Customs coordinator | Store broker reference | shipment.customs_cleared | Revision + event key; replay no-op; invalid = conflict + audit |
| Customs Cleared | Out for Delivery | Final-mile event | Carrier reference valid | Worker | Update ETA | shipment.out_for_delivery | Revision + event key; replay no-op; invalid = conflict + audit |
| Out for Delivery | Delivered | Proof of delivery | Recipient and location match | Logistics | Record POD | shipment.delivered | Revision + event key; replay no-op; invalid = conflict + audit |
| In Transit | Exception | Critical non-hold disruption | Severity policy met | Worker | Open logistics case | shipment.exception | Revision + event key; replay no-op; invalid = conflict + audit |
| Exception | In Transit | Recovery accepted | Resolution and prior state recorded | Logistics | Close case | shipment.recovered | Revision + event key; replay no-op; invalid = conflict + audit |
| Planned | Cancelled | Cancel plan | No dispatch | Logistics | Void booking intent | shipment.cancelled | Revision + event key; replay no-op; invalid = conflict + audit |
| Booked | Cancelled | Cancel booking | Carrier cancellation confirmed | Logistics | Store cancellation receipt | shipment.cancelled | Revision + event key; replay no-op; invalid = conflict + audit |

## Workflow Execution

![Workflow Execution state diagram](diagrams/state_workflow_execution.svg)

States: Pending, Running, Retry Scheduled, Succeeded, Failed, Dead Letter, Cancelled.

| Source | Destination | Trigger | Preconditions | Authorized actor | Side effect | Audit | Idempotency / invalid handling |
|---|---|---|---|---|---|---|---|
| Pending | Running | Worker lease acquired | Lease current | Worker | Set started UTC and attempts | workflow.running | Revision + event key; replay no-op; invalid = conflict + audit |
| Running | Succeeded | Work committed | Business side effect idempotent | Worker | Store result | workflow.succeeded | Revision + event key; replay no-op; invalid = conflict + audit |
| Running | Retry Scheduled | Transient failure | Retry budget remains | Worker | Set next attempt and error class | workflow.retry_scheduled | Revision + event key; replay no-op; invalid = conflict + audit |
| Retry Scheduled | Running | Retry lease acquired | Backoff elapsed | Worker | Increment attempt | workflow.running | Revision + event key; replay no-op; invalid = conflict + audit |
| Running | Failed | Permanent failure | Error classified nonretryable | Worker | Expose operator case | workflow.failed | Revision + event key; replay no-op; invalid = conflict + audit |
| Retry Scheduled | Dead Letter | Budget exhausted | Attempt limit reached | Worker | Quarantine payload and alert | workflow.dead_letter | Revision + event key; replay no-op; invalid = conflict + audit |
| Failed | Dead Letter | Operator triage | No safe automatic retry | Administrator | Preserve failure context | workflow.dead_letter | Revision + event key; replay no-op; invalid = conflict + audit |
| Dead Letter | Pending | Authorized replay | Root cause fixed; new replay key | Administrator | Create linked execution | workflow.replayed | Revision + event key; replay no-op; invalid = conflict + audit |
| Pending | Cancelled | Cancel queued work | No side effect started | Administrator | Record reason | workflow.cancelled | Revision + event key; replay no-op; invalid = conflict + audit |

**Refinement notes:** A shipment Exception state stores the prior state to permit an authorized return to In Transit; customs hold is distinct and blocking. Partially Confirmed means at least one PO line accepted but others remain unresolved. Rejected documents remain archived as evidence. Dead-letter replay creates a linked new execution instead of mutating history. Client approval of cancellation and delegation policy is pending.

Machine-readable source: `state_transitions.json`.
