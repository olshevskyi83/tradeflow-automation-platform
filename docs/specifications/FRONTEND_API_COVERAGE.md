# Frontend API coverage - Phase 3

Baseline: Phase 2 OpenAPI export, 42 operations over 28 paths. Phase 3 adds optional catalog sort parameters and product description search without changing operation count. The table maps UI calls, not backend test coverage.

| Method | Path | Frontend usage |
|---|---|---|
| GET | `/health/live` | Called by Phase 3 UI |
| GET | `/health/ready` | Called by Phase 3 UI |
| POST | `/api/v1/auth/login` | Called by Phase 3 UI |
| POST | `/api/v1/auth/logout` | Called by Phase 3 UI |
| GET | `/api/v1/auth/me` | Called by Phase 3 UI |
| POST | `/api/v1/auth/password` | Called by Phase 3 UI |
| GET | `/api/v1/organizations/current` | Called by Phase 3 UI |
| GET | `/api/v1/users` | Called by Phase 3 UI |
| POST | `/api/v1/users` | Called by Phase 3 UI |
| GET | `/api/v1/users/{user_id}` | Not called by UI: list projection supplies details |
| PATCH | `/api/v1/users/{user_id}` | Called by Phase 3 UI |
| PUT | `/api/v1/users/{user_id}/roles` | Called by Phase 3 UI |
| POST | `/api/v1/users/{user_id}/password-reset` | Called by Phase 3 UI |
| GET | `/api/v1/roles` | Called by Phase 3 UI |
| GET | `/api/v1/permissions` | Called by Phase 3 UI |
| PUT | `/api/v1/roles/{role_id}/permissions` | Not called by UI: role policy matrix is read only |
| GET | `/api/v1/suppliers` | Called by Phase 3 UI |
| POST | `/api/v1/suppliers` | Called by Phase 3 UI |
| GET | `/api/v1/suppliers/{item_id}` | Not called by UI: list projection supplies details |
| PUT | `/api/v1/suppliers/{item_id}` | Called by Phase 3 UI |
| DELETE | `/api/v1/suppliers/{item_id}` | Called by Phase 3 UI |
| GET | `/api/v1/suppliers/{supplier_id}/contacts` | Called by Phase 3 UI |
| POST | `/api/v1/suppliers/{supplier_id}/contacts` | Called by Phase 3 UI |
| PUT | `/api/v1/contacts/{item_id}` | Called by Phase 3 UI |
| DELETE | `/api/v1/contacts/{item_id}` | Called by Phase 3 UI |
| GET | `/api/v1/products` | Called by Phase 3 UI |
| POST | `/api/v1/products` | Called by Phase 3 UI |
| GET | `/api/v1/products/{item_id}` | Not called by UI: list projection supplies details |
| PUT | `/api/v1/products/{item_id}` | Called by Phase 3 UI |
| DELETE | `/api/v1/products/{item_id}` | Called by Phase 3 UI |
| GET | `/api/v1/supplier-products` | Called by Phase 3 UI |
| POST | `/api/v1/supplier-products` | Called by Phase 3 UI |
| PUT | `/api/v1/supplier-products/{item_id}` | Called by Phase 3 UI |
| DELETE | `/api/v1/supplier-products/{item_id}` | Called by Phase 3 UI |
| GET | `/api/v1/prices` | Called by Phase 3 UI |
| POST | `/api/v1/prices` | Called by Phase 3 UI |
| PUT | `/api/v1/prices/{item_id}` | Called by Phase 3 UI |
| GET | `/api/v1/currencies` | Called by Phase 3 UI |
| PUT | `/api/v1/currencies/{code}` | Called by Phase 3 UI |
| GET | `/api/v1/exchange-rates` | Called by Phase 3 UI |
| POST | `/api/v1/exchange-rates` | Called by Phase 3 UI |
| GET | `/api/v1/audit-events` | Called by Phase 3 UI |

