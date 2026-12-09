# Parser profiles and structured extraction — Phase 4

Extraction is declarative: layouts are described by code-versioned profiles and a single shared parser. No supplier-specific branch exists in the parsing logic.

## Profiles

| Profile | Version | Types | Decimal style | Distinctive aliases |
|---|---|---|---|---|
| `shenzhen-electronics` | 1.0.0 | commercial/proforma invoice | international | `Invoice No.`, `Exporter`, `Consignee`, `Item No.`, `Description of goods`, `Qty (PCS)`, `Amount (USD)` |
| `hongkong-trading` | 1.0.0 | commercial/proforma invoice, packing list | european (comma decimal, dot thousands) | `Invoice No`, `Seller`, `Buyer`, `Net amount`, `Code`, `Goods`, `Price`, `Total` |
| `european-textile` | 1.0.0 | commercial invoice, packing list | european | `Rechnungsnummer`, `Rechnungsdatum`, `Lieferant`, `Käufer`, `Währung`, `Zwischensumme`, `Gesamtbetrag`, `Art.-Nr.` |
| `generic` | 1.0.0 | all nine reference types | international | Broad alias set used as the fallback |

Profiles carry field aliases, column aliases, classification markers, required-field policy and version. The selected profile name and version are stored on the extraction and exposed in the API, so any result can be traced to the layout knowledge that produced it.

Profile selection scores marker hits (weight 3) plus header fields recognised on a text pass; the highest score wins, ties fall back to `generic`. Aliases match as whole phrases (`\b`-style boundaries) and the longest alias wins, which prevents `summe` matching inside `Zwischensumme`.

## Extraction rules

Header fields: labels are paired with values whether they appear inline (`Invoice No.: SZ-1`), separated by a different delimiter (`Currency; USD`) or split across adjacent cells (`Invoice No.` | `SZ-1`). Multi-pair rows (`Invoice No.: … Invoice Date: …`) are handled cell by cell.

Line items: the table header row is the line with the most matched column aliases (at least three). Column x-positions come from that row; data cells are assigned by midpoint intervals between column starts, which tolerates OCR drift. A data row needs at least one numeric value to become a line item, footer rows are rejected by a stop-word list, and rows without SKU or description are merged into the previous line (OCR row wrapping).

Numbers are parsed with `Decimal` only:

- `1,234.56` and `1.234,56` both produce `1234.5600`.
- `1.234` (a thousands group) is not treated as a decimal.
- `(1,200.00)` is negative.
- Values are quantized to four decimals; no float arithmetic is used anywhere in extraction, validation or generation.

Spreadsheets: the header row is detected by alias agreement (≥2 columns), worksheets beyond the first 20 are ignored with a warning, empty and repeated header rows are skipped, and rows without description and supplier SKU are reported in the import summary instead of being silently dropped. `openpyxl` reads cached values only (`data_only=True`); macros and formulas are never executed.

Collected fields:

- Header: document number, document date, supplier name/address, buyer name/address, PO reference, currency, Incoterms, payment terms, country of origin, destination, subtotal, freight, insurance, discount, other charges, total.
- Line: number, internal SKU, supplier SKU, description, HS code, quantity, unit, unit price, line amount, origin, package quantity, gross weight, net weight, dimensions, package type.

## Provenance

`extracted_field` and `extracted_line_item` keep the raw string, the normalized value, the page number and (where available) the block position. Corrections set `corrected`, `corrected_by_id` and `corrected_at` without overwriting the raw value, and each correction is audited. Extraction revisions are never mutated, so a reprocessed document keeps its full history.

## Known gaps

- Multi-column invoices where two tables share a page can merge columns; such documents fall back to review.
- Confidence is page-level for OCR and not provided for native text, so field confidence is left null for native extractions.
- Languages other than English are not installed (TD-009).
