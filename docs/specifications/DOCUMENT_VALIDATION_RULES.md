# Document validation rules — Phase 4

Implemented in `backend/app/documents/validation.py`. Rules are stable identifiers; results persist in `document_validation_result` with severity, affected field or line, actual value, expected value, message and resolution status. Values are never silently corrected: a rule reports, a reviewer decides.

Tolerances: absolute `0.02` and relative `0.5%` for monetary comparisons; `0.0001` quantization.

## Document completeness

| Rule | Severity | Condition | Notes |
|---|---|---|---|
| `DOC-REQ-001` | error | A required header field for the document type is missing | Required sets: invoice/proforma = number, date, supplier, currency; packing list = number, date, supplier; quotation = number, date, supplier, currency; purchase order = number, supplier; price list = currency; bill of lading / air waybill / unknown = number |
| `DOC-DATE-001` | error | Document date is not a valid ISO date | |
| `DOC-DATE-002` | error | Document date is in the future | One day of tolerance for time zones |
| `DOC-DATE-003` | warning | Document date is older than five years | |
| `DOC-CUR-001` | error | Currency is not an active configured currency | Compares against the `currency` table |
| `DOC-LINE-001` | error | Invoice, proforma or packing list has no line items | |

## Line completeness

| Rule | Severity | Condition |
|---|---|---|
| `LINE-REQ-001` | warning | Line has no description |
| `LINE-REQ-002` | error | Non-packing line has no quantity |
| `LINE-REQ-003` | warning | Non-packing line has no unit price |

## SKU validation

| Rule | Severity | Condition |
|---|---|---|
| `SKU-001` | error | Internal SKU does not exist in the organization catalog |
| `SKU-002` | warning | Supplier SKU is not mapped to an internal SKU |
| `SKU-003` | warning | Product exists but is inactive |
| `SKU-004` | error | Supplier SKU maps to more than one product (ambiguous) |
| `SKU-005` | warning | Supplier mapping and internal SKU refer to different products |

## HS-code validation

| Rule | Severity | Condition |
|---|---|---|
| `HS-001` | error | HS code is not 6, 8 or 10 digits |
| `HS-002` | warning | HS code differs from the catalog product reference |
| `HS-003` | warning | HS code missing on an invoice or packing list |

These are format and reference checks only. They do not constitute customs classification; no tariff database is consulted.

## Quantity validation

| Rule | Severity | Condition |
|---|---|---|
| `QTY-001` | error | Quantity is zero or negative |
| `QTY-002` | warning | Unit of measure differs from the catalog product unit |
| `QTY-003` | error | Gross weight is lower than net weight |
| `QTY-004` | error | Package quantity is negative |

## Price validation

| Rule | Severity | Condition |
|---|---|---|
| `PRICE-001` | error | Unit price is negative |
| `PRICE-002` | warning | Unit price differs from the stored supplier price beyond tolerance |
| `PRICE-003` | error | Document currency differs from the stored supplier price currency |

## Financial calculations

| Rule | Severity | Condition |
|---|---|---|
| `FIN-001` | warning | Line amount missing; quantity × unit price is computed for comparison |
| `FIN-002` | error | Line amount differs from quantity × unit price beyond tolerance |
| `FIN-003` | error | Subtotal differs from the sum of line amounts |
| `FIN-004` | warning | Document total is missing |
| `FIN-005` | error | Total does not reconcile with subtotal + freight + insurance + other − discount |

Invoice and packing list generation recompute totals independently and refuse to render when a line amount disagrees with quantity × unit price (`GenerationError`), so a validated document cannot silently produce an inconsistent output.

## Duplicate detection

| Rule | Severity | Condition |
|---|---|---|
| (ingestion) | 409 | Identical SHA-256 within the organization; rejected before storage with `duplicate_document` |
| `DUP-002` | warning | Another extraction in the organization already has the same document type and number |

## Resolution workflow

Every result starts `open`. Revalidation deletes and recreates the results for the current extraction revision. Approval is blocked while any `error` remains open unless a reviewer supplies a justification of at least ten characters; the override sets `override_used`, stores the justification and writes `document.approved` to the audit trail.