**Operation coverage:** 38/42 called by the frontend. The four remaining operations are supported by the backend but not invoked by this UI. Playwright verifies representative end-to-end flows, not every operation individually. Backend regression exercises the server contract.

The frontend calls same-origin `/api` and `/health` via `frontend/src/api.ts`. Request cancellation is available through the standard `RequestInit.signal` parameter; current page queries rely on TanStack Query observer lifecycle and do not forward abort signals. HTTP errors use the backend envelope, credentials are included, and CSRF is sent on mutations. The frontend does not generate types from OpenAPI; interfaces in `api.ts` are manually aligned with the exported schema and verified against live responses. This is a maintainability limitation for future contract changes.

# Phase 7 logistics additions

The Phase 7 workspace calls these operations in addition to the Phase 3 endpoints above:

| Method | Path | Frontend usage |
|---|---|---|
| GET | `/api/v1/logistics/overview` | Logistics metrics cards |
| GET | `/api/v1/logistics/shipments` | Registry with search, status, mode and delay filters |
| POST | `/api/v1/logistics/shipments` | Create shipment from a confirmed order |
| GET | `/api/v1/logistics/shipments/{id}` | Shipment detail, timeline, tracking, costs, documents, discrepancies |
| POST | `/api/v1/logistics/shipments/{id}/transition` | Authorized status change (cancellation included) |
| POST | `/api/v1/logistics/shipments/{id}/register` | Register with the configured carrier |
| POST | `/api/v1/logistics/shipments/{id}/registration/resolve` | Recover an ambiguous registration |
| POST | `/api/v1/logistics/shipments/{id}/sync-tracking` | Manual tracking synchronization |
| POST | `/api/v1/logistics/shipments/{id}/costs` | Add a transport cost line |
| GET | `/api/v1/logistics/shipments/{id}/costs` | Cost summary and reconciliation |
| POST | `/api/v1/logistics/shipments/{id}/documents` | Link and compare a transport document |
| POST | `/api/v1/logistics/shipments/{id}/documents/{link}/recompare` | Re-run document comparison |
| GET | `/api/v1/logistics/shipments/{id}/export` | CSV/JSON structured export |
| GET | `/api/v1/logistics/shipments/{id}/pdf` | Internal-reference shipment summary PDF |
| POST | `/api/v1/logistics/discrepancies/{id}/resolve` | Accept, reject, investigate or escalate |
| GET | `/api/v1/logistics/selectors/orders` | Server-side confirmed-order search |
| GET | `/api/v1/logistics/selectors/orders/{id}/lines` | Remaining shippable quantity per line |
| GET | `/api/v1/logistics/selectors/connections` | Carrier connection selector |
| GET | `/api/v1/logistics/selectors/documents` | Document selector for linking |
| POST | `/api/v1/logistics/connections/{id}/test` | Carrier connectivity test |
| GET | `/api/v1/logistics/connections/{id}/executions` | Tracking synchronization history |


# Phase 8 reporting additions

| Method | Path | Frontend usage |
|---|---|---|
| GET | `/api/v1/reporting/overview` | Management dashboard metrics with comparison and freshness |
| GET | `/api/v1/reporting/metrics` | Metric catalogue with definitions |
| GET | `/api/v1/reporting/analytics/{workspace}` | Eight analytics workspaces |
| GET | `/api/v1/reporting/drilldown` | Record-level drill-down tables |
| POST | `/api/v1/reporting/reports` | Generate a report (PDF, CSV, XLSX, JSON) |
| GET | `/api/v1/reporting/reports/executions` | Report execution history |
| GET | `/api/v1/reporting/reports/executions/{id}/download` | Download a generated artefact |
| GET | `/api/v1/reporting/definitions` | Saved report definitions |
| POST | `/api/v1/reporting/definitions` | Create a saved or scheduled report |
| POST | `/api/v1/reporting/definitions/{id}/run` | Run a saved report immediately |
| POST | `/api/v1/reporting/schedules/run` | Execute all due scheduled reports |

