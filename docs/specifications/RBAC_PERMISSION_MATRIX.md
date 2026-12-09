# Phase 2 role-permission matrix

Generated from `backend/app/security/permissions.py`. A grant for a future module does not make that feature operational.

| Permission | Availability | Administrator | Procurement Manager | Logistics Operator | Document Reviewer | Management Viewer | Auditor |
|---|---|---|---|---|---|---|---|
| `audit.read` | Phase 2 endpoint | Yes | — | — | — | — | Yes |
| `currency.read` | Phase 2 endpoint | Yes | Yes | Yes | — | Yes | Yes |
| `currency.write` | Phase 2 endpoint | Yes | — | — | — | — | — |
| `document.ingest` | Reserved; no endpoint | Yes | — | — | Yes | — | — |
| `document.review` | Reserved; no endpoint | Yes | — | — | Yes | — | — |
| `integration.read` | Reserved; no endpoint | Yes | — | — | — | — | — |
| `integration.write` | Reserved; no endpoint | Yes | — | — | — | — | — |
| `organization.read` | Phase 2 endpoint | Yes | Yes | Yes | Yes | Yes | Yes |
| `product.read` | Phase 2 endpoint | Yes | Yes | Yes | Yes | Yes | Yes |
| `product.write` | Phase 2 endpoint | Yes | Yes | — | — | — | — |
| `purchase_order.approve` | Reserved; no endpoint | Yes | Yes | — | — | — | — |
| `purchase_order.read` | Reserved; no endpoint | Yes | Yes | — | — | Yes | — |
| `purchase_order.write` | Reserved; no endpoint | Yes | Yes | — | — | — | — |
| `report.read` | Reserved; no endpoint | Yes | — | — | — | Yes | Yes |
| `role.read` | Phase 2 endpoint | Yes | — | — | — | — | — |
| `role.write` | Phase 2 endpoint | Yes | — | — | — | — | — |
| `shipment.read` | Reserved; no endpoint | Yes | — | Yes | — | Yes | — |
| `shipment.write` | Reserved; no endpoint | Yes | — | Yes | — | — | — |
| `supplier.read` | Phase 2 endpoint | Yes | Yes | Yes | Yes | Yes | Yes |
| `supplier.write` | Phase 2 endpoint | Yes | Yes | — | — | — | — |
| `system.admin` | Reserved; no endpoint | Yes | — | — | — | — | — |
| `user.read` | Phase 2 endpoint | Yes | — | — | — | — | — |
| `user.write` | Phase 2 endpoint | Yes | — | — | — | — | — |
| `workflow.read` | Reserved; no endpoint | Yes | — | — | — | — | — |

Administrators can change non-Administrator role grants through the API. The Administrator grant set is immutable through that API. Role assignments are scoped to one organization.
